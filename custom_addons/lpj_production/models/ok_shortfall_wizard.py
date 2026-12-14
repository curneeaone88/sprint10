# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import UserError

from .production_ok import SHORT_REASONS


class OkLineShortfall(models.TransientModel):
    """Popup saat operator menekan Selesai dan TOTAL hasil tahap (semua mesin /
    operator) kurang dari target: tutup proses (alasan wajib) atau lanjutkan
    oleh orang / mesin lain (baris lanjutan tanpa mesin, diambil shift berikutnya)."""
    _name = 'lpj.production.ok.line.shortfall'
    _description = 'Konfirmasi Hasil Tahap Kurang'

    line_id = fields.Many2one('lpj.production.ok.line', string='Tahap', required=True, readonly=True)
    stage_name = fields.Char(string='Tahap', readonly=True)
    metric = fields.Selection([('pcs', 'pcs'), ('meter', 'm lari')], readonly=True)
    total = fields.Float(string='Hasil Tahap (total)', readonly=True)
    target = fields.Float(string='Target', readonly=True)
    shortfall = fields.Float(string='Kurang', readonly=True)
    reason = fields.Selection(SHORT_REASONS, string='Alasan (wajib kalau ditutup)')
    note = fields.Text(string='Catatan')
    info = fields.Char(compute='_compute_info')

    @api.depends('stage_name', 'metric', 'total', 'target', 'shortfall')
    def _compute_info(self):
        for rec in self:
            unit = u'm lari' if rec.metric == 'meter' else u'pcs'
            fmt = lambda v: (u'%.2f' % v).rstrip(u'0').rstrip(u'.')
            rec.info = _(u"Tahap %(t)s: %(a)s dari %(b)s %(u)s, kurang %(c)s %(u)s.") % {
                't': rec.stage_name, 'a': fmt(rec.total), 'b': fmt(rec.target),
                'c': fmt(rec.shortfall), 'u': unit}

    def _post(self, body):
        self.line_id.ok_id.sudo().message_post(
            body=body, subtype='mail.mt_note', author_id=self.env.user.partner_id.id)

    def _run_done(self):
        ctx = dict((k, v) for k, v in self.env.context.items() if not k.startswith('default_'))
        ctx.update({'skip_shortfall_check': True, 'takeover_done': True})
        res = self.line_id.with_context(ctx).action_done_line()
        return res or {'type': 'ir.actions.client', 'tag': 'reload'}

    @api.multi
    def action_close(self):
        self.ensure_one()
        if not self.reason:
            raise UserError(_("Alasan wajib dipilih untuk menutup proses dengan hasil kurang."))
        line = self.line_id
        line.with_context(line_internal=True, skip_change_log=True).write({
            'short_reason': self.reason, 'short_note': self.note or False})
        label = dict(SHORT_REASONS).get(self.reason, self.reason)
        self._post(_(u"Tahap %(t)s DITUTUP dengan hasil kurang: %(i)s Alasan: %(r)s%(n)s") % {
            't': self.stage_name, 'i': self.info, 'r': label,
            'n': (u" | " + self.note) if self.note else u""})
        return self._run_done()

    @api.multi
    def action_continue(self):
        self.ensure_one()
        line = self.line_id
        extra = {
            'is_continuation': True, 'continued_from_id': line.id,
            'workcenter_id': False, 'operator_id': False,
        }
        if self.metric == 'meter':
            extra['meter_target'] = self.shortfall
        else:
            extra['qty_target'] = self.shortfall
        line._new_split_line(extra)
        self._post(_(u"Tahap %(t)s dilanjutkan oleh orang / mesin lain: %(i)s Baris lanjutan "
                     u"dibuat tanpa mesin, silakan diambil operator berikutnya.%(n)s") % {
            't': self.stage_name, 'i': self.info,
            'n': (u" Catatan: " + self.note) if self.note else u""})
        return self._run_done()
