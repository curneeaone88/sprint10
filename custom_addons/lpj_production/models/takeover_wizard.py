# -*- coding: utf-8 -*-
from odoo import models, fields, api, _


class OkLineTakeover(models.TransientModel):
    """Popup konfirmasi 'Ambil alih tugas?' di papan operator.

    Muncul saat operator menekan Mulai / Input Hasil / Selesai pada tahap
    yang Operator-nya orang lain. Kalau dikonfirmasi, kolom Operator tahap
    itu langsung diganti dengan akun yang menekan (operator lama otomatis
    tidak melihat tugas itu lagi di 'Tugas Saya'), perubahan dicatat di
    histori OK, lalu aksi yang tadi ditekan dilanjutkan."""
    _name = 'lpj.production.ok.line.takeover'
    _description = 'Konfirmasi Ambil Alih Tugas Tahap'

    line_id = fields.Many2one(
        'lpj.production.ok.line', string='Tahap', required=True, readonly=True)
    action = fields.Selection([
        ('start', 'Mulai'),
        ('result', 'Input Hasil'),
        ('done', 'Selesai'),
    ], string='Aksi', required=True, readonly=True)
    ok_id = fields.Many2one(related='line_id.ok_id', readonly=True)
    workcenter_group_id = fields.Many2one(
        related='line_id.workcenter_group_id', readonly=True)
    old_operator_id = fields.Many2one(
        related='line_id.operator_id', string='Operator Saat Ini', readonly=True)

    @api.multi
    def action_takeover(self):
        self.ensure_one()
        line = self.line_id
        old = line.operator_id
        new = self.env.user
        if old.id != new.id:
            line.write({'operator_id': new.id})
            line.ok_id.message_post(
                body=_("Operator tahap %(tahap)s diganti dari %(lama)s ke %(baru)s "
                       "(ambil alih saat menekan %(aksi)s).") % {
                    'tahap': line.workcenter_group_id.name or '-',
                    'lama': old.name or '-',
                    'baru': new.name,
                    'aksi': dict(self._fields['action'].selection).get(self.action),
                },
                subtype='mail.mt_note')
        ctx = dict((k, v) for k, v in self.env.context.items()
                   if not k.startswith('default_'))
        ctx['takeover_done'] = True
        rec = line.with_context(ctx)
        if self.action == 'result':
            return rec.action_open_result_form()
        if self.action == 'start':
            rec.action_start_line()
        else:
            rec.action_done_line()
        return {'type': 'ir.actions.client', 'tag': 'reload'}
