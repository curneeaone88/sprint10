# -*- coding: utf-8 -*-
import pytz
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError


class LpjShift(models.Model):
    """Master Shift kerja (rentang jam). Dipakai untuk melabeli tahap produksi
    berdasarkan waktu selesai (atau mulai) -- dasar report output per shift."""
    _name = 'lpj.shift'
    _description = 'Shift Produksi'
    _order = 'sequence, id'

    name = fields.Char(string='Nama Shift', required=True)
    sequence = fields.Integer(default=10)
    time_from = fields.Float(string='Jam Mulai', required=True,
                             help="Format jam, mis. 07:00")
    time_to = fields.Float(string='Jam Selesai', required=True,
                           help="Mis. 15:00. Kalau lebih kecil dari Jam Mulai, "
                                "shift melewati tengah malam (mis. 23:00 - 07:00).")
    active = fields.Boolean(default=True)

    _sql_constraints = [
        ('name_unique', 'unique(name)', 'Nama shift sudah ada.'),
    ]

    @api.constrains('time_from', 'time_to')
    def _check_times(self):
        for rec in self:
            if not (0 <= rec.time_from < 24) or not (0 <= rec.time_to <= 24):
                raise ValidationError(_("Jam shift harus antara 00:00 dan 24:00."))
            if rec.time_from == rec.time_to:
                raise ValidationError(_("Jam Mulai dan Jam Selesai tidak boleh sama."))

    def _contains(self, hour):
        self.ensure_one()
        if self.time_from < self.time_to:
            return self.time_from <= hour < self.time_to
        return hour >= self.time_from or hour < self.time_to

    @api.model
    def shift_for_datetime(self, dt_str):
        """Shift (record) untuk waktu UTC 'YYYY-MM-DD HH:MM:SS'; kosong kalau
        tidak ada shift yang mencakup jam itu."""
        if not dt_str:
            return self.browse()
        dt = fields.Datetime.from_string(dt_str)
        tzname = self.env.user.tz or self.env.context.get('tz') or 'Asia/Jakarta'
        try:
            local = pytz.utc.localize(dt).astimezone(pytz.timezone(tzname))
        except Exception:
            local = pytz.utc.localize(dt).astimezone(pytz.timezone('Asia/Jakarta'))
        hour = local.hour + local.minute / 60.0
        for shift in self.search([]):
            if shift._contains(hour):
                return shift
        return self.browse()
