# -*- coding: utf-8 -*-
from odoo import models, fields, api


class ResUsers(models.Model):
    _inherit = 'res.users'

    # Field turunan (TANPA kolom di tabel res_users, aman dimuat sebelum
    # upgrade). Dipakai untuk domain dropdown Operator. Pencarian memakai sudo
    # supaya PPIC/Produksi tidak perlu hak baca ke lpj.operator.login (di sana
    # ada hash PIN, hanya boleh dibaca Administrator).
    lpj_is_operator = fields.Boolean(
        string='Terdaftar di Login Operator', compute='_compute_lpj_is_operator',
        search='_search_lpj_is_operator')

    @api.multi
    def _lpj_operator_user_ids(self):
        recs = self.env['lpj.operator.login'].sudo().search([('active', '=', True)])
        return set(recs.mapped('user_id').ids)

    @api.multi
    def _compute_lpj_is_operator(self):
        ids = self._lpj_operator_user_ids()
        for rec in self:
            rec.lpj_is_operator = rec.id in ids

    @api.model
    def _search_lpj_is_operator(self, operator, value):
        ids = list(self._lpj_operator_user_ids())
        positive = (operator == '=') == bool(value)
        return [('id', 'in' if positive else 'not in', ids)]
