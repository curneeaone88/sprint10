# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import UserError


class SaleOrderDesign(models.Model):
    """Begitu SO di-confirm, tiap item yang punya SQ otomatis masuk antrean
    tim Desain (status Outstanding), kecuali data produknya sudah lengkap
    (mis. repeat order) -- langsung Selesai. Item tanpa SQ (mis. jasa
    pengiriman) tidak ikut alur desain sama sekali."""
    _inherit = 'sale.order'

    @api.multi
    def action_confirm(self):
        res = super(SaleOrderDesign, self).action_confirm()
        self.mapped('order_line')._init_design_status()
        return res

    @api.multi
    def action_cancel(self):
        res = super(SaleOrderDesign, self).action_cancel()
        # Batal -> status desain direset (kecuali item yang sudah punya OK),
        # supaya Confirm ulang dinilai dari awal sesuai kelengkapan data produk.
        lines = self.mapped('order_line').filtered(
            lambda l: l.x_design_status != 'na' and not (
                'ok_ids' in l._fields and l.ok_ids))
        # satu per satu: write() di lpj_sales mengharuskan satu record
        for line in lines:
            line.sudo()._set_design_status('na')
        return res


class SaleOrderLineDesign(models.Model):
    _inherit = 'sale.order.line'

    x_design_status = fields.Selection([
        ('na', 'Tidak Perlu Desain'),
        ('outstanding', 'Outstanding'),
        ('in_progress', 'Sedang Dikerjakan'),
        ('done', 'Selesai'),
    ], string='Status Desain', default='na', copy=False, index=True,
       help="Status kelengkapan data produk (Routing, Layout) oleh tim "
            "Desain untuk item SO yang punya SQ. OK hanya bisa dibuat kalau "
            "statusnya Selesai. Diubah lewat tombol di Kanban Desain, bukan "
            "digeser manual.")
    x_design_missing = fields.Char(
        string='Data yang Belum Lengkap',
        related='product_id.product_tmpl_id.x_design_missing', readonly=True)
    x_so_confirm_date = fields.Datetime(
        related='order_id.confirmation_date', string='Tgl Konfirmasi SO',
        store=True, readonly=True,
        help="Dipakai untuk mengurutkan Kanban Desain: yang paling lama "
             "dikonfirmasi ada di atas.")
    x_design_customer_id = fields.Many2one(
        'res.partner', related='order_id.partner_id', string='Customer',
        readonly=True)

    # ==== Penentuan status awal ====

    @api.multi
    def _init_design_status(self):
        """Dipanggil saat SO confirm / baris baru ditambah ke SO yang sudah
        confirm. Hanya menyentuh baris yang masih 'na' dan punya SQ."""
        for line in self.filtered(lambda l: l.x_design_status == 'na'
                                  and l.x_sq and l.product_id
                                  and not l.qty_delivered):
            tmpl = line.product_id.product_tmpl_id
            # Alur baru: produk hanya langsung 'Selesai' kalau SUDAH Unlock OK
            # (lengkap + approval AW/Layout). Produk yang terkunci lagi setelah
            # OK di-confirm (repeat order) tetap lewat Desain: cek + approval +
            # Unlock OK oleh tim Desain.
            if tmpl.x_can_be_production and not tmpl._get_design_missing():
                status = 'done'
            else:
                status = 'outstanding'
            line.sudo()._set_design_status(status)

    @api.multi
    def _set_design_status(self, status):
        """Ubah Status Desain lewat _write (level rendah) supaya tidak melewati
        write() Odoo / lpj_sales yang menolak perubahan pada SO locked dan butuh
        satu record. Kolom turunan (mis. Status OK) tetap dihitung ulang."""
        for line in self:
            line._write({'x_design_status': status})
        self.invalidate_cache(['x_design_status'], self.ids)
        self.modified(['x_design_status'])
        self.recompute()
        return True

    @api.model
    def _recompute_ok_status(self, lines=None):
        field = self._fields.get('x_ok_status')
        if field is None:
            return
        if lines is None:
            lines = self.sudo().search([
                ('order_id.state', 'in', ['sale', 'done']),
                ('x_sq', '!=', False), ('product_id', '!=', False)])
        if lines:
            self.env.add_todo(field, lines)
            self.recompute()

    @api.model
    def action_resync_design_status(self):
        """Nilai ulang Status Desain item SO yang SUDAH confirm tanpa perlu
        cancel/confirm ulang. Hanya item yang punya SQ, belum terkirim dan
        belum punya OK:
        - status belum ada (Tidak Perlu Desain) + data produk belum lengkap
          -> Outstanding; sudah lengkap -> Selesai
        - status Selesai tapi data produk (Routing/Layout) ternyata belum
          lengkap -> kembali Outstanding
        Item yang sedang Outstanding / Sedang Dikerjakan tidak diubah."""
        lines = self.sudo().search([
            ('order_id.state', 'in', ['sale', 'done']),
            ('x_design_status', 'in', ['na', 'done']),
            ('x_sq', '!=', False), ('product_id', '!=', False),
            ('qty_delivered', '=', 0)])
        if 'ok_ids' in self._fields:
            lines = lines.filtered(lambda l: not l.ok_ids)
        back = lines.filtered(
            lambda l: l.x_design_status == 'done'
            and l.product_id.product_tmpl_id._get_design_missing())
        # satu per satu: write() di lpj_sales mengharuskan satu record
        for line in back:
            line.sudo()._set_design_status('outstanding')
        lines.filtered(lambda l: l.x_design_status == 'na')._init_design_status()
        # Status OK (modul Produksi, kolom tersimpan) dihitung ulang untuk semua item SO
        # confirmed yang punya SQ -- data yang dimuat lewat SQL / impor bisa belum terhitung,
        # sehingga item tidak muncul di Planning Order Kerja walau Status Desain sudah benar.
        self._recompute_ok_status()
        return self.env.ref('lpj_design.action_design_status').read()[0]

    @api.model
    def read_group(self, domain, fields, groupby, offset=0, limit=None,
                   orderby=False, lazy=True):
        """Urutan kolom Kanban Desain: Outstanding, Sedang Dikerjakan, Selesai
        (bukan urutan abjad nilai di database)."""
        res = super(SaleOrderLineDesign, self).read_group(
            domain, fields, groupby, offset=offset, limit=limit,
            orderby=orderby, lazy=lazy)
        first = groupby[0] if isinstance(groupby, (list, tuple)) and groupby else groupby
        if first == 'x_design_status':
            order = ['na', 'outstanding', 'in_progress', 'done']

            def _key(g):
                v = g.get('x_design_status')
                v = v[0] if isinstance(v, (list, tuple)) else v
                return order.index(v) if v in order else len(order)
            res = sorted(res, key=_key)
        return res

    @api.model
    def create(self, vals):
        line = super(SaleOrderLineDesign, self).create(vals)
        if line.order_id.state in ('sale', 'done'):
            line._init_design_status()
        return line

    @api.model
    def search(self, args, offset=0, limit=None, order=None, count=False):
        if self.env.context.get('design_board') and not order:
            order = 'x_so_confirm_date asc, id asc'
        return super(SaleOrderLineDesign, self).search(
            args, offset=offset, limit=limit, order=order, count=count)

    @api.multi
    def write(self, vals):
        if 'x_design_status' in vals and not self.env.context.get('design_status_internal'):
            raise UserError(_(
                "Status Desain tidak bisa diubah manual atau digeser di "
                "Kanban. Gunakan tombol Mulai atau Selesai pada kartunya."))
        return super(SaleOrderLineDesign, self).write(vals)

    # ==== Aksi dari Kanban Desain ====

    @api.multi
    def action_design_start(self):
        lines = self.filtered(lambda l: l.x_design_status == 'outstanding')
        for line in lines:
            line.sudo()._set_design_status('in_progress')
        return True

    @api.multi
    def action_design_open_product(self):
        self.ensure_one()
        # Sekalian tandai Sedang Dikerjakan kalau masih Outstanding.
        self.action_design_start()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Master Product'),
            'res_model': 'product.template',
            'view_type': 'form',
            'view_mode': 'form',
            'res_id': self.product_id.product_tmpl_id.id,
            'target': 'current',
        }

    @api.multi
    def action_design_done(self):
        """Validasi kelengkapan lewat produknya, lalu semua item SO dari
        produk yang sama ikut Selesai."""
        for line in self:
            line.product_id.product_tmpl_id.action_mark_design_complete()
        return True
