# -*- coding: utf-8 -*-
from odoo import models, fields, api, _


class ProductTemplateOk(models.Model):
    """Smart button 'Order Kerja' di Master Product: berapa kali produk ini
    sudah dibuatkan OK (semua status)."""
    _inherit = 'product.template'

    x_ok_count = fields.Integer(
        string='Jumlah OK', compute='_compute_x_ok_count')

    @api.multi
    def _compute_x_ok_count(self):
        Ok = self.env['lpj.production.ok'].sudo()
        for rec in self:
            rec.x_ok_count = Ok.search_count(
                [('product_id.product_tmpl_id', '=', rec.id)])

    @api.multi
    def action_view_ok(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Order Kerja - %s') % self.display_name,
            'res_model': 'lpj.production.ok',
            'view_type': 'form',
            'view_mode': 'tree,form',
            'domain': [('product_id.product_tmpl_id', '=', self.id)],
            'context': {'search_default_active_ok': 0},
        }
