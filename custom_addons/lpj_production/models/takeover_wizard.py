# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import UserError


class OkLineTakeover(models.TransientModel):
    """Popup konfirmasi operator & mesin di papan operator.

    - Mulai: muncul kalau Operator tahap kosong / orang lain, atau Mesin
      kosong. Operator diganti akun yang menekan; Mesin boleh diisi / diganti
      (hanya mesin dengan Kategori Proses yang sama dengan tahap).
    - Input Hasil / Selesai: muncul kalau tahap milik operator lain (ambil
      alih operator saja).
    - Ganti Mesin: tombol di kartu In Progress, hanya mengubah Mesin.
    Semua perubahan dicatat di histori OK."""
    _name = 'lpj.production.ok.line.takeover'
    _description = 'Konfirmasi Operator & Mesin Tahap'

    line_id = fields.Many2one(
        'lpj.production.ok.line', string='Tahap', required=True, readonly=True)
    action = fields.Selection([
        ('start', 'Mulai'),
        ('result', 'Input Hasil'),
        ('done', 'Selesai'),
        ('machine', 'Ganti Mesin'),
    ], string='Aksi', required=True, readonly=True)
    ok_id = fields.Many2one(related='line_id.ok_id', readonly=True)
    workcenter_group_id = fields.Many2one(
        related='line_id.workcenter_group_id', readonly=True)
    old_operator_id = fields.Many2one(
        related='line_id.operator_id', string='Operator Saat Ini', readonly=True)
    old_workcenter_id = fields.Many2one(
        related='line_id.workcenter_id', string='Mesin Saat Ini', readonly=True)
    new_operator_id = fields.Many2one(
        'res.users', string='Operator Baru', readonly=True,
        default=lambda self: self.env.uid)
    workcenter_id = fields.Many2one(
        'mrp.workcenter', string='Mesin',
        domain="[('x_workcenter_group_ids', 'in', [workcenter_group_id])]",
        help="Hanya mesin dengan Kategori Proses yang sama dengan tahap ini.")
    info = fields.Char(compute='_compute_info')

    @api.depends('action', 'line_id.operator_id', 'line_id.workcenter_id')
    def _compute_info(self):
        for rec in self:
            line = rec.line_id
            if rec.action == 'machine':
                rec.info = _("Ganti mesin untuk tahap ini. Pilihan dibatasi pada "
                             "kategori proses yang sama.")
            elif rec.action == 'start':
                parts = []
                if not line.operator_id:
                    parts.append(_("Tahap ini belum punya operator."))
                elif line.operator_id.id != self.env.uid:
                    parts.append(_("Tahap ini atas nama operator lain."))
                if not line.workcenter_id:
                    parts.append(_("Mesin belum diisi, pilih mesin."))
                rec.info = u' '.join(parts) + u' ' + _("Lanjut mulai atas nama Anda?")
            else:
                rec.info = _("Tahap ini atas nama operator lain. Ambil alih tugas ini?")

    @api.multi
    def action_takeover(self):
        self.ensure_one()
        line = self.line_id
        old_op = line.operator_id
        old_wc = line.workcenter_id
        new_op = self.env.user
        aksi = dict(self._fields['action'].selection).get(self.action)
        notes = []

        if self.action in ('start', 'machine'):
            if not self.workcenter_id:
                raise UserError(_("Mesin wajib dipilih."))
            if line.workcenter_group_id not in self.workcenter_id.x_workcenter_group_ids:
                raise UserError(_(
                    "Mesin %s bukan untuk kategori proses %s.") % (
                    self.workcenter_id.name, line.workcenter_group_id.name or '-'))
            if self.workcenter_id.id != old_wc.id:
                line.with_context(line_internal=True, skip_change_log=True).write(
                    {'workcenter_id': self.workcenter_id.id})
                notes.append(_("Mesin tahap %(tahap)s %(arah)s oleh %(user)s (%(aksi)s).") % {
                    'tahap': line.workcenter_group_id.name or '-',
                    'arah': (_("diganti dari %(a)s ke %(b)s") % {
                        'a': old_wc.name, 'b': self.workcenter_id.name})
                    if old_wc else (_("diisi %s") % self.workcenter_id.name),
                    'user': new_op.name, 'aksi': aksi})

        if self.action != 'machine' and old_op.id != new_op.id:
            line.with_context(skip_change_log=True).write({'operator_id': new_op.id})
            notes.append(_(
                "Operator tahap %(tahap)s %(arah)s (ambil alih saat menekan %(aksi)s).") % {
                'tahap': line.workcenter_group_id.name or '-',
                'arah': (_("diganti dari %(a)s ke %(b)s") % {'a': old_op.name, 'b': new_op.name})
                if old_op else (_("diisi %s") % new_op.name),
                'aksi': aksi})

        for n in notes:
            line.ok_id.sudo().message_post(
                body=n, subtype='mail.mt_note', author_id=new_op.partner_id.id)

        ctx = dict((k, v) for k, v in self.env.context.items()
                   if not k.startswith('default_'))
        ctx['takeover_done'] = True
        rec = line.with_context(ctx)
        if self.action == 'machine':
            return {'type': 'ir.actions.client', 'tag': 'reload'}
        if self.action == 'result':
            return rec.action_open_result_form()
        if self.action == 'start':
            rec.action_start_line()
        else:
            rec.action_done_line()
        return {'type': 'ir.actions.client', 'tag': 'reload'}
