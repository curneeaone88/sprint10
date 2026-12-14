# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import UserError


class OkPendingWizard(models.TransientModel):
    """Popup alasan saat Supervisor mem-Pending OK."""
    _name = 'lpj.production.ok.pending'
    _description = 'Pending OK'

    ok_id = fields.Many2one('lpj.production.ok', string='OK', required=True, readonly=True)
    note = fields.Text(string='Catatan Pending', required=True,
                       help="Alasan OK ditunda (mis. menunggu bahan, revisi desain, permintaan customer).")

    @api.multi
    def action_confirm(self):
        self.ensure_one()
        if not (self.note or '').strip():
            raise UserError(_("Catatan Pending wajib diisi."))
        self.ok_id._do_pending(self.note)
        return {'type': 'ir.actions.client', 'tag': 'reload'}
