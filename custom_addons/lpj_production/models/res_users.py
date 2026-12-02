# -*- coding: utf-8 -*-
from odoo import models, fields


class ResUsers(models.Model):
    _inherit = 'res.users'

    # One2many murni (tanpa kolom di tabel res_users), jadi aman dimuat
    # sebelum modul di-upgrade. Dipakai untuk domain dropdown Operator.
    lpj_operator_login_ids = fields.One2many(
        'lpj.operator.login', 'user_id', string='Login Operator')
