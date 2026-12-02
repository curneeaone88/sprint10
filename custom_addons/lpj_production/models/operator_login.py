# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError
from werkzeug.security import generate_password_hash


class OperatorLogin(models.Model):
    """Daftar operator yang tampil di halaman login tablet (/operator/login).

    Disimpan di tabel sendiri (BUKAN kolom baru di res.users), supaya kode
    modul ini aman dimuat sebelum modul di-upgrade."""
    _name = 'lpj.operator.login'
    _description = 'Login Operator (PIN)'
    _order = 'user_id'

    user_id = fields.Many2one(
        'res.users', string='Pengguna', required=True, ondelete='cascade',
        help="Akun operator. Akun dengan hak Administrator / Settings tidak "
             "bisa login lewat PIN.")
    name = fields.Char(related='user_id.name', string='Nama', readonly=True)
    active = fields.Boolean(
        string='Tampil di Login Operator', default=True,
        help="Hilangkan centang untuk menyembunyikan nama ini dari halaman "
             "login operator.")
    pin = fields.Char(
        string='PIN', compute='_compute_pin', inverse='_inverse_pin',
        help="4-8 digit angka. Isi untuk membuat atau mengganti PIN; "
             "kosongkan bila tidak ingin mengubah.")
    pin_hash = fields.Char(string='PIN (hash)', copy=False)
    fail_count = fields.Integer(string='Salah PIN Beruntun', copy=False, default=0)
    locked_until = fields.Datetime(string='PIN Terkunci Sampai', copy=False)

    _sql_constraints = [
        ('user_unique', 'unique(user_id)',
         'Pengguna ini sudah terdaftar di Login Operator.'),
    ]

    @api.multi
    def _compute_pin(self):
        for rec in self:
            rec.pin = False

    @api.multi
    def _inverse_pin(self):
        for rec in self:
            pin = (rec.pin or '').strip()
            if not pin:
                continue
            if not (pin.isdigit() and 4 <= len(pin) <= 8):
                raise ValidationError(_("PIN harus 4 sampai 8 digit angka."))
            rec.sudo().write({
                'pin_hash': generate_password_hash(pin),
                'fail_count': 0,
                'locked_until': False,
            })

    @api.multi
    def action_unlock_pin(self):
        self.sudo().write({'fail_count': 0, 'locked_until': False})
        return True
