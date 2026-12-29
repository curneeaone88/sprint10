# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import UserError


class SaleOrderExtendProduction(models.Model):
    """Smart button 'Order Kerja' di form SO, sesuai screenshot mockup Anda
    (tombol 'Order Kerja' di header form Sales Order) -- memudahkan tim sales
    memonitor proses produksi langsung dari SO tanpa pindah layar."""
    _inherit = 'sale.order'

    ok_ids = fields.One2many(
        'lpj.production.ok', 'sale_order_id', string='Order Kerja')
    ok_count = fields.Integer(compute='_compute_ok_count', string='Jumlah OK')

    @api.multi
    def _compute_ok_count(self):
        for rec in self:
            rec.ok_count = len(rec.ok_ids)

    @api.multi
    def action_view_ok(self):
        self.ensure_one()
        action = self.env.ref('lpj_production.action_production_ok').read()[0]
        action['domain'] = [('sale_order_id', '=', self.id)]
        action['context'] = {
            'default_sale_order_id': self.id,
        }
        return action


class SaleOrderLineExtendProduction(models.Model):
    """Tombol 'Create OK' per baris SO (lihat mockup daftar SO -> tombol
    Create OK di kolom paling kanan)."""
    _inherit = 'sale.order.line'

    ok_ids = fields.One2many(
        'lpj.production.ok', 'sale_order_line_id', string='Order Kerja')
    ok_count = fields.Integer(compute='_compute_ok_count', string='Jumlah OK')

    # Related fields dipakai di menu "Planning Order Kerja" (views/planning_view.xml)
    order_partner_id = fields.Many2one(
        'res.partner', related='order_id.partner_id', store=True, string='Customer')
    order_salesperson_id = fields.Many2one(
        'res.users', related='order_id.user_id', store=True, string='Sales')
    order_confirm_date = fields.Datetime(
        related='order_id.x_confirm_date', store=True, string='Confirmation Date')
    production_closed = fields.Boolean(
        string='Produksi Ditutup', copy=False,
        help="Ditandai otomatis kalau Supervisor Produksi memutuskan "
             "menutup SO Line ini meski Qty Production dari OK terakhir "
             "kurang dari Qty Plan (tidak dibuatkan OK susulan). Lihat "
             "lpj.production.ok.shortage.wizard.")

    x_ok_status = fields.Selection([
        ('need_ok', 'Perlu Dibuatkan OK'),
        ('has_ok', 'Sudah Ada OK'),
        ('fully_delivered', 'Sudah Terkirim Penuh (SO Lama)'),
        ('no_sq', 'Tanpa SQ (Tidak Perlu OK)'),
        ('waiting_design', 'Menunggu Desain'),
    ], string='Status OK', compute='_compute_x_ok_status', store=True,
       help="Dipakai untuk default Group By di menu Planning Order Kerja "
            "supaya admin PPIC gampang lihat baris SO mana yang masih "
            "perlu dibuatkan OK:\n"
            "- Perlu Dibuatkan OK: belum ada OK sama sekali dan Qty "
            "Delivered masih kurang dari Qty Order.\n"
            "- Sudah Ada OK: baris ini sudah punya minimal 1 OK.\n"
            "- Sudah Terkirim Penuh (SO Lama): Qty Delivered sudah >= Qty "
            "Order tapi belum pernah dibuatkan OK -- biasanya SO lama dari "
            "sebelum modul ini dipakai, sengaja dipisah supaya tombol "
            "'Create OK' tidak ikut muncul untuk baris ini.")

    @api.multi
    def _compute_ok_count(self):
        for rec in self:
            rec.ok_count = len(rec.ok_ids)

    @api.multi
    @api.depends('ok_ids', 'qty_delivered', 'product_uom_qty', 'x_design_status')
    def _compute_x_ok_status(self):
        for rec in self:
            if rec.ok_ids:
                rec.x_ok_status = 'has_ok'
            elif rec.product_uom_qty and rec.qty_delivered >= rec.product_uom_qty:
                rec.x_ok_status = 'fully_delivered'
            elif not rec.x_design_status or rec.x_design_status == 'na':
                rec.x_ok_status = 'no_sq'
            elif rec.x_design_status != 'done':
                rec.x_ok_status = 'waiting_design'
            else:
                rec.x_ok_status = 'need_ok'

    @api.multi
    def action_reprint_ok(self):
        """Buka popup Cetak Ulang (barang retur) untuk baris SO yang sudah
        pernah terkirim. Hanya PPIC / Supervisor / Manager Produksi."""
        self.ensure_one()
        u = self.env.user
        if not (self.env.uid == 1 or u.has_group('lpj_production.group_ppic')
                or u.has_group('lpj_product.group_produksi_supervisor')
                or u.has_group('lpj_product.group_produksi_manager')):
            raise UserError(_("Cetak Ulang hanya boleh dibuat oleh PPIC, Supervisor atau Manager."))
        if not self.x_sq:
            raise UserError(_("Item ini tidak punya SQ, jadi tidak diproses lewat OK."))
        if not self.qty_delivered:
            raise UserError(_(
                "Cetak Ulang hanya untuk item yang sudah pernah terkirim. "
                "Item ini belum terkirim -- gunakan Create OK biasa."))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Cetak Ulang (Retur)'),
            'res_model': 'lpj.production.ok.reprint.wizard',
            'view_type': 'form', 'view_mode': 'form', 'target': 'new',
            'context': {'default_sale_order_line_id': self.id},
        }

    @api.multi
    def action_create_ok(self):
        """Buat OK baru untuk baris SO ini. Routing default diambil dari
        product (fallback ke kategori produk) -- lihat product_extend.py.

        WAJIB: produk sudah berstatus Unlock OK, dan Routing & Layout-nya
        harus sudah terisi -- kalau belum, diblokir dengan reminder supaya
        PPIC menghubungi tim Desain, bukan bikin OK dengan data tidak lengkap."""
        self.ensure_one()
        product_tmpl = self.product_id.product_tmpl_id

        if not self.x_sq or self.x_design_status == 'na':
            raise UserError(_(
                "Item '%s' tidak punya SQ, jadi tidak perlu dibuatkan OK."
            ) % product_tmpl.display_name)
        if self.x_design_status != 'done':
            raise UserError(_(
                "Item '%s' masih menunggu tim Desain melengkapi data produk "
                "(status Desain: %s). OK baru bisa dibuat setelah Desain "
                "menandai selesai."
            ) % (product_tmpl.display_name,
                 dict(self._fields['x_design_status'].selection).get(self.x_design_status)))

        # Status Desain 'Selesai' sudah berarti desain meng-unlock item ini; produk
        # boleh sudah terkunci lagi (OK lain dari produk yang sama sudah di-confirm).
        if not product_tmpl.x_can_be_production and self.x_design_status != 'done':
            raise UserError(_(
                "Produk '%s' masih berstatus Lock OK. Data Routing dan "
                "Layout untuk produk ini kemungkinan "
                "belum lengkap. Hubungi tim Desain untuk melengkapi data "
                "produksi produk ini lalu klik Unlock OK sebelum OK bisa dibuat."
            ) % product_tmpl.display_name)

        routing = product_tmpl.get_default_routing()
        missing = []
        if not routing:
            missing.append(_("Routing"))
        if not (product_tmpl.x_layout_qty_pcs and product_tmpl.x_layout_width
                and product_tmpl.x_layout_length):
            missing.append(_("Layout"))
        if missing:
            raise UserError(_(
                "Produk '%s' sudah Unlock OK, tapi %s belum "
                "diisi lengkap di Master Product. Hubungi tim Desain untuk "
                "melengkapi data ini sebelum OK bisa dibuat."
            ) % (product_tmpl.display_name, ' & '.join(missing)))

        vals = {
            'sale_order_line_id': self.id,
            'routing_id': routing.id,
        }
        ok = self.env['lpj.production.ok'].create(vals)
        return {
            'type': 'ir.actions.act_window',
            'name': _('Order Kerja'),
            'res_model': 'lpj.production.ok',
            'view_type': 'form',
            'view_mode': 'form',
            'res_id': ok.id,
        }
