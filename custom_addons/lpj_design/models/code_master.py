# -*- coding: utf-8 -*-
"""Master Diecut Code & Hotprint Code (Konfigurasi Desain).

Produk / OK menyimpan pilihan master (Many2one), SEKALIGUS tetap menyimpan
teksnya (x_diecut_code / name) supaya laporan dan kode lama tetap jalan.
Nilai teks yang masuk tanpa master (import, loader, data lama) otomatis
dibuatkan masternya."""
from odoo import models, fields, api


class DiecutCode(models.Model):
    _name = 'lpj.diecut.code'
    _description = 'Master Diecut Code'
    _order = 'name'

    name = fields.Char(string='Diecut Code', required=True, index=True)
    active = fields.Boolean(default=True)
    note = fields.Char(string='Catatan')

    _sql_constraints = [
        ('name_unique', 'unique(name)', 'Diecut Code ini sudah ada di master.'),
    ]

    @api.model
    def create(self, vals):
        if vals.get('name'):
            vals['name'] = vals['name'].strip()
        return super(DiecutCode, self).create(vals)

    @api.multi
    def write(self, vals):
        if vals.get('name'):
            vals['name'] = vals['name'].strip()
        return super(DiecutCode, self).write(vals)


class HotprintCode(models.Model):
    _name = 'lpj.hotprint.code'
    _description = 'Master Hotprint Code'
    _order = 'name'

    name = fields.Char(string='Hotprint Code', required=True, index=True)
    active = fields.Boolean(default=True)
    note = fields.Char(string='Catatan')

    _sql_constraints = [
        ('name_unique', 'unique(name)', 'Hotprint Code ini sudah ada di master.'),
    ]

    @api.model
    def create(self, vals):
        if vals.get('name'):
            vals['name'] = vals['name'].strip()
        return super(HotprintCode, self).create(vals)

    @api.multi
    def write(self, vals):
        if vals.get('name'):
            vals['name'] = vals['name'].strip()
        return super(HotprintCode, self).write(vals)


class HotprintPlateCode(models.Model):
    _name = 'lpj.hotprint.plate.code'
    _description = 'Master Hot Print Plate Code'
    _order = 'name'

    name = fields.Char(string='Hot Print Plate Code', required=True, index=True)
    active = fields.Boolean(default=True)
    note = fields.Char(string='Catatan')

    _sql_constraints = [
        ('name_unique', 'unique(name)', 'Hot Print Plate Code ini sudah ada di master.'),
    ]

    @api.model
    def create(self, vals):
        if vals.get('name'):
            vals['name'] = vals['name'].strip()
        return super(HotprintPlateCode, self).create(vals)

    @api.multi
    def write(self, vals):
        if vals.get('name'):
            vals['name'] = vals['name'].strip()
        return super(HotprintPlateCode, self).write(vals)


def _master_id(env, model, name):
    """Id master dengan nama ini; dibuat kalau belum ada (juga yang nonaktif)."""
    name = (name or '').strip()
    if not name:
        return False
    M = env[model].sudo().with_context(active_test=False)
    rec = M.search([('name', '=', name)], limit=1)
    if not rec:
        rec = M.create({'name': name})
    return rec.id


def sync_diecut_vals(env, vals, id_field='x_diecut_code_id', text_field='x_diecut_code'):
    """Samakan pilihan master dan teks di vals (create/write)."""
    vals = dict(vals)
    if id_field in vals:
        rec = env['lpj.diecut.code'].sudo().browse(vals[id_field]) if vals[id_field] else None
        vals[text_field] = rec.name if rec else False
    elif vals.get(text_field):
        vals[id_field] = _master_id(env, 'lpj.diecut.code', vals[text_field])
        vals[text_field] = vals[text_field].strip()
    elif text_field in vals:
        vals[id_field] = False
    return vals


def sync_hotprint_vals(env, vals):
    """Untuk baris Hotprint (produk / OK): kolom code_id <-> name."""
    vals = dict(vals)
    if 'code_id' in vals:
        rec = env['lpj.hotprint.code'].sudo().browse(vals['code_id']) if vals['code_id'] else None
        vals['name'] = rec.name if rec else False
    elif vals.get('name'):
        vals['code_id'] = _master_id(env, 'lpj.hotprint.code', vals['name'])
        vals['name'] = vals['name'].strip()
    return vals


class WarnaCetakRef(models.Model):
    """Master Acuan Warna Cetak. Hanya Manager Desain yang boleh menambah/
    mengubah (lihat ir.model.access.csv); user lain hanya memilih."""
    _name = 'lpj.warna.cetak.ref'
    _description = 'Master Acuan Warna Cetak'
    _order = 'name'

    name = fields.Char(string='Acuan Warna Cetak', required=True, index=True)
    active = fields.Boolean(default=True)
    note = fields.Char(string='Catatan')

    _sql_constraints = [
        ('name_unique', 'unique(name)', 'Acuan Warna Cetak ini sudah ada di master.'),
    ]

    @api.model
    def create(self, vals):
        if vals.get('name'):
            vals['name'] = vals['name'].strip()
        return super(WarnaCetakRef, self).create(vals)

    @api.multi
    def write(self, vals):
        if vals.get('name'):
            vals['name'] = vals['name'].strip()
        return super(WarnaCetakRef, self).write(vals)
