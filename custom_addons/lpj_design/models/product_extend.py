# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import UserError

from .code_master import sync_diecut_vals, sync_hotprint_vals


class ProductCategory(models.Model):
    _inherit = 'product.category'

    x_default_routing_id = fields.Many2one(
        'lpj.routing', string='Default Routing Produksi',
        help="Dipakai sebagai fallback kalau product-nya sendiri belum punya "
             "routing default.")


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    x_default_routing_id = fields.Many2one(
        'lpj.routing', string='Default Routing Produksi',
        help="Routing yang otomatis dipakai saat PPIC membuat OK untuk produk ini. "
             "Kalau kosong, sistem pakai default routing di Kategori Produk.")

    # x_length, x_width, x_bahan, x_diecut, x_satuan, x_type_roll SUDAH ADA
    # di product.template (didefinisikan lpj_product/models/models.py) --
    # tidak didefinisikan ulang di sini, cukup dipakai sebagai sumber default
    # untuk Data Forms OK (lihat production_ok.py: create()).
    #
    # Diecut Code & Hotprint Code BELUM ADA di master product -- baru
    # ditambahkan di sini sesuai permintaan.
    x_diecut_code_id = fields.Many2one(
        'lpj.diecut.code', string='Diecut Code',
        help="Pilih dari Master Diecut Code (Desain > Konfigurasi).")
    x_diecut_code = fields.Char(
        string='Diecut Code (teks)', readonly=True,
        help="Salinan teks dari pilihan Diecut Code, dipakai laporan/OK.")
    x_plate_ids = fields.One2many(
        'lpj.product.plate', 'product_tmpl_id', string='Hot Print Plate Code',
        help="Satu produk bisa punya lebih dari satu Hot Print Plate Code "
             "(pilih dari Master Hot Print Plate Code).")
    x_hotprint_ids = fields.One2many(
        'lpj.product.hotprint', 'product_tmpl_id', string='Hotprint Code',
        help="Satu produk bisa punya lebih dari satu Hotprint Code.")
    # Dipertahankan sebagai field gabungan (read-only) supaya kode lain yang
    # membaca x_hotprint_code tetap jalan; datanya kini dari x_hotprint_ids.
    x_hotprint_code = fields.Char(
        string='Hotprint Code (gabungan)', compute='_compute_x_hotprint_code')

    x_folder_cetak = fields.Date(
        string='Path File Cetak',
        help="Tanggal folder path file cetak (artwork) produk ini, diisi tim Desain. "
             "Otomatis terisi ke OK baru dan tercetak di Perintah Kerja.")
    x_can_be_production = fields.Boolean(
        string='Unlock OK', default=False, copy=False,
        help="Status Unlock OK: data desain produk sudah lengkap (Routing dan Layout) "
             "sehingga PPIC boleh membuat OK. Master produk baru SELALU berstatus "
             "Lock OK. Tidak dicentang manual: diset lewat tombol 'Unlock OK' "
             "(di form produk atau di Kanban Desain), yang memeriksa kelengkapannya "
             "dulu, atau otomatis saat SO confirm kalau datanya sudah lengkap. "
             "Tombol 'Lock OK' mengunci kembali (mis. ada revisi).")
    x_warna_cetak_ids = fields.Many2many(
        'lpj.warna.cetak.ref', 'product_tmpl_warna_cetak_rel', 'tmpl_id', 'ref_id',
        string='Acuan Warna Cetak',
        help="Acuan warna cetak produk ini (pilih dari master; master hanya "
             "bisa ditambah Manager Desain).")
    x_aw_approved = fields.Boolean(
        string='Check Silang AW (Artwork)', default=False, copy=False,
        help="Check silang Artwork oleh tim Desain. Wajib "
             "sebelum produk bisa di-Unlock OK. Direset tiap produk dikunci "
             "kembali (mis. setelah OK di-confirm).")
    x_aw_approved_by = fields.Many2one(
        'res.users', string='AW dicek silang oleh', copy=False, readonly=True)
    x_aw_approved_date = fields.Datetime(
        string='Tgl Check Silang AW', copy=False, readonly=True)
    x_layout_approved = fields.Boolean(
        string='Approval Layout', default=False, copy=False,
        help="Approval Layout oleh Manager Desain / Manager Produksi. Wajib "
             "sebelum produk bisa di-Unlock OK. Direset tiap produk dikunci "
             "kembali.")
    x_layout_approved_by = fields.Many2one(
        'res.users', string='Layout di-approve oleh', copy=False, readonly=True)
    x_layout_approved_date = fields.Datetime(
        string='Tgl Approval Layout', copy=False, readonly=True)
    x_design_missing = fields.Char(
        string='Data yang Belum Lengkap', compute='_compute_x_design_missing',
        help="Daftar data desain yang masih kosong: Routing, Layout.")

    # ==== Layout (untuk hitung m2 riil berbasis Meter Lari, bukan L x W x Qty) ====
    x_layout_qty_pcs = fields.Integer(
        string='Qty per Layout',
        help="Berapa pcs sticker/produk muat dalam satu bentangan layout cetak.")
    x_layout_width = fields.Float(
        string='Lebar Kertas (mm)', default=330.0,
        help="Lebar roll kertas yang dipakai, dalam MM -- default 330mm (33cm) "
             "sesuai standar Sprint, bisa di-override kalau ada produk yang "
             "pakai lebar lain.")
    x_layout_length = fields.Float(
        string='Panjang per Layout (mm)',
        help="Panjang kertas (dalam MM) untuk SATU layout -- tetap, dipakai "
             "ulang untuk order apa pun dari produk ini (tim desain desain "
             "sekali, dipakai berulang).")

    bom_line_ids = fields.One2many(
        'lpj.product.bom.line', 'product_tmpl_id', string='Bahan Baku (BOM)',
        help="Daftar bahan baku sederhana yang dipakai produk ini, dipakai untuk "
             "hitung konsumsi bahan & auto stock.picking saat OK divalidasi Done.")

    @api.model
    def create(self, vals):
        return super(ProductTemplate, self).create(
            sync_diecut_vals(self.env, vals))

    @api.multi
    def write(self, vals):
        if 'x_diecut_code_id' in vals or 'x_diecut_code' in vals:
            vals = sync_diecut_vals(self.env, vals)
        if vals.get('x_can_be_production') is False:
            # Produk dikunci kembali -> kedua approval harus diulang.
            vals = dict(vals, x_aw_approved=False, x_aw_approved_by=False,
                        x_aw_approved_date=False, x_layout_approved=False,
                        x_layout_approved_by=False, x_layout_approved_date=False)
        return super(ProductTemplate, self).write(vals)

    def _can_approve_design(self):
        u = self.env.user
        return bool(self.env.uid == 1 or
                    u.has_group('lpj_design.group_design_manager') or
                    u.has_group('lpj_product.group_produksi_manager'))

    @api.multi
    def action_approve_aw(self):
        u = self.env.user
        if not (self.env.uid == 1 or u.has_group('lpj_design.group_design_user')
                or u.has_group('lpj_product.group_produksi_manager')):
            raise UserError(_(
                "Check Silang AW (Artwork) hanya bisa dilakukan tim Desain."))
        for rec in self:
            rec.sudo().with_context(history_uid=self.env.uid).write({
                'x_aw_approved': True, 'x_aw_approved_by': self.env.uid,
                'x_aw_approved_date': fields.Datetime.now()})
        return True

    @api.multi
    def action_approve_layout(self):
        if not self._can_approve_design():
            raise UserError(_(
                "Approval Layout hanya bisa dilakukan Manager Desain atau "
                "Manager Produksi."))
        for rec in self:
            rec.sudo().with_context(history_uid=self.env.uid).write({
                'x_layout_approved': True, 'x_layout_approved_by': self.env.uid,
                'x_layout_approved_date': fields.Datetime.now()})
        return True

    @api.multi
    @api.depends('x_hotprint_ids.name', 'x_hotprint_ids.sequence')
    def _compute_x_hotprint_code(self):
        for rec in self:
            rec.x_hotprint_code = u', '.join(
                rec.x_hotprint_ids.sorted(lambda h: (h.sequence, h.id)).mapped('name'))

    @api.multi
    def get_default_routing(self):
        """Helper dipanggil saat create OK: product dulu, fallback ke kategori."""
        self.ensure_one()
        if self.x_default_routing_id:
            return self.x_default_routing_id
        if self.categ_id and self.categ_id.x_default_routing_id:
            return self.categ_id.x_default_routing_id
        return self.env['lpj.routing']

    @api.multi
    def get_ok_dataform_defaults(self):
        """Nilai default untuk tab 'Data Forms' pada OK, diambil dari master
        product -- dipanggil dari lpj.production.ok.create()."""
        self.ensure_one()
        return {
            'x_length': self.x_length,
            'x_width': self.x_width,
            'x_material_id': self.x_bahan.id if self.x_bahan else False,
            'x_satuan': self.x_satuan,
            'x_type_roll_id': self.x_type_roll.id if self.x_type_roll else False,
            'x_diecut_id': self.x_diecut.id if self.x_diecut else False,
            'x_bentuk_id': (self['x_bentuk'].id if 'x_bentuk' in self._fields
                            and self['x_bentuk'] else False),
            'x_warna_cetak_ids': [(6, 0, self.x_warna_cetak_ids.ids)],
            'x_diecut_code': self.x_diecut_code,
            'x_folder_cetak': self.x_folder_cetak,
            'x_diecut_code_id': self.x_diecut_code_id.id,
            'x_plate_ids': [(0, 0, {'sequence': p.sequence, 'code_id': p.code_id.id})
                            for p in self.x_plate_ids.sorted(lambda p: (p.sequence, p.id))],
            'x_hotprint_ids': [(0, 0, {'sequence': h.sequence, 'code_id': h.code_id.id,
                                       'name': h.name})
                               for h in self.x_hotprint_ids.sorted(lambda h: (h.sequence, h.id))],
            'x_feature_ids': [(6, 0, self.x_feature.ids)],
            # Notes OK default = "List Product in Layout" di Master Product
            # (field itu dari modul lpj_sales/lpj_product, jadi dicek dulu).
            'notes': (self['x_product_list_layout']
                      if 'x_product_list_layout' in self._fields else False),
        }

    @api.multi
    def _get_design_missing(self):
        """List nama data desain yang belum lengkap untuk produk ini."""
        self.ensure_one()
        missing = []
        if not self.get_default_routing():
            missing.append(_("Routing"))
        if not (self.x_layout_qty_pcs and self.x_layout_width and self.x_layout_length):
            missing.append(_("Layout"))
        return missing

    @api.multi
    @api.depends('x_default_routing_id', 'categ_id.x_default_routing_id',
                 'x_layout_qty_pcs', 'x_layout_width', 'x_layout_length')
    def _compute_x_design_missing(self):
        for rec in self:
            rec.x_design_missing = u', '.join(rec._get_design_missing())

    @api.multi
    def action_mark_design_complete(self):
        """Tim Desain menandai data produk lengkap. Diperiksa dulu (Routing,
        Layout), baru Bisa Produksi dicentang otomatis dan semua item SO
        (yang punya SQ) untuk produk ini ikut berstatus Selesai di Kanban
        Desain."""
        for rec in self:
            missing = rec._get_design_missing()
            if missing:
                raise UserError(_(
                    "Data produk '%s' belum lengkap: %s. Lengkapi dulu di "
                    "Master Product."
                ) % (rec.display_name, u', '.join(missing)))
            if not (rec.x_aw_approved and rec.x_layout_approved):
                waiting = []
                if not rec.x_aw_approved:
                    waiting.append(_("Check Silang AW (Artwork)"))
                if not rec.x_layout_approved:
                    waiting.append(_("Approval Layout"))
                raise UserError(_(
                    "Produk '%s' belum bisa di-Unlock OK. Belum ada: %s. "
                    "Minta tim Desain (Check Silang AW) / Manager Desain (Approval Layout) menyelesaikannya di "
                    "Master Product."
                ) % (rec.display_name, u', '.join(waiting)))
            rec.sudo().with_context(history_uid=self.env.uid).write(
                {'x_can_be_production': True})
        rec_ids = self.ids
        lines = self.env['sale.order.line'].sudo().search([
            ('product_id.product_tmpl_id', 'in', rec_ids),
            ('x_design_status', 'in', ['outstanding', 'in_progress'])])
        for line in lines:  # satu per satu (write lpj_sales butuh satu record)
            line.sudo()._set_design_status('done')
        return True

    @api.multi
    def action_reopen_design(self):
        """Buka kembali data desain (mis. ada revisi BOM/routing). Item SO
        yang berstatus Selesai dan BELUM punya OK kembali ke Sedang
        Dikerjakan, supaya OK tidak bisa dibuat sebelum desain selesai lagi."""
        self.sudo().with_context(history_uid=self.env.uid).write(
            {'x_can_be_production': False})
        lines = self.env['sale.order.line'].sudo().search([
            ('product_id.product_tmpl_id', 'in', self.ids),
            ('x_design_status', '=', 'done')])
        for line in lines:
            if 'ok_ids' in line._fields and line.ok_ids:
                continue  # sudah punya OK, jangan diutak-atik
            line.sudo()._set_design_status('in_progress')
        return True


