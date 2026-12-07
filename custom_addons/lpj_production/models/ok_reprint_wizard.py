# -*- coding: utf-8 -*-
from datetime import datetime, timedelta

from odoo import models, fields, api, _
from odoo.exceptions import UserError


class ProductionOkReprintWizard(models.TransientModel):
    """Cetak Ulang (barang retur): membuat OK baru bertipe 'Cetak Ulang' untuk
    baris SO yang sudah terkirim. Tidak lewat Status Desain; Routing & Layout
    produk tetap harus lengkap. Bahan tetap dipotong saat OK Done seperti OK biasa."""
    _name = 'lpj.production.ok.reprint.wizard'
    _description = 'Wizard Cetak Ulang (Retur)'

    sale_order_line_id = fields.Many2one(
        'sale.order.line', string='Item SO', required=True, readonly=True)
    product_id = fields.Many2one(related='sale_order_line_id.product_id', readonly=True)
    qty_delivered = fields.Float(related='sale_order_line_id.qty_delivered',
                                 readonly=True, string='Qty Terkirim')
    qty_plan = fields.Float(string='Qty Cetak Ulang (pcs)', required=True)
    reason = fields.Text(string='Alasan Retur', required=True)
    retur_ref = fields.Char(
        string='Referensi Retur',
        help="Opsional: nomor receipt / retur / tiket (teks bebas).")
    duedate_kirim = fields.Datetime(string='Duedate Kirim')

    @api.multi
    def action_create(self):
        self.ensure_one()
        if self.qty_plan <= 0:
            raise UserError(_("Qty Cetak Ulang harus lebih dari 0."))
        sol = self.sale_order_line_id
        tmpl = sol.product_id.product_tmpl_id
        routing = tmpl.get_default_routing()
        missing = []
        if not routing:
            missing.append(_("Routing"))
        if not (tmpl.x_layout_qty_pcs and tmpl.x_layout_width and tmpl.x_layout_length):
            missing.append(_("Layout"))
        if missing:
            raise UserError(_(
                "Produk '%s': %s belum lengkap di Master Product. Hubungi tim Desain "
                "untuk melengkapinya sebelum Cetak Ulang."
            ) % (tmpl.display_name, ' & '.join(missing)))
        Ok = self.env['lpj.production.ok']
        parent = Ok.search([('sale_order_line_id', '=', sol.id)], order='id desc', limit=1)
        vals = {
            'sale_order_line_id': sol.id,
            'routing_id': routing.id,
            'order_type': 'reprint',
            'qty_plan': self.qty_plan,
            'reprint_reason': self.reason,
            'retur_ref': self.retur_ref or False,
        }
        if parent:
            vals['parent_ok_id'] = parent.id
        if self.duedate_kirim:
            vals['duedate_kirim'] = self.duedate_kirim
        ok = Ok.create(vals)
        try:
            with self.env.cr.savepoint():
                ok.sudo().message_post(
                    author_id=self.env.user.partner_id.id,
                    body=u'Cetak Ulang (retur) %s pcs. Alasan: %s%s' % (
                        int(self.qty_plan), self.reason,
                        (u' | Ref: %s' % self.retur_ref) if self.retur_ref else u''),
                    subtype='mail.mt_note')
        except Exception:
            pass
        return {
            'type': 'ir.actions.act_window', 'name': _('Order Kerja'),
            'res_model': 'lpj.production.ok', 'view_type': 'form',
            'view_mode': 'form', 'res_id': ok.id,
        }