class ProductHotprint(models.Model):
    """Daftar Hotprint Code per produk (one2many dari Master Product)."""
    _name = 'lpj.product.hotprint'
    _description = 'Hotprint Code Produk'
    _order = 'sequence, id'

    product_tmpl_id = fields.Many2one(
        'product.template', string='Produk', required=True,
        ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    code_id = fields.Many2one(
        'lpj.hotprint.code', string='Hotprint Code',
        help="Pilih dari Master Hotprint Code (Desain > Konfigurasi).")
    name = fields.Char(string='Hotprint Code (teks)', readonly=True)

    @api.model
    def create(self, vals):
        return super(ProductHotprint, self).create(sync_hotprint_vals(self.env, vals))

    @api.multi
    def write(self, vals):
        if 'code_id' in vals or 'name' in vals:
            vals = sync_hotprint_vals(self.env, vals)
        return super(ProductHotprint, self).write(vals)


class ProductPlate(models.Model):
    """Daftar Hot Print Plate Code per produk (one2many dari Master Product)."""
    _name = 'lpj.product.plate'
    _description = 'Hot Print Plate Code Produk'
    _order = 'sequence, id'

    product_tmpl_id = fields.Many2one(
        'product.template', string='Produk', required=True,
        ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    code_id = fields.Many2one(
        'lpj.hotprint.plate.code', string='Hot Print Plate Code', required=True)
    name = fields.Char(related='code_id.name', string='Kode', store=True, readonly=True)
