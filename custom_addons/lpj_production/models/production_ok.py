# -*- coding: utf-8 -*-
import cgi
import logging
import math
from datetime import timedelta

from odoo import models, fields, api, _
from odoo.exceptions import UserError
from odoo.addons.lpj_design.models.code_master import sync_diecut_vals, sync_hotprint_vals

_logger = logging.getLogger(__name__)


def _disp(rec, fname):
    """Nilai field dalam bentuk teks yang enak dibaca (untuk histori)."""
    f = rec._fields[fname]
    v = rec[fname]
    if f.type == 'many2one':
        return v.display_name or u''
    if f.type in ('many2many', 'one2many'):
        return u', '.join(v.mapped('display_name'))
    if f.type == 'selection':
        return dict(f._description_selection(rec.env)).get(v, v) or u''
    if f.type == 'boolean':
        return u'Ya' if v else u'Tidak'
    if f.type == 'float':
        return (u'%s' % round(v or 0.0, 2)).rstrip('0').rstrip('.') if v else u''
    if f.type == 'datetime':
        if not v:
            return u''
        return fields.Datetime.to_string(fields.Datetime.context_timestamp(
            rec, fields.Datetime.from_string(v)))[:16]
    return v or u''


def _snapshot(records, names):
    return dict((r.id, dict((n, _disp(r, n)) for n in names)) for r in records)


def _changes_html(rec, names, old):
    items = []
    for n in names:
        a, b = old.get(rec.id, {}).get(n, u''), _disp(rec, n)
        if a != b:
            items.append(u'<li><b>%s</b>: %s &rarr; %s</li>' % (
                cgi.escape(u'%s' % rec._fields[n].string, True),
                cgi.escape(u'%s' % (a or u'-'), True),
                cgi.escape(u'%s' % (b or u'-'), True)))
    return u'<ul>%s</ul>' % u''.join(items) if items else u''


OK_LOG_FIELDS = [
    'state', 'order_type', 'reprint_reason', 'retur_ref', 'manual_reason', 'product_id', 'routing_id', 'qty_plan', 'tolerance_pct',
    'qty_production', 'plan_ok', 'duedate_kirim', 'duedate_renego',
    'responsible_id', 'notes', 'x_folder_cetak', 'x_length', 'x_width',
    'x_material_id', 'x_satuan', 'x_type_roll_id', 'x_diecut_id', 'x_bentuk_id', 'x_warna_cetak_ids',
    'x_diecut_code', 'x_plate_ids', 'x_hotprint_ids', 'x_feature_ids',
]
SHORT_REASONS = [
    ('rusak', 'Rusak / waste lebih besar dari perkiraan'),
    ('bahan', 'Bahan habis / kurang'),
    ('mesin', 'Mesin bermasalah'),
    ('perintah', 'Perintah supervisor / PPIC'),
    ('lainnya', 'Lainnya'),
]

LINE_LOG_FIELDS = [
    'state', 'operator_id', 'workcenter_id', 'plan_date', 'date_start',
    'date_end', 'meter_lari', 'qty_pcs', 'qty_target', 'notes',
]



class ProductionOk(models.Model):
    """OK (Order Kerja) -- unit kerja utama, dibuat PPIC per SO Line.
    Non-MRP: tidak memakai mrp.production / Manufacturing Order.

    Routing OK Line (ok_line_ids) adalah SNAPSHOT dari master routing saat OK
    dibuat -- perubahan pada master routing (lpj.routing) tidak mengubah OK
    yang sudah ada, sama seperti pola sale.order.line yang copy dari
    product.template saat SO dibuat.
    """
    _name = 'lpj.production.ok'
    _description = 'Order Kerja (OK)'
    _inherit = ['mail.thread']
    _order = 'id desc'

    name = fields.Char(string='Nomor OK', required=True, copy=False,
                        readonly=True, default=lambda self: _('New'))

    # ==== Relasi ke SO ====
    sale_order_line_id = fields.Many2one(
        'sale.order.line', string='SO Line', ondelete='restrict',
        help="Baris pesanan yang menjadi dasar OK ini. Kosong = OK Manual "
             "(dibuat langsung dari Master Product, tanpa nomor SO).")
    is_manual = fields.Boolean(
        string='OK Manual', compute='_compute_is_manual', store=True,
        help="OK yang dibuat manual dari menu Order Kerja tanpa SO.")
    manual_reason = fields.Text(
        string='Alasan OK Manual', copy=False,
        help="WAJIB diisi sebelum OK Manual di-Confirm.")
    sale_order_id = fields.Many2one(
        'sale.order', string='Sales Order',
        related='sale_order_line_id.order_id', store=True, readonly=True)
    partner_id = fields.Many2one(
        'res.partner', string='Customer',
        related='sale_order_id.partner_id', store=True, readonly=True)
    product_id = fields.Many2one(
        'product.product', string='Product', index=True,
        help="Otomatis dari SO Line. Untuk OK Manual dipilih langsung.")
    source = fields.Char(
        string='Source', related='sale_order_line_id.x_customer_requirement',
        readonly=True, help="No. SQ (precosting) asal pesanan ini.")

    order_type = fields.Selection([
        ('new', 'New'),
        ('repeat', 'Repeat'),
        ('reprint', 'Cetak Ulang'),
    ], string='Order Type', default='new', required=True,
       help="New = artwork perlu ACC customer dulu (lihat Bagian 3.1 PRD). "
            "Repeat = artwork & ACC sebelumnya masih berlaku.")

    reprint_reason = fields.Text(
        string='Alasan Cetak Ulang', copy=False,
        help="Diisi lewat tombol Cetak Ulang di Planning OK (barang retur).")
    retur_ref = fields.Char(
        string='Referensi Retur', copy=False,
        help="Opsional: nomor receipt / retur / tiket terkait (teks bebas).")

    # ==== OK Susulan (shortage follow-up, lihat action_validate_done) ====
    parent_ok_id = fields.Many2one(
        'lpj.production.ok', string='OK Induk', readonly=True, copy=False,
        help="Diisi otomatis kalau OK ini dibuat sebagai OK susulan dari "
             "kekurangan qty OK sebelumnya.")
    followup_ok_ids = fields.One2many(
        'lpj.production.ok', 'parent_ok_id', string='OK Susulan')
    followup_ok_count = fields.Integer(compute='_compute_followup_ok_count')

    # ==== Qty & Routing ====
    # qty_plan SENGAJA bukan related field lagi (dulu related ke
    # sale_order_line_id.product_uom_qty) -- supaya OK susulan bisa punya
    # target qty sendiri (sisa kekurangan), bukan ikut qty total SO Line.
    # Default tetap diambil dari SO Line saat create() kalau tidak diisi manual.
    qty_plan = fields.Float(string='Qty Plan (pcs)')
    tolerance_pct = fields.Float(
        string='Toleransi (%)', default=0.0,
        help="Diisi PPIC. Qty Plan + Toleransi = target pcs yang dikerjakan "
             "produksi (dibulatkan ke atas). Qty Plan sendiri tetap qty SO.")
    qty_plan_tol = fields.Float(
        string='Qty Plan + Toleransi (pcs)', compute='_compute_qty_plan_tol',
        store=True, readonly=True)
    meter_lari_estimasi = fields.Float(
        string='Estimasi Meter Lari', compute='_compute_meter_lari_estimasi',
        digits=(16, 1), readonly=True,
        help="Perkiraan meter lari untuk mencapai Qty Plan + Toleransi: "
             "pcs / Qty per Layout x Panjang Layout (Master Product). "
             "Hanya acuan tim produksi.")
    qty_production = fields.Float(string='Qty Production (pcs)')
    m2_plan = fields.Float(
        string='M2 Plan', related='sale_order_line_id.x_sq.x_qty_m2',
        store=True, readonly=True,
        help="Diambil dari precosting (x.sales.quotation.x_qty_m2) -- "
             "single source of truth untuk target m2 pesanan asal.")
    m2_production = fields.Float(
        string='M2 Production', compute='_compute_m2_production', store=True,
        help="Dihitung otomatis dari Lebar Kertas (Master Product) x Total Meter Lari "
             "(dijumlah dari OK Line berkategori 'Sumber Konsumsi Bahan') -- "
             "BUKAN dari Length x Width x Qty, supaya mencerminkan pemakaian "
             "bahan yang riil (termasuk waste/nesting), bukan teori.")
    total_meter_lari = fields.Float(
        string='Total Meter Lari', compute='_compute_m2_production', store=True,
        help="Jumlah Meter Lari dari semua OK Line berkategori proses yang "
             "ditandai 'Sumber Konsumsi Bahan' (biasanya Cetak).")
    waste_bahan = fields.Float(
        string='Waste Bahan (M2)', compute='_compute_m2_production', store=True,
        help="M2 Production dikurangi total M2 sticker teoretis (Length x Width x "
             "Qty per Layout) dalam Total Meter Lari yang sama. Ini waste akibat "
             "nesting/layout (margin, celah antar-sticker) -- BUKAN reject/defect.")
    waste_percentage = fields.Float(
        string='Waste (%)', compute='_compute_m2_production', store=True,
        help="Waste Bahan dibagi M2 Production, dalam persen.")

    routing_id = fields.Many2one(
        'lpj.routing', string='Master Routing',
        help="Referensi routing master yang dipakai untuk generate OK Line "
             "saat tombol Confirm ditekan. Bisa kosong kalau OK Line diisi manual.")
    routing_display = fields.Char(
        string='Routing', compute='_compute_routing_display', store=True,
        help='Contoh: "Cetak + Plong + Packing" -- ringkasan tahapan OK Line.')

    ok_line_ids = fields.One2many(
        'lpj.production.ok.line', 'ok_id', string='Routing (OK Line)')

    # ==== Data Form (spesifikasi teknis job) ====
    x_length = fields.Float(string='Length (mm)')
    x_width = fields.Float(string='Width (mm)')
    x_material_id = fields.Many2one('x.config.bahan', string='Material')
    x_satuan = fields.Selection(
        selection='_selection_x_satuan', string='Satuan')
    x_type_roll_id = fields.Many2one('x.config_typeroll_product', string='Type Roll')
    x_diecut_id = fields.Many2one('x.config_diecut', string='Diecut')
    x_bentuk_id = fields.Many2one('x.config.bentuk', string='Bentuk')
    x_warna_cetak_ids = fields.Many2many(
        'lpj.warna.cetak.ref', 'lpj_production_ok_warna_cetak_rel', 'ok_id', 'ref_id',
        string='Acuan Warna Cetak',
        help="Salinan dari Master Product saat OK dibuat; masih bisa diubah.")
    x_diecut_code_id = fields.Many2one(
        'lpj.diecut.code', string='Diecut Code',
        help="Diisi dari Master Product, bisa diganti per OK (pilih dari Master Diecut Code).")
    x_diecut_code = fields.Char(string='Diecut Code (teks)', readonly=True)
    x_plate_ids = fields.One2many(
        'lpj.production.ok.plate', 'ok_id', string='Hot Print Plate Code',
        help="Diisi otomatis dari Master Product saat OK dibuat; bisa diubah per OK.")
    x_hotprint_ids = fields.One2many(
        'lpj.production.ok.hotprint', 'ok_id', string='Hotprint Code',
        help="Diisi otomatis dari Master Product saat OK dibuat; bisa diubah "
             "per OK. Satu OK bisa punya lebih dari satu Hotprint Code.")
    # Gabungan (read-only) untuk Cetak OK dan kode lain yang membaca field ini.
    x_hotprint_code = fields.Char(
        string='Hotprint Code (gabungan)', compute='_compute_x_hotprint_code')
    x_feature_ids = fields.Many2many(
        'x.feature.cost.precost', string='Feature',
        help="Default diambil dari Feature di master product, bisa "
             "ditambah/dikurangi manual per OK kalau diperlukan.")

    # Layout -- LIVE related ke Master Product (bukan snapshot/copy), karena
    # Layout memang konstan per produk (tidak berubah per order, sudah
    # dikonfirmasi). Read-only di sini, cuma buat informasi -- ubahnya lewat
    # form Master Product.
    x_layout_qty_pcs = fields.Integer(
        related='product_id.product_tmpl_id.x_layout_qty_pcs',
        string='Qty per Layout', readonly=True)
    x_layout_width = fields.Float(
        related='product_id.product_tmpl_id.x_layout_width',
        string='Lebar Kertas (mm)', readonly=True)
    x_layout_length = fields.Float(
        related='product_id.product_tmpl_id.x_layout_length',
        string='Panjang per Layout (mm)', readonly=True)

    # ==== Jadwal & Penanggung Jawab ====
    plan_ok = fields.Date(
        string='Plan OK',
        help="Rencana tanggal mulai produksi. WAJIB diisi sebelum OK di-Confirm.")
    x_ref_kirim = fields.Date(
        string='Tanggal Referensi Kirim', readonly=True, copy=False,
        help="Tanggal SO di-confirm + jumlah hari standar (Pengaturan "
             "Produksi). Dihitung sekali saat OK dibuat, tidak berubah kalau "
             "setting hari diubah belakangan. Jadi acuan awal Duedate Kirim.")
    duedate_kirim = fields.Datetime(
        string='Duedate Kirim', copy=False,
        help="Default = Tanggal Referensi Kirim. Hanya PPIC / Supervisor / "
             "Manager yang boleh mengubah.")
    duedate_renego = fields.Datetime(
        string='Renego Duedate Kirim', copy=False,
        help="Hasil renegosiasi tanggal kirim. Otomatis mengikuti Duedate Kirim "
             "setiap kali Duedate Kirim berubah (selama belum diubah manual), "
             "tapi tetap bisa diubah PPIC / Supervisor / Manager.")
    x_can_edit_duedate = fields.Boolean(
        string='Boleh Edit Duedate', compute='_compute_can_edit_duedate')
    responsible_id = fields.Many2one(
        'res.users', string='Responsible', default=lambda self: self.env.user)
    notes = fields.Text(string='Notes')
    x_folder_cetak = fields.Date(
        string='Path File Cetak',
        help="Tanggal folder path file cetak/artwork untuk job ini, diisi tim "
             "Desain atau PPIC. Ikut tercetak di lembar Perintah Kerja.")

    # ==== Status ====
    # to_validate: semua baris Routing sudah Done, TAPI belum otomatis jadi
    # Done -- perlu divalidasi manual oleh Supervisor/Manager Produksi
    # (action_validate_done) sebelum benar-benar Done & stock.picking dibuat.
    state = fields.Selection([
        ('draft', 'Draft'),
        ('confirmed', 'Confirmed'),
        ('in_progress', 'In Progress'),
        ('pending', 'Pending'),
        ('to_validate', 'Menunggu Validasi SPV'),
        ('done', 'Done'),
        ('cancel', 'Cancelled'),
    ], string='Status', default='draft', tracking=True, copy=False, index=True)

    pending_note = fields.Text(string='Catatan Pending', readonly=True, copy=False)
    pending_prev_state = fields.Char(string='Status Sebelum Pending', readonly=True, copy=False)
    pending_by = fields.Many2one('res.users', string='Di-pending oleh', readonly=True, copy=False)
    pending_date = fields.Datetime(string='Tanggal Pending', readonly=True, copy=False)

    date_done = fields.Datetime(
        string='Tanggal Selesai (Done)', readonly=True, copy=False,
        help="Terisi otomatis saat OK menjadi Done. Dipakai untuk laporan "
             "Produksi (Waste Bahan, Ketepatan Waktu).")
    delay_days = fields.Float(
        string='Telat (Hari)', compute='_compute_delay', store=True,
        group_operator='avg',
        help="Selisih hari tanggal Done terhadap Duedate Kirim. 0 kalau tepat "
             "waktu. Hanya untuk laporan Ketepatan Waktu.")
    ontime_status = fields.Selection([
        ('on_time', 'Tepat Waktu'),
        ('late', 'Telat'),
    ], string='Ketepatan Waktu', compute='_compute_delay', store=True)

    status_terakhir = fields.Char(
        string='Status Terakhir', compute='_compute_status_terakhir', store=True,
        help="Gabungan tahap/mesin yang sedang aktif + status baris itu, "
             "mis. \"Cetak - Konika (In Progress)\" -- dihitung otomatis dari "
             "ok_line_ids, supaya kelihatan tanpa buka tab Routing.")
    all_lines_done = fields.Boolean(
        string='Semua Routing Selesai', compute='_compute_all_lines_done', store=True,
        help="True hanya kalau OK Line ada isinya DAN semua baris sudah "
             "state Done. Dipakai supaya tombol 'Ajukan Validasi' di header "
             "cuma muncul SETELAH seluruh tahapan Routing benar-benar "
             "selesai dikerjakan -- bukan bisa diklik kapan saja selama "
             "status In Progress.")

    # ==== Stock (barang jadi) ====
    picking_id = fields.Many2one(
        'stock.picking', string='Stock Picking (Barang Jadi)', readonly=True, copy=False,
        help="Dibuat & divalidasi otomatis saat OK divalidasi Done oleh SPV "
             "(lihat models/stock_picking_auto.py). Qty mengikuti Qty "
             "Production. Tidak perlu input manual.")
    material_picking_id = fields.Many2one(
        'stock.picking', string='Stock Picking (Bahan Baku)', readonly=True, copy=False,
        help="Dibuat & divalidasi otomatis saat OK divalidasi Done, berdasarkan "
             "BOM produk (product.template.bom_line_ids) x M2/Qty Production.")

    # ==== Smart buttons ====
    qc_checklist_ids = fields.One2many(
        'lpj.production.qc.checklist', 'ok_id', string='Checklist QC')
    qc_checklist_count = fields.Integer(compute='_compute_qc_checklist_count')
    qc_checklist_pending_count = fields.Integer(compute='_compute_qc_checklist_count')

    @api.multi
    @api.depends('ok_line_ids', 'ok_line_ids.workcenter_group_id', 'ok_line_ids.sequence')
    def _compute_routing_display(self):
        for rec in self:
            names = rec.ok_line_ids.sorted(key=lambda l: l.sequence).mapped(
                'workcenter_group_id.name')
            rec.routing_display = u' + '.join([n for n in names if n])

    @api.multi
    @api.depends('ok_line_ids.state', 'ok_line_ids.workcenter_group_id',
                 'ok_line_ids.workcenter_id', 'ok_line_ids.sequence')
    def _compute_status_terakhir(self):
        state_labels = dict(self.env['lpj.production.ok.line'].fields_get(
            ['state'])['state']['selection'])
        for rec in self:
            lines = rec.ok_line_ids.sorted(key=lambda l: l.sequence)
            if not lines:
                rec.status_terakhir = False
                continue
            pending = lines.filtered(lambda l: l.state != 'done')
            target = pending[0] if pending else lines[-1]
            stage_name = target.workcenter_group_id.name or ''
            machine_name = target.workcenter_id.name if target.workcenter_id else ''
            state_label = state_labels.get(target.state, target.state)
            if machine_name:
                rec.status_terakhir = u"%s - %s (%s)" % (stage_name, machine_name, state_label)
            else:
                rec.status_terakhir = u"%s (%s)" % (stage_name, state_label)

    @api.multi
    @api.depends('ok_line_ids.state')
    def _compute_all_lines_done(self):
        for rec in self:
            lines = rec.ok_line_ids
            rec.all_lines_done = bool(lines) and all(l.state == 'done' for l in lines)

    @api.multi
    @api.depends('product_id', 'x_length', 'x_width', 'ok_line_ids.meter_lari',
                 'ok_line_ids.workcenter_group_id',
                 'ok_line_ids.workcenter_group_id.is_material_consumption_stage')
    def _compute_m2_production(self):
        for rec in self:
            material_lines = rec.ok_line_ids.filtered(
                lambda l: l.workcenter_group_id.is_material_consumption_stage)
            total_ml = sum(material_lines.mapped('meter_lari'))
            rec.total_meter_lari = total_ml

            tmpl = rec.product_id.product_tmpl_id
            lebar_mm = tmpl.x_layout_width or 0.0
            rec.m2_production = (lebar_mm / 1000.0) * total_ml

            # Waste bahan: M2 Production (riil, dari Meter Lari) dikurangi
            # luas sticker TEORETIS yang seharusnya muat dalam Meter Lari
            # yang sama, dihitung via rasio 1 layout (m2 sticker per layout
            # dibagi panjang 1 layout, dikali total meter lari).
            # Semua ukuran fisik di modul ini konsisten pakai MM supaya tidak
            # ada campur cm/mm yang bikin bingung konversi -- MM/1000 = Meter.
            panjang_layout_m = (tmpl.x_layout_length or 0.0) / 1000.0
            qty_per_layout = tmpl.x_layout_qty_pcs or 0
            if panjang_layout_m and qty_per_layout and rec.x_length and rec.x_width:
                m2_sticker_per_layout = (rec.x_length / 1000.0) * (rec.x_width / 1000.0) * qty_per_layout
                m2_sticker_total = (m2_sticker_per_layout / panjang_layout_m) * total_ml
                rec.waste_bahan = rec.m2_production - m2_sticker_total
                rec.waste_percentage = (
                    (rec.waste_bahan / rec.m2_production) * 100.0 if rec.m2_production else 0.0)
            else:
                rec.waste_bahan = 0.0
                rec.waste_percentage = 0.0

    @api.multi
    @api.depends('date_done', 'duedate_kirim')
    def _compute_delay(self):
        for rec in self:
            if rec.date_done and rec.duedate_kirim:
                done_day = fields.Date.from_string(
                    fields.Date.context_today(rec, fields.Datetime.from_string(rec.date_done)))
                due_day = fields.Date.from_string(
                    fields.Date.context_today(rec, fields.Datetime.from_string(rec.duedate_kirim)))
                diff = (done_day - due_day).days
                rec.delay_days = max(diff, 0)
                rec.ontime_status = 'late' if diff > 0 else 'on_time'
            else:
                rec.delay_days = 0.0
                rec.ontime_status = False

    @api.model
    def read_group(self, domain, fields, groupby, offset=0, limit=None,
                   orderby=False, lazy=True):
        """Kolom Kanban OK berurutan sesuai alur: Draft, Confirmed,
        In Progress, Menunggu Validasi, Done, Cancelled (bukan abjad), dan
        semua kolom selalu tampil walau kosong."""
        res = super(ProductionOk, self).read_group(
            domain, fields, groupby, offset=offset, limit=limit,
            orderby=orderby, lazy=lazy)
        first = groupby[0] if isinstance(groupby, (list, tuple)) and groupby else groupby
        if first == 'state':
            states = [k for k, _l in self._fields['state'].selection]
            labels = dict(self._fields['state'].selection)
            present = set(g.get('state') for g in res)
            if lazy or len(groupby) == 1:
                for key in states:
                    if key not in present:
                        res.append({
                            'state': key,
                            'state_count': 0,
                            '__domain': [('state', '=', key)] + list(domain),
                            '__context': {'group_by': list(groupby[1:])},
                        })
            res = sorted(res, key=lambda g: states.index(g.get('state'))
                         if g.get('state') in states else len(states))
        elif first == 'workcenter_id' and self.env.context.get('machine_board'):
            # Papan 'Semua OK per Mesin' (grup Mesin): satu kolom per mesin, semua mesin
            # tampil walau tidak ada tugas; 'Tanpa Mesin' di paling kanan.
            present = set()
            for g in res:
                wc = g.get('workcenter_id')
                present.add(wc[0] if wc else False)
            if lazy or len(groupby) == 1:
                for wc in self.env['mrp.workcenter'].sudo().search([]):
                    if wc.id not in present:
                        res.append({
                            'workcenter_id': (wc.id, wc.display_name),
                            'workcenter_id_count': 0,
                            '__domain': [('workcenter_id', '=', wc.id)] + list(domain),
                            '__context': {'group_by': list(groupby[1:])},
                        })
            def _sort_key(g):
                wc = g.get('workcenter_id')
                return (0, wc[1] or '') if wc else (1, '')
            res = sorted(res, key=_sort_key)
        return res

    @api.multi
    def _compute_can_edit_duedate(self):
        ok = self._user_can_edit_duedate()
        for rec in self:
            rec.x_can_edit_duedate = ok

    @api.model
    def _user_can_edit_duedate(self):
        u = self.env.user
        return bool(self.env.uid == 1 or
                    u.has_group('lpj_production.group_ppic') or
                    u.has_group('lpj_product.group_produksi_supervisor') or
                    u.has_group('lpj_product.group_produksi_manager'))

    @api.model
    def _calc_ref_days(self, sale_order, order_type, routing):
        """Prioritas: (1) Hari Referensi di Master Routing (>0);
        (2) aturan nominal SO (batas > 0 dan hari sisi yang kena > 0);
        (3) aturan jenis OK (New / Repeat); (4) 0."""
        if routing and routing.x_ref_days and routing.x_ref_days > 0:
            return routing.x_ref_days
        comp = self.env.user.company_id
        limit = (comp.x_ok_ref_nominal_limit or 0.0) * 1000000.0
        if limit > 0 and sale_order:
            if (sale_order.amount_total or 0.0) >= limit:
                days = comp.x_ok_ref_days_greater
            else:
                days = comp.x_ok_ref_days_lower
            if days and days > 0:
                return days
        if order_type in ('repeat', 'reprint'):
            return comp.x_ok_ref_days_repeat or 0
        return comp.x_ok_ref_days_new or 0

    @api.model
    def _calc_ref_kirim(self, sale_order, order_type=None, routing=None):
        """Tanggal SO confirm + hari (lihat _calc_ref_days)."""
        days = self._calc_ref_days(sale_order, order_type, routing)
        base = None
        conf = getattr(sale_order, 'confirmation_date', False) or \
            (sale_order and sale_order.date_order)
        if conf:
            base = fields.Datetime.from_string(conf)
            base = fields.Datetime.context_timestamp(self, base).date()
        else:
            base = fields.Date.from_string(fields.Date.context_today(self))
        return fields.Date.to_string(base + timedelta(days=days))

    @api.model
    def _selection_x_satuan(self):
        """Pilihan Satuan mengikuti Master Product (lpj_product), supaya nilai
        produk apa pun (sheet, roll, sheetfs, sheetkc, rollc, dst.) bisa
        disalin ke OK tanpa error 'Wrong value'. Nilai lama OK tetap valid."""
        base = [('sheet', 'Sheet'), ('roll', 'Roll'), ('fanfold', 'Fan Fold')]
        sel = self.env['product.template']._fields['x_satuan'].selection
        if callable(sel):
            sel = sel(self.env['product.template'])
        elif isinstance(sel, basestring):
            sel = getattr(self.env['product.template'], sel)()
        seen = set(k for k, _ in base)
        return base + [(k, v) for k, v in (sel or []) if k not in seen]

    @api.multi
    @api.depends('x_hotprint_ids.name', 'x_hotprint_ids.sequence')
    def _compute_x_hotprint_code(self):
        for rec in self:
            rec.x_hotprint_code = u', '.join(
                rec.x_hotprint_ids.sorted(lambda h: (h.sequence, h.id)).mapped('name'))

    @api.multi
    def _get_stages(self):
        """Daftar TAHAP OK ini, berurutan. Satu tahap = satu baris Routing beserta
        semua pecahannya (baris dengan 'Pecahan dari' = baris itu) -- mesin
        paralel tidak saling menunggu, berapa pun nomor Urutan pecahan (geser /
        urut ulang di tabel tidak mengubahnya). Urutan antar tahap mengikuti
        (Urutan, id) baris induknya."""
        self.ensure_one()
        groups, roots = {}, {}
        for l in self.ok_line_ids:
            root = l.split_root_id if (l.split_root_id and l.split_root_id.ok_id == self) else l
            roots[root.id] = root
            groups.setdefault(root.id, []).append(l.id)
        order = sorted(groups, key=lambda rid: (roots[rid].sequence, rid))
        Line = self.env['lpj.production.ok.line']
        return [Line.browse(groups[rid]) for rid in order]

    @api.multi
    def _log_changes(self, names, old):
        """Catat perubahan field penting OK ke histori (chatter). Tidak boleh
        menggagalkan proses utama, jadi dibungkus savepoint."""
        for rec in self:
            body = _changes_html(rec, names, old)
            if not body:
                continue
            try:
                with self.env.cr.savepoint():
                    rec.sudo().message_post(
                        body=body, subtype='mail.mt_note',
                        author_id=self.env.user.partner_id.id)
            except Exception:
                _logger.exception("Gagal mencatat histori OK %s", rec.id)

    @api.multi
    def write(self, vals):
        if 'x_diecut_code_id' in vals or 'x_diecut_code' in vals:
            vals = sync_diecut_vals(self.env, vals)
        if 'state' in vals and not self.env.context.get('ok_internal'):
            raise UserError(_(
                "Status OK tidak bisa diubah dengan cara digeser/diklik di "
                "Kanban atau status bar. Gunakan tombol proses di form OK."))
        if 'duedate_kirim' in vals and not self.env.context.get('ok_ref_skip') \
                and not self._user_can_edit_duedate():
            raise UserError(_(
                "Duedate Kirim hanya boleh diubah oleh PPIC, Supervisor atau Manager."))
        if 'duedate_renego' in vals and not self.env.context.get('ok_ref_skip') \
                and not self._user_can_edit_duedate():
            raise UserError(_(
                "Renego Duedate Kirim hanya boleh diubah oleh PPIC, Supervisor atau Manager."))
        follow_renego = []
        if 'duedate_kirim' in vals and 'duedate_renego' not in vals:
            # Renego ikut berubah kalau masih kosong / masih sama dengan Duedate lama
            follow_renego = [r.id for r in self
                             if not r.duedate_renego or r.duedate_renego == r.duedate_kirim]
        if 'tolerance_pct' in vals and not self._user_can_edit_duedate():
            raise UserError(_(
                "Toleransi (%) hanya boleh diubah oleh PPIC, Supervisor atau Manager."))
        if vals.get('state') == 'done':
            vals = dict(vals, date_done=fields.Datetime.now())
        elif vals.get('state') and vals['state'] != 'done':
            vals = dict(vals, date_done=False)
        log_names = [n for n in OK_LOG_FIELDS if n in vals]
        old_log = _snapshot(self, log_names) if log_names else {}
        res = super(ProductionOk, self).write(vals)
        if log_names:
            self._log_changes(log_names, old_log)
        if follow_renego:
            for rec in self.browse(follow_renego):
                rec.with_context(ok_ref_skip=True).write(
                    {'duedate_renego': rec.duedate_kirim})
        if ('routing_id' in vals or 'order_type' in vals) and \
                not self.env.context.get('ok_ref_skip'):
            # OK masih Draft: hitung ulang Tanggal Referensi kalau routing /
            # jenis OK berubah; Duedate ikut berubah kalau belum diubah manual.
            for rec in self.filtered(lambda r: r.state == 'draft' and r.sale_order_id):
                new_ref = rec._calc_ref_kirim(
                    rec.sale_order_id, rec.order_type, rec.routing_id)
                if new_ref == rec.x_ref_kirim:
                    continue
                upd = {'x_ref_kirim': new_ref}
                follows = (not rec.duedate_kirim) or \
                    rec.duedate_kirim[:10] == rec.x_ref_kirim
                if follows and 'duedate_kirim' not in vals:
                    upd['duedate_kirim'] = new_ref + ' 00:00:00'
                rec.with_context(ok_ref_skip=True).write(upd)
        return res

    @api.constrains('tolerance_pct')
    def _check_tolerance_pct(self):
        for rec in self:
            if rec.tolerance_pct < 0 or rec.tolerance_pct > 100:
                raise UserError(_("Toleransi (%) harus antara 0 dan 100."))

    @api.depends('qty_plan', 'tolerance_pct')
    def _compute_qty_plan_tol(self):
        for rec in self:
            qty = (rec.qty_plan or 0.0) * (1.0 + (rec.tolerance_pct or 0.0) / 100.0)
            rec.qty_plan_tol = math.ceil(round(qty, 6))

    @api.depends('qty_plan_tol', 'product_id.product_tmpl_id.x_layout_qty_pcs',
                 'product_id.product_tmpl_id.x_layout_length')
    def _compute_meter_lari_estimasi(self):
        for rec in self:
            tmpl = rec.product_id.product_tmpl_id
            per_layout = tmpl.x_layout_qty_pcs or 0
            panjang_m = (tmpl.x_layout_length or 0.0) / 1000.0
            if per_layout and panjang_m:
                rec.meter_lari_estimasi = rec.qty_plan_tol / float(per_layout) * panjang_m
            else:
                rec.meter_lari_estimasi = 0.0

    @api.multi
    def _get_jumlah_layout(self):
        """Jumlah layout = Total Meter Lari OK / Panjang per Layout produk.
        Dipakai sebagai basis tunggal perhitungan konsumsi BOM (lihat
        stock_picking_auto.py::_get_material_consumption()) -- semua bahan
        di BOM dihitung qty_per_unit (per 1 layout) x jumlah layout ini."""
        self.ensure_one()
        tmpl = self.product_id.product_tmpl_id
        panjang_layout_m = (tmpl.x_layout_length or 0.0) / 1000.0
        if not panjang_layout_m:
            return 0.0
        return self.total_meter_lari / panjang_layout_m

    @api.multi
    def _compute_qc_checklist_count(self):
        for rec in self:
            rec.qc_checklist_count = len(rec.qc_checklist_ids)
            rec.qc_checklist_pending_count = len(
                rec.qc_checklist_ids.filtered(lambda c: c.state != 'done'))

    @api.multi
    def _compute_followup_ok_count(self):
        for rec in self:
            rec.followup_ok_count = len(rec.followup_ok_ids)

    @api.multi
    @api.depends('sale_order_line_id')
    def _compute_is_manual(self):
        for rec in self:
            rec.is_manual = not rec.sale_order_line_id

    @api.onchange('product_id')
    def _onchange_product_manual(self):
        if not self.sale_order_line_id:
            tmpl = self.product_id.product_tmpl_id
            if tmpl:
                routing = tmpl.get_default_routing()
                if routing:
                    self.routing_id = routing

    def _can_create_manual(self):
        u = self.env.user
        return bool(self.env.uid == 1 or u.has_group('lpj_production.group_ppic')
                    or u.has_group('lpj_product.group_produksi_supervisor')
                    or u.has_group('lpj_product.group_produksi_manager'))

    @api.model
    def create(self, vals):
        if not vals.get('sale_order_line_id'):
            if not self.env.context.get('lpj_import') and not self._can_create_manual():
                raise UserError(_(
                    "OK Manual (tanpa SO) hanya boleh dibuat oleh PPIC, Supervisor atau Manager."))
            if not vals.get('product_id'):
                raise UserError(_("OK Manual: Product wajib dipilih."))
        if vals.get('name', _('New')) == _('New'):
            vals['name'] = self.env['ir.sequence'].next_by_code('lpj.production.ok') or _('New')

        # Default-populate tab "Data Forms" dari master product (Length,
        # Width, Material, Satuan, Type Roll, Diecut, Diecut Code, Hotprint
        # Code, Feature) -- tetap bisa di-override manual di vals kalau
        # memang perlu beda dari master untuk job tertentu.
        sol = self.env['sale.order.line'].browse(vals.get('sale_order_line_id') or [])
        if sol:
            vals['product_id'] = sol.product_id.id
        if not sol and vals.get('product_id'):
            tmpl0 = self.env['product.product'].browse(vals['product_id']).product_tmpl_id
            if not vals.get('routing_id'):
                r0 = tmpl0.get_default_routing()
                if r0:
                    vals['routing_id'] = r0.id
            for field_name, value in tmpl0.get_ok_dataform_defaults().items():
                if not vals.get(field_name):
                    vals[field_name] = value
            if not vals.get('x_ref_kirim'):
                vals['x_ref_kirim'] = self._calc_ref_kirim(
                    self.env['sale.order'], vals.get('order_type'),
                    self.env['lpj.routing'].browse(vals['routing_id'])
                    if vals.get('routing_id') else self.env['lpj.routing'])
            if not vals.get('duedate_kirim'):
                vals['duedate_kirim'] = vals['x_ref_kirim'] + ' 00:00:00'
            if vals.get('duedate_kirim') and not vals.get('duedate_renego'):
                vals['duedate_renego'] = vals['duedate_kirim']
        if sol:
            product_tmpl = sol.product_id.product_tmpl_id
            if product_tmpl:
                defaults = product_tmpl.get_ok_dataform_defaults()
                for field_name, value in defaults.items():
                    if not vals.get(field_name):
                        vals[field_name] = value

            # Order Type default dari precosting (x.sales.quotation.x_repeat_order)
            # via SO Line -- tetap bisa diubah manual di OK kalau diperlukan.
            if not vals.get('order_type') and sol.x_sq:
                vals['order_type'] = 'repeat' if sol.x_sq.x_repeat_order else 'new'

            # Qty Plan default dari SO Line -- bukan related lagi, jadi harus
            # di-default manual di sini supaya OK "normal" (bukan susulan)
            # tetap otomatis terisi seperti sebelumnya.
            if not vals.get('qty_plan'):
                vals['qty_plan'] = sol.product_uom_qty

            # Tanggal Referensi Kirim & default Duedate Kirim
            if not vals.get('x_ref_kirim'):
                vals['x_ref_kirim'] = self._calc_ref_kirim(
                    sol.order_id, vals.get('order_type'),
                    self.env['lpj.routing'].browse(vals.get('routing_id') or [])
                    if vals.get('routing_id') else self.env['lpj.routing'])
            if not vals.get('duedate_kirim'):
                vals['duedate_kirim'] = vals['x_ref_kirim'] + ' 00:00:00'
            if vals.get('duedate_kirim') and not vals.get('duedate_renego'):
                vals['duedate_renego'] = vals['duedate_kirim']

        vals = sync_diecut_vals(self.env, vals)
        record = super(ProductionOk, self).create(vals)
        if self.env.context.get('lpj_import'):
            return record
        try:
            with self.env.cr.savepoint():
                record.sudo().message_post(
                    author_id=self.env.user.partner_id.id,
                    body=u'OK dibuat%s.' % (
                        (u' dari SO %s' % cgi.escape(record.sale_order_id.name, True))
                        if record.sale_order_id else u''),
                    subtype='mail.mt_note')
        except Exception:
            _logger.exception("Gagal mencatat pembuatan OK")
        return record

    # ==== Actions ====

    @api.multi
    def action_confirm(self):
        """Draft -> Confirmed. Plan OK WAJIB sudah diisi, dan Routing WAJIB
        ada isinya (baik dari Master Routing yang di-generate, atau diisi
        manual) sebelum bisa Confirm -- OK tanpa Routing tidak ada gunanya
        karena tidak ada tahap yang bisa dikerjakan/dipantau."""
        for rec in self:
            if rec.is_manual and not (rec.manual_reason or '').strip():
                raise UserError(_(
                    "OK Manual (tanpa SO) WAJIB diisi Alasan OK Manual sebelum di-Confirm."))
            if rec.is_manual and (rec.qty_plan or 0) <= 0:
                raise UserError(_("Qty Plan wajib diisi (lebih dari 0) sebelum di-Confirm."))
            if not rec.plan_ok:
                raise UserError(_(
                    "Plan OK (rencana tanggal mulai produksi) wajib diisi "
                    "sebelum OK ini bisa di-Confirm."))
            if not rec.ok_line_ids:
                rec._generate_ok_lines_from_routing()
            if not rec.ok_line_ids:
                raise UserError(_(
                    "Routing belum diisi -- pilih Master Routing, atau isi "
                    "tabel Routing secara manual, sebelum OK ini bisa di-Confirm."))
            # Plan Date tiap baris routing default = Plan OK (yang sudah
            # diisi manual per baris tidak ditimpa).
            rec.ok_line_ids.filtered(lambda l: not l.plan_date).write(
                {'plan_date': rec.plan_ok})
            rec.with_context(ok_internal=True).write({'state': 'confirmed'})
            rec._relock_product()
        return True

    @api.multi
    def _relock_product(self):
        """Setelah OK di-confirm, Master Product kembali Lock OK (dan approval
        AW/Layout direset): repeat order berikutnya wajib lewat tim Desain
        (cek master + approval + Unlock OK). Item SO lain yang sudah Selesai
        di Desain tidak berubah."""
        self.ensure_one()
        tmpl = self.product_id.product_tmpl_id
        if tmpl and 'x_can_be_production' in tmpl._fields and tmpl.x_can_be_production:
            tmpl.sudo().with_context(history_uid=self.env.uid).write(
                {'x_can_be_production': False})
            try:
                with self.env.cr.savepoint():
                    tmpl.sudo().message_post(
                        body=u'Dikunci otomatis (Lock OK) karena OK %s di-confirm.' % (
                            cgi.escape(self.name or u'', True)),
                        subtype='mail.mt_note',
                        author_id=self.env.user.partner_id.id)
            except Exception:
                pass

    @api.multi
    def _generate_ok_lines_from_routing(self):
        """Generate OK Line dari Master Routing -- cuma copy KATEGORI
        tahapan (workcenter_group_id) dari tiap baris routing. Mesin
        spesifik (workcenter_id) sengaja dikosongkan di sini, supaya
        PPIC/operator yang memilih sendiri -- pilihannya otomatis
        terbatas ke mesin yang kategorinya sesuai (lihat domain
        workcenter_id di ProductionOkLine)."""
        self.ensure_one()
        if not self.routing_id:
            return
        Line = self.env['lpj.production.ok.line']
        for line in self.routing_id.line_ids.sorted(key=lambda l: l.sequence):
            Line.create({
                'ok_id': self.id,
                'sequence': line.sequence,
                'workcenter_group_id': line.workcenter_group_id.id,
                'workcenter_id': False,
            })

    @api.multi
    def action_start(self):
        """Confirmed -> In Progress. Bisa diklik manual, atau dipanggil
        otomatis dari ProductionOkLine.action_start_line() saat baris
        pertama mulai dikerjakan."""
        self.filtered(lambda r: r.state == 'confirmed').with_context(
            ok_internal=True).write({'state': 'in_progress'})
        return True

    @api.multi
    def action_request_validation(self):
        """In Progress -> Menunggu Validasi SPV. Tombol ini di header SENGAJA
        disembunyikan (lihat all_lines_done & views/production_ok_view.xml)
        sampai SEMUA baris Routing (ok_line_ids) sudah Done -- tidak lagi
        bisa diklik lebih awal/prematur. Guard di sini cuma jaga-jaga kalau
        dipanggil lewat jalur lain (mis. automation/API), bukan cuma andalkan
        UI. TIDAK langsung Done -- itu keputusan sengaja (butuh validasi SPV
        Produksi, lihat action_validate_done)."""
        for rec in self:
            if rec.state != 'in_progress':
                continue
            if not rec.all_lines_done:
                raise UserError(_(
                    "Belum bisa mengajukan validasi -- masih ada baris Routing "
                    "yang belum Done."))
        self.filtered(lambda r: r.state == 'in_progress').with_context(
            ok_internal=True).write({'state': 'to_validate'})
        return True

    @api.multi
    def action_validate_done(self):
        """Menunggu Validasi SPV -> Done. Cuma Supervisor/Manager Produksi
        yang boleh menjalankan ini. Aturan:
        - Qty Production WAJIB > 0.
        - M2 Production sudah otomatis kehitung (computed field, dari Total
          Meter Lari x Lebar Kertas) -- tidak perlu dihitung ulang di sini.
        - stock.picking barang jadi otomatis dibuat, qty ikut Qty Production.
        - stock.picking bahan baku (BOM) otomatis dibuat, qty ikut BOM
          (qty per layout) x jumlah layout (Total Meter Lari / Panjang
          per Layout).
        - Kalau Qty Production < Qty Plan, buka wizard tanya mau bikin OK
          susulan untuk sisa qty, atau SO Line ini dianggap selesai (ditutup)
          meski kurang."""
        for rec in self:
            if not self.env.user.has_group('lpj_product.group_produksi_supervisor'):
                raise UserError(_(
                    "Hanya Supervisor/Manager Produksi yang boleh memvalidasi "
                    "penyelesaian OK."))
            if rec.state != 'to_validate':
                raise UserError(_(
                    "OK ini belum di tahap 'Menunggu Validasi SPV'."))
            if not rec.qty_production:
                raise UserError(_(
                    "Qty Production wajib diisi sebelum OK bisa divalidasi selesai."))

            rec.with_context(ok_internal=True).write({'state': 'done'})
            rec._trigger_auto_stock_picking()
            rec._trigger_auto_material_picking()

        # Cek shortage SETELAH semua record di-Done-kan (biar konsisten kalau
        # dipanggil untuk banyak record sekaligus) -- wizard cuma dibuka
        # kalau action ini dipanggil untuk SATU record (dari tombol form).
        if len(self) == 1 and self.qty_production < self.qty_plan:
            return {
                'type': 'ir.actions.act_window',
                'name': _('Qty Production Kurang dari Plan'),
                'res_model': 'lpj.production.ok.shortage.wizard',
                'view_type': 'form',
                'view_mode': 'form',
                'target': 'new',
                'context': {'default_ok_id': self.id},
            }
        return True

    @api.multi
    def action_done(self):
        """Selesaikan OK secara manual, LANGSUNG dari status apa pun yang
        masih aktif (bypass tahap Menunggu Validasi) -- dipakai kalau SPV
        perlu menutup OK dengan cepat tanpa lewat alur normal. Tetap
        menjalankan aturan qty/m2 yang sama seperti action_validate_done."""
        for rec in self:
            if not self.env.user.has_group('lpj_product.group_produksi_supervisor'):
                raise UserError(_(
                    "Hanya Supervisor/Manager Produksi yang boleh menyelesaikan OK."))
            if not rec.qty_production:
                raise UserError(_(
                    "Qty Production wajib diisi sebelum OK bisa diselesaikan."))
            rec.with_context(ok_internal=True).write({'state': 'done'})
            rec._trigger_auto_stock_picking()
            rec._trigger_auto_material_picking()
        if len(self) == 1 and self.qty_production < self.qty_plan:
            return {
                'type': 'ir.actions.act_window',
                'name': _('Qty Production Kurang dari Plan'),
                'res_model': 'lpj.production.ok.shortage.wizard',
                'view_type': 'form',
                'view_mode': 'form',
                'target': 'new',
                'context': {'default_ok_id': self.id},
            }
        return True

    @api.model
    def _user_is_spv(self):
        u = self.env.user
        return bool(u.has_group('lpj_product.group_produksi_supervisor')
                    or u.has_group('lpj_product.group_produksi_manager')
                    or u.id == 1)

    @api.multi
    def action_pending(self):
        """Buka popup alasan Pending (hanya Supervisor)."""
        self.ensure_one()
        if not self._user_is_spv():
            raise UserError(_("Hanya Supervisor Produksi yang boleh mem-Pending OK."))
        if self.state not in ('confirmed', 'in_progress'):
            raise UserError(_("Pending hanya untuk OK berstatus Confirmed atau In Progress."))
        view = self.env.ref('lpj_production.view_ok_pending_wizard_form')
        return {
            'type': 'ir.actions.act_window', 'name': _('Pending OK'),
            'res_model': 'lpj.production.ok.pending', 'view_type': 'form',
            'view_mode': 'form', 'views': [(view.id, 'form')], 'target': 'new',
            'context': {'default_ok_id': self.id},
        }

    @api.multi
    def _do_pending(self, note):
        for rec in self:
            if not self._user_is_spv():
                raise UserError(_("Hanya Supervisor Produksi yang boleh mem-Pending OK."))
            if rec.state not in ('confirmed', 'in_progress'):
                raise UserError(_("Pending hanya untuk OK berstatus Confirmed atau In Progress."))
            if not (note or '').strip():
                raise UserError(_("Catatan Pending wajib diisi."))
            rec.with_context(ok_internal=True).write({
                'pending_prev_state': rec.state, 'state': 'pending',
                'pending_note': note.strip(), 'pending_by': self.env.uid,
                'pending_date': fields.Datetime.now()})
            rec.message_post(
                body=_(u"OK di-PENDING oleh %s. Catatan: %s") % (self.env.user.name, note.strip()),
                subtype='mail.mt_note', author_id=self.env.user.partner_id.id)
        return True

    @api.multi
    def action_resume_pending(self):
        """Lanjutkan OK yang Pending (hanya Supervisor): kembali ke status sebelumnya."""
        for rec in self:
            if not self._user_is_spv():
                raise UserError(_("Hanya Supervisor Produksi yang boleh melanjutkan OK Pending."))
            if rec.state != 'pending':
                continue
            back = rec.pending_prev_state if rec.pending_prev_state in ('confirmed', 'in_progress') else 'confirmed'
            rec.with_context(ok_internal=True).write({'state': back})
            rec.message_post(
                body=_(u"OK dilanjutkan dari Pending oleh %s (kembali ke %s).") % (
                    self.env.user.name, back),
                subtype='mail.mt_note', author_id=self.env.user.partner_id.id)
        return True

    @api.multi
    def action_cancel(self):
        self.with_context(ok_internal=True).write({'state': 'cancel'})
        return True

    @api.multi
    def action_set_to_draft(self):
        """Kembalikan OK yang terlanjur di-Cancel ke Draft, supaya bisa
        diproses ulang. OK Line lama TIDAK dihapus (biar histori tetap
        ada) -- kalau routing_id masih ada dan mau digenerate ulang,
        cukup hapus manual OK Line yang lama dulu sebelum Confirm lagi."""
        self.with_context(ok_internal=True).write({'state': 'draft'})
        return True

    @api.multi
    def action_view_qc_checklists(self):
        self.ensure_one()
        action = self.env.ref('lpj_production.action_production_qc_checklist').read()[0]
        action['domain'] = [('ok_id', '=', self.id)]
        action['context'] = {'default_ok_id': self.id}
        return action

    # ==== Cetak Perintah Kerja (A4 landscape, lihat report/ok_report.xml) ====
    @api.model
    def _fmt_num(self, val, dec=0):
        """Angka format Indonesia: titik ribuan, koma desimal."""
        val = val or 0.0
        txt = ('{:,.%df}' % dec).format(val)
        return txt.replace(',', '#').replace('.', ',').replace('#', '.')

    @api.model
    def _fmt_trim(self, val):
        """Angka tanpa nol di belakang koma (40.0 -> 40, 2.5 -> 2,5)."""
        val = val or 0.0
        if abs(val - round(val)) < 0.00001:
            return self._fmt_num(val, 0)
        return self._fmt_num(val, 2).rstrip('0').rstrip(',')

    @api.model
    def _fmt_date(self, value, with_time=False):
        if not value:
            return ''
        if with_time:
            dt = fields.Datetime.context_timestamp(
                self, fields.Datetime.from_string(value))
            return dt.strftime('%d-%m-%Y %H:%M')
        return fields.Date.from_string(value).strftime('%d-%m-%Y')

    @api.multi
    def get_print_data(self):
        """Semua data lembar Perintah Kerja dalam satu dict supaya template
        QWeb tetap sederhana."""
        self.ensure_one()
        from datetime import datetime
        satuan = dict(self._fields['x_satuan']._description_selection(self.env)).get(self.x_satuan, '') \
            if self.x_satuan else ''
        order_type = dict(self._fields['order_type'].selection).get(self.order_type, '')
        features = u', '.join([f.display_name for f in self.x_feature_ids])
        layout = ''
        if self.x_layout_qty_pcs or self.x_layout_width or self.x_layout_length:
            layout = u'%s pcs/layout | Lebar %s mm | Panjang %s mm' % (
                self._fmt_trim(self.x_layout_qty_pcs),
                self._fmt_trim(self.x_layout_width),
                self._fmt_trim(self.x_layout_length))
        info = {
            'printed_at': fields.Datetime.context_timestamp(
                self, datetime.now()).strftime('%d-%m-%Y %H:%M'),
            'so': self.sale_order_id.name or (u'OK Manual' if self.is_manual else ''),
            'customer': self.partner_id.name or '',
            'source': self.source or '',
            'order_type': order_type,
            'plate_code': u', '.join(self.x_plate_ids.sorted(lambda p: (p.sequence, p.id)).mapped('code_id.name')),
            'reprint_reason': self.reprint_reason or self.manual_reason or '',
            'retur_ref': self.retur_ref or '',
            'plan_ok': self._fmt_date(self.plan_ok),
            'duedate': self._fmt_date(self.duedate_kirim, True),
            'duedate_renego': self._fmt_date(self.duedate_renego, True),
            'warna_cetak': u', '.join(self.x_warna_cetak_ids.mapped('name')),
            'responsible': self.responsible_id.name or '',
            'product': self.product_id.display_name or '',
            'qty_plan': ((self._fmt_trim(self.qty_plan_tol) + ' pcs' +
                          ((' (SO %s + %s%%)' % (self._fmt_trim(self.qty_plan),
                                                self._fmt_trim(self.tolerance_pct)))
                           if self.tolerance_pct else ''))
                         if self.qty_plan else ''),
            'm2_plan': (self._fmt_num(self.m2_plan, 2) + ' m2') if self.m2_plan else '',
            'length': self._fmt_trim(self.x_length) if self.x_length else '',
            'width': self._fmt_trim(self.x_width) if self.x_width else '',
            'material': self.x_material_id.display_name or '',
            'satuan': satuan,
            'type_roll': self.x_type_roll_id.display_name or '',
            'diecut': self.x_diecut_id.display_name or '',
            'bentuk': self.x_bentuk_id.display_name or '',
            'diecut_code': self.x_diecut_code or '',
            'hotprint_code': self.x_hotprint_code or '',
            'notes': self.notes or '',
            'features': features,
            'layout': layout,
            'folder': self._fmt_date(self.x_folder_cetak or self.product_id.product_tmpl_id.x_folder_cetak),
            'routing_rows': [],
            'qc_rows': [],
        }
        lines = self.ok_line_ids.sorted(key=lambda l: (l.sequence, l.id))
        seen_groups = set()
        if lines:
            for i, l in enumerate(lines, 1):
                group = l.workcenter_group_id
                meter_mode = (group.x_input_mode == 'meter_lari')
                info['routing_rows'].append({
                    'no': i, 'name': group.name or '',
                    'hint': u'Input: Meter Lari -> Pcs otomatis' if meter_mode else u'Input: Qty Pcs',
                    'machine': l.workcenter_id.name or '',
                    'operator': l.operator_id.name or '',
                    'plan_date': self._fmt_date(l.plan_date),
                    'meter_mode': meter_mode,
                    'cont': l.is_continuation,
                    'qc': bool(group.qc_item_template_ids),
                })
                if group.id not in seen_groups:
                    seen_groups.add(group.id)
                    for t in group.qc_item_template_ids.sorted(key=lambda t: (t.sequence, t.id)):
                        info['qc_rows'].append({'group': group.name or '', 'name': t.name})
        elif self.routing_id:
            # OK masih Draft: baris routing belum dibuat, pakai master routing
            for i, rl in enumerate(self.routing_id.line_ids.sorted(key=lambda l: (l.sequence, l.id)), 1):
                group = rl.workcenter_group_id
                meter_mode = (group.x_input_mode == 'meter_lari')
                info['routing_rows'].append({
                    'no': i, 'name': group.name or '',
                    'hint': u'Input: Meter Lari -> Pcs otomatis' if meter_mode else u'Input: Qty Pcs',
                    'machine': '', 'operator': '', 'plan_date': '',
                    'meter_mode': meter_mode, 'qc': bool(group.qc_item_template_ids),
                })
                if group.id not in seen_groups:
                    seen_groups.add(group.id)
                    for t in group.qc_item_template_ids.sorted(key=lambda t: (t.sequence, t.id)):
                        info['qc_rows'].append({'group': group.name or '', 'name': t.name})
        # Checklist QC dipadatkan: 3 kolom supaya muat 1 halaman
        qc = info['qc_rows']
        # urut ke bawah per kolom (proses yang sama berkelompok), bukan menyamping
        nrows = (len(qc) + 2) // 3
        info['qc_pairs'] = [tuple((qc[r + k * nrows] if r + k * nrows < len(qc) else None)
                                  for k in range(3))
                            for r in range(nrows)]
        return info

    @api.multi
    def action_print_perintah_kerja(self):
        """Cetak lembar Perintah Kerja (A4 landscape, 1 halaman per OK)."""
        return self.env['report'].get_action(
            self, 'lpj_production.report_perintah_kerja')

    @api.multi
    def action_view_followup_ok(self):
        self.ensure_one()
        action = self.env.ref('lpj_production.action_production_ok').read()[0]
        action['domain'] = [('parent_ok_id', '=', self.id)]
        action['context'] = {'default_parent_ok_id': self.id}
        return action


class ProductionOkLine(models.Model):
    """Baris tahap (Routing) pada satu OK -- persis tabel 'Routing' di
    mockup: Operation, Machine, Operator, Plan Date, Start/End, Meter Lari,
    Qty Pcs, Notes, dan tombol QC di ujung kanan.

    Satu baris = satu instance tahap yang dikerjakan mesin tertentu untuk OK
    tertentu -- ini snapshot, tidak terikat ke master routing setelah dibuat.
    """
    _name = 'lpj.production.ok.line'
    _description = 'OK Line (Routing per OK)'
    _order = 'ok_id, sequence, id'

    ok_id = fields.Many2one(
        'lpj.production.ok', string='Order Kerja', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(string='Urutan', default=10)
    split_root_id = fields.Many2one(
        'lpj.production.ok.line', string='Pecahan dari', ondelete='set null', index=True,
        help="Diisi otomatis oleh tombol Pecah Proses: baris ini adalah pecahan "
             "paralel (mesin lain) dari baris tahap tersebut. Pecahan satu tahap "
             "tidak saling menunggu, berapa pun nomor Urutan-nya.")

    input_mode = fields.Selection(
        related='workcenter_group_id.x_input_mode', string='Mode Input', readonly=True)
    can_start = fields.Boolean(
        string='Boleh Dimulai', compute='_compute_can_start',
        help="True kalau semua baris Routing SEBELUM baris ini (urutan "
             "sequence) sudah Done -- tahapan harus berurutan sesuai Master "
             "Routing, tidak boleh lompat.")

    workcenter_group_id = fields.Many2one(
        'lpj.workcenter.group', string='Operation', required=True,
        help="Tahapan yang dikerjakan pada baris ini, mis. Cetak, Plong, Packing.")
    workcenter_id = fields.Many2one(
        'mrp.workcenter', string='Machine',
        domain="[('x_workcenter_group_ids', 'in', [workcenter_group_id])]")
    operator_id = fields.Many2one(
        'res.users', string='Operator',
        domain="[('lpj_is_operator', '=', True)]",
        help="Hanya user yang didaftarkan di Pengaturan > Pengguna & Perusahaan "
             "> Login Operator (PIN).")

    plan_date = fields.Date(string='Plan Date')
    date_start = fields.Datetime(string='Start (date & hours)')
    date_end = fields.Datetime(string='End (date & hours)')
    ok_partner_id = fields.Many2one(
        'res.partner', related='ok_id.partner_id', string='Customer', readonly=True)
    ok_product_id = fields.Many2one(
        'product.product', related='ok_id.product_id', string='Product', readonly=True)
    ok_qty_plan = fields.Float(related='ok_id.qty_plan', string='Qty Plan', readonly=True)
    ok_qty_plan_tol = fields.Float(
        related='ok_id.qty_plan_tol', string='Plan + Toleransi', readonly=True)
    ok_tolerance_pct = fields.Float(
        related='ok_id.tolerance_pct', string='Toleransi (%)', readonly=True)
    ok_meter_estimasi = fields.Float(
        related='ok_id.meter_lari_estimasi', string='Estimasi Meter Lari',
        digits=(16, 1), readonly=True)
    ok_duedate = fields.Datetime(related='ok_id.duedate_kirim', string='Duedate Kirim', readonly=True)
    ok_order_type = fields.Selection(related='ok_id.order_type', string='Order Type', readonly=True)
    ok_state = fields.Selection(related='ok_id.state', string='Status OK', readonly=True)
    x_can_edit_times = fields.Boolean(
        string='Boleh Edit Start/End', compute='_compute_can_edit_times')

    @api.model
    def read_group(self, domain, fields, groupby, offset=0, limit=None,
                   orderby=False, lazy=True):
        """Kolom Kanban Papan Operator berurutan Draft, In Progress, Done
        dan selalu tampil walau kosong."""
        res = super(ProductionOkLine, self).read_group(
            domain, fields, groupby, offset=offset, limit=limit,
            orderby=orderby, lazy=lazy)
        first = groupby[0] if isinstance(groupby, (list, tuple)) and groupby else groupby
        if first == 'state' and self.env.context.get('operator_board'):
            states = [k for k, _l in self._fields['state'].selection]
            present = set(g.get('state') for g in res)
            if lazy or len(groupby) == 1:
                for key in states:
                    if key not in present:
                        res.append({
                            'state': key,
                            'state_count': 0,
                            '__domain': [('state', '=', key)] + list(domain),
                            '__context': {'group_by': list(groupby[1:])},
                        })
            res = sorted(res, key=lambda g: states.index(g.get('state'))
                         if g.get('state') in states else len(states))
        elif first == 'workcenter_group_id' and self.env.context.get('machine_board'):
            # Papan 'Semua OK per Proses': satu kolom per kategori proses
            # (urut sesuai Urutan master), tampil walau kosong.
            Group = self.env['lpj.workcenter.group'].sudo()
            present = set()
            for g in res:
                wg = g.get('workcenter_group_id')
                present.add(wg[0] if wg else False)
            if lazy or len(groupby) == 1:
                for wg in Group.search([]):
                    if wg.id not in present:
                        res.append({
                            'workcenter_group_id': (wg.id, wg.display_name),
                            'workcenter_group_id_count': 0,
                            '__domain': [('workcenter_group_id', '=', wg.id)] + list(domain),
                            '__context': {'group_by': list(groupby[1:])},
                        })
            order = dict((wg.id, i) for i, wg in enumerate(Group.search([])))
            res = sorted(res, key=lambda g: order.get(
                (g.get('workcenter_group_id') or [False])[0], len(order)))
        return res

    @api.multi
    @api.depends('date_start', 'date_end')
    def _compute_shift_id(self):
        Shift = self.env['lpj.shift'].sudo()
        for rec in self:
            rec.shift_id = Shift.shift_for_datetime(rec.date_end or rec.date_start).id or False

    @api.multi
    def _compute_can_edit_times(self):
        ok = self._user_can_edit_times()
        for rec in self:
            rec.x_can_edit_times = ok

    @api.model
    def _user_can_edit_times(self):
        """Start/End manual hanya PPIC, Supervisor, Manager Produksi.
        Operator tetap bisa lewat tombol Mulai/Selesai (otomatis)."""
        u = self.env.user
        return bool(self.env.uid == 1 or
                    u.has_group('lpj_production.group_ppic') or
                    u.has_group('lpj_product.group_produksi_supervisor') or
                    u.has_group('lpj_product.group_produksi_manager'))

    prev_meter_lari = fields.Float(
        string='Meter Lari Tahap Sebelumnya', compute='_compute_prev_result')
    prev_qty_pcs = fields.Float(
        string='Qty Pcs Tahap Sebelumnya', compute='_compute_prev_result')
    prev_result_text = fields.Char(
        string='Hasil Tahap Sebelumnya', compute='_compute_prev_result')

    @api.multi
    @api.depends('ok_id.ok_line_ids.sequence', 'ok_id.ok_line_ids.workcenter_group_id',
                 'ok_id.ok_line_ids.meter_lari',
                 'ok_id.ok_line_ids.qty_pcs')
    def _compute_prev_result(self):
        def fmt(v):
            return ('%.2f' % v).rstrip('0').rstrip('.')
        for rec in self:
            stages = rec.ok_id._get_stages() if rec.ok_id else []
            prev_stages = []
            for stage in stages:
                if rec.id in stage.ids:
                    break
                prev_stages.append(stage)
            pm = pq = None
            for ls in reversed(prev_stages):
                name = u' + '.join(sorted(set(l.workcenter_group_id.name or '-' for l in ls)))
                if pm is None and sum(l.meter_lari for l in ls):
                    pm = (sum(l.meter_lari for l in ls), name)
                if pq is None and sum(l.qty_pcs for l in ls):
                    pq = (sum(l.qty_pcs for l in ls), name)
            sib = rec.env['lpj.production.ok.line']
            for stage in stages:
                if rec.id in stage.ids:
                    sib = stage - rec
                    break
            used_m = sum(sib.mapped('meter_lari'))
            used_q = sum(sib.mapped('qty_pcs'))
            rec.prev_meter_lari = pm[0] if pm else 0.0
            rec.prev_qty_pcs = pq[0] if pq else 0.0
            parts = []
            if pm:
                t = u"%s m lari (%s)" % (fmt(pm[0]), pm[1])
                if used_m:
                    t += u", sisa untuk baris ini %s (mesin lain %s)" % (
                        fmt(max(pm[0] - used_m, 0.0)), fmt(used_m))
                parts.append(t)
            if pq:
                t = u"%s pcs (%s)" % (fmt(pq[0]), pq[1])
                if used_q:
                    t += u", sisa untuk baris ini %s (mesin lain %s)" % (
                        fmt(max(pq[0] - used_q, 0.0)), fmt(used_q))
                parts.append(t)
            rec.prev_result_text = u" | ".join(parts)

    @api.constrains('meter_lari', 'qty_pcs', 'qty_target')
    def _check_not_exceed_previous(self):
        """Per TAHAP (sequence sama = pecahan paralel antar mesin): TOTAL hasil
        semua baris di tahap itu tidak boleh melebihi total tahap sebelumnya
        (meter lari dengan meter lari, pcs dengan pcs, terhadap tahap terdekat
        sebelumnya yang terisi). Total target qty pecahan juga tidak boleh
        melebihi batas pcs tahap sebelumnya (atau Qty Plan OK, sebelum toleransi)."""
        if self.env.context.get('lpj_import'):
            return
        eps = 0.000001
        for ok in self.mapped('ok_id'):
            last = {}
            for ls in ok._get_stages():
                name = u' + '.join(sorted(set(l.workcenter_group_id.name or '-' for l in ls)))
                prev_last = dict(last)
                for fname, label in (('meter_lari', u'Meter Lari'), ('qty_pcs', u'Qty Pcs')):
                    tot = sum(l[fname] for l in ls)
                    if not tot:
                        continue
                    if fname in last and tot > last[fname][0] + eps:
                        raise UserError(_(
                            u"Total %s tahap '%s' (%s) tidak boleh melebihi tahap "
                            u"sebelumnya '%s' (%s).") % (
                            label, name, tot, last[fname][1], last[fname][0]))
                    last[fname] = (tot, name)
                tgt = sum(l.qty_target for l in ls)
                if tgt:
                    limit = prev_last['qty_pcs'][0] if 'qty_pcs' in prev_last \
                        else (ok.qty_plan or 0.0)
                    if limit and tgt > limit + eps:
                        raise UserError(_(
                            u"Total target qty tahap '%s' (%s) melebihi batas %s pcs "
                            u"(hasil tahap sebelumnya / Qty Plan).") % (
                            name, tgt, limit))

    @api.constrains('date_start', 'date_end')
    def _check_end_after_start(self):
        for rec in self:
            if rec.date_start and rec.date_end and rec.date_end <= rec.date_start:
                raise UserError(_(
                    "Tahap '%s': End harus lebih besar dari Start. "
                    "Periksa kembali tanggal & jam yang diisi.")
                    % (rec.workcenter_group_id.name or '-'))

    qty_target = fields.Float(
        string='Target Qty (pcs)',
        help="Opsional -- target pcs untuk mesin ini kalau tahap dipecah ke "
             "beberapa mesin. Total target semua pecahan tidak boleh melebihi "
             "hasil tahap sebelumnya.")

    meter_target = fields.Float(
        string='Target Meter Lari',
        help="Sisa target (meter lari) untuk baris lanjutan.")
    is_continuation = fields.Boolean(
        string='Lanjutan', default=False, copy=False,
        help="Baris lanjutan dari tahap yang kurang hasilnya (dikerjakan orang / mesin lain).")
    continued_from_id = fields.Many2one(
        'lpj.production.ok.line', string='Lanjutan dari', ondelete='set null', copy=False)
    short_reason = fields.Selection(
        SHORT_REASONS, string='Alasan Tutup Kurang', copy=False)
    short_note = fields.Text(string='Catatan Tutup Kurang', copy=False)
    shift_id = fields.Many2one(
        'lpj.shift', string='Shift', compute='_compute_shift_id', store=True,
        help="Berdasarkan jam selesai (atau jam mulai kalau belum selesai) dan Master Shift.")
    meter_lari = fields.Float(
        string='Meter Lari',
        help="Diisi kalau tahap ini bermode input 'Meter Lari' (lihat Master "
             "Tahapan) -- Qty Pcs otomatis tersaran begitu Meter Lari diisi, "
             "masih bisa dikoreksi manual kalau perlu.")
    qty_pcs = fields.Float(
        string='Qty Pcs',
        help="Kalau tahap ini bermode 'Qty Pcs' (mis. Packing), isi manual. "
             "Kalau bermode 'Meter Lari' (mis. Cetak), otomatis tersaran dari "
             "Meter Lari x Layout produk -- tetap bisa dikoreksi manual.")
    notes = fields.Char(string='Notes')

    state = fields.Selection([
        ('draft', 'Draft'),
        ('in_progress', 'In Progress'),
        ('done', 'Done'),
    ], string='Status', default='draft')

    # ==== QC ====
    qc_checklist_ids = fields.One2many(
        'lpj.production.qc.checklist', 'ok_line_id', string='Checklist QC')
    qc_status = fields.Selection([
        ('none', 'Belum Diisi'),
        ('pending', 'Belum Lengkap'),
        ('ok', 'Sesuai'),
        ('not_ok', 'Ada Tidak Sesuai'),
    ], string='Status QC', compute='_compute_qc_status', store=True)
    qc_required = fields.Boolean(
        string='Tahap ini Butuh QC', compute='_compute_qc_required', store=True,
        help="True kalau kategori proses (workcenter_group_id) baris ini "
             "punya minimal 1 Aktivitas QC terdaftar di Master. Dipakai "
             "khusus untuk tombol di tree OK (Mulai/Isi Checklist/Selesai) "
             "supaya tombol 'Isi Checklist' hanya muncul kalau memang "
             "relevan -- beda dari qc_status yang baru berubah dari 'none' "
             "SETELAH checklist-nya dibuat (checklist dibuat lazily saat "
             "tombol diklik, jadi tidak bisa dipakai sendirian untuk "
             "menentukan apakah tombolnya perlu ditampilkan).")

    # ==== Field khusus laporan Produksi (tidak ditampilkan di form OK) ====
    date_done_day = fields.Date(
        string='Tanggal Selesai', compute='_compute_report_fields', store=True,
        help="Tanggal (zona waktu user) dari End. Untuk laporan output harian.")
    m2_bahan = fields.Float(
        string='M2 Bahan', compute='_compute_report_fields', store=True,
        help="Lebar Kertas layout x Meter Lari baris ini (pemakaian bahan riil).")
    m2_product = fields.Float(
        string='M2 Produk', compute='_compute_report_fields', store=True,
        help="Panjang x Lebar produk (OK) x Qty Pcs baris ini (luas produk jadi).")
    duration_hours = fields.Float(
        string='Durasi (Jam)', compute='_compute_report_fields', store=True)
    duration_hours_avg = fields.Float(
        string='Rata-rata Durasi (Jam)', compute='_compute_report_fields',
        store=True, group_operator='avg')
    wait_hours = fields.Float(
        string='Antrean Sebelum Mulai (Jam)', compute='_compute_report_fields',
        store=True, group_operator='avg',
        help="Jeda dari baris sebelumnya selesai sampai baris ini dimulai.")
    m2_per_hour = fields.Float(
        string='M2 Bahan per Jam', compute='_compute_report_fields',
        store=True, group_operator='avg')
    report_month = fields.Char(
        string='Bulan', compute='_compute_report_fields', store=True)

    @api.multi
    @api.depends('date_start', 'date_end', 'meter_lari', 'qty_pcs',
                 'ok_id.x_length', 'ok_id.x_width',
                 'ok_id.product_id.product_tmpl_id.x_layout_width',
                 'ok_id.ok_line_ids.date_end', 'ok_id.ok_line_ids.sequence')
    def _compute_report_fields(self):
        for rec in self:
            ok = rec.ok_id
            tmpl = ok.product_id.product_tmpl_id
            lebar_m = (tmpl.x_layout_width or 0.0) / 1000.0
            rec.m2_bahan = lebar_m * (rec.meter_lari or 0.0)
            rec.m2_product = ((ok.x_length or 0.0) / 1000.0) * \
                ((ok.x_width or 0.0) / 1000.0) * (rec.qty_pcs or 0.0)

            start = fields.Datetime.from_string(rec.date_start) if rec.date_start else False
            end = fields.Datetime.from_string(rec.date_end) if rec.date_end else False
            if end:
                rec.date_done_day = fields.Date.context_today(rec, end)
                rec.report_month = rec.date_done_day[:7]
            else:
                rec.date_done_day = False
                rec.report_month = False
            hours = 0.0
            if start and end and end > start:
                hours = (end - start).total_seconds() / 3600.0
            rec.duration_hours = hours
            rec.duration_hours_avg = hours
            rec.m2_per_hour = rec.m2_bahan / hours if hours else 0.0

            wait = 0.0
            if start:
                prev = rec._previous_stage_lines().filtered(
                    lambda l: l.date_end).sorted(
                        key=lambda l: (l.sequence, l.date_end))
                if prev:
                    prev_end = fields.Datetime.from_string(prev[-1].date_end)
                    if start > prev_end:
                        wait = (start - prev_end).total_seconds() / 3600.0
            rec.wait_hours = wait

    @api.onchange('meter_lari', 'workcenter_group_id')
    def _onchange_meter_lari_suggest_qty_pcs(self):
        """Dua kriteria tahapan (lihat Master Kategori Proses.x_input_mode):
        - 'meter_lari' (mis. Cetak): operator input Meter Lari, Qty Pcs
          disaranin otomatis = (Meter Lari / Panjang per Layout) x Qty per
          Layout. Masih bisa dikoreksi manual.
        - 'qty_pcs' (mis. Packing): operator input Qty Pcs langsung, Meter
          Lari tidak dipakai, dan TIDAK ADA hitung-hitungan sama sekali.
        Kalau data Layout produk belum lengkap, saran dilewati (tidak error)
        dan Qty Pcs diisi manual."""
        qty = self._calc_qty_pcs_from_meter()
        if qty:
            self.qty_pcs = qty

    @api.multi
    def _calc_qty_pcs_from_meter(self):
        """(Meter Lari / Panjang per Layout) x Qty per Layout, khusus tahap
        mode 'meter_lari'. Return 0.0 kalau bukan mode itu, Meter Lari
        kosong, atau data Layout produk belum lengkap. Dipakai oleh onchange
        DAN fallback di server (create/write/Done), karena onchange tidak
        selalu punya ok_id (mis. popup Input Hasil / baris tree baru) dan
        saat itu saran Qty Pcs tidak terisi."""
        self.ensure_one()
        group = self.workcenter_group_id
        if not group or group.x_input_mode != 'meter_lari' or not self.meter_lari:
            return 0.0
        tmpl = self.ok_id.product_id.product_tmpl_id if self.ok_id else False
        if not (tmpl and tmpl.x_layout_length and tmpl.x_layout_qty_pcs):
            return 0.0
        panjang_layout_m = tmpl.x_layout_length / 1000.0
        return (self.meter_lari / panjang_layout_m) * tmpl.x_layout_qty_pcs

    @api.multi
    def _check_result_filled(self):
        """Hasil output wajib terisi sesuai mode tahapan sebelum Done:
        mode 'meter_lari' -> Meter Lari dan Qty Pcs; mode 'qty_pcs' -> cukup
        Qty Pcs (Meter Lari tidak diminta)."""
        for rec in self:
            mode = rec.workcenter_group_id.x_input_mode
            name = rec.workcenter_group_id.name or '-'
            if mode == 'meter_lari' and rec.meter_lari and not rec.qty_pcs:
                rec.with_context(line_internal=True).write(
                    {'qty_pcs': rec._calc_qty_pcs_from_meter()})
            if mode == 'meter_lari' and not rec.meter_lari:
                raise UserError(_(
                    "Tahap '%s' belum bisa diselesaikan: isi Meter Lari dulu "
                    "(Qty Pcs akan terhitung otomatis dari Layout).") % name)
            if not rec.qty_pcs:
                raise UserError(_(
                    "Tahap '%s' belum bisa diselesaikan: Qty Pcs hasil tahap "
                    "ini belum diisi.") % name)

    @api.multi
    @api.depends('workcenter_group_id', 'workcenter_group_id.qc_item_template_ids')
    def _compute_qc_required(self):
        for rec in self:
            rec.qc_required = bool(
                rec.workcenter_group_id and rec.workcenter_group_id.qc_item_template_ids)

    @api.multi
    @api.depends('qc_checklist_ids', 'qc_checklist_ids.result_summary', 'qc_checklist_ids.state')
    def _compute_qc_status(self):
        for rec in self:
            checklist = rec.qc_checklist_ids[:1]
            if not checklist:
                rec.qc_status = 'none'
            elif checklist.state != 'done':
                rec.qc_status = 'pending'
            else:
                rec.qc_status = checklist.result_summary or 'pending'

    @api.multi
    def _qc_required_and_cleared(self):
        """True kalau baris ini boleh ditandai Done ditinjau dari sisi QC:
        - Kalau kategori prosesnya tidak punya aktivitas QC terdaftar sama sekali -> True (tidak berlaku).
        - Kalau punya -> True hanya kalau ada checklist yang sudah dikonfirmasi (state='done')."""
        self.ensure_one()
        if not self.workcenter_group_id or not self.workcenter_group_id.qc_item_template_ids:
            return True
        return bool(self.qc_checklist_ids.filtered(lambda c: c.state == 'done'))

    is_active_task = fields.Boolean(
        string='Berjalan / Siap Mulai', compute='_compute_is_active_task',
        search='_search_is_active_task',
        help="Tahap yang sedang berjalan, atau belum dimulai tapi tahap "
             "sebelumnya sudah selesai. Tahap yang masih menunggu proses "
             "sebelumnya tidak termasuk.")

    @api.multi
    def _compute_is_active_task(self):
        for rec in self:
            rec.is_active_task = rec.state == 'in_progress' or (
                rec.state == 'draft' and rec.can_start)

    @api.model
    def _search_is_active_task(self, operator, value):
        want = bool(value) if operator in ('=', '==') else not bool(value)
        cand = self.search([('state', 'in', ['draft', 'in_progress']),
                            ('ok_id.state', 'in', ['confirmed', 'in_progress'])])
        ids = [l.id for l in cand if l.state == 'in_progress' or l.can_start]
        return [('id', 'in' if want else 'not in', ids)]

    @api.multi
    @api.depends('state', 'sequence', 'workcenter_group_id', 'ok_id.ok_line_ids.state',
                 'ok_id.ok_line_ids.sequence', 'ok_id.ok_line_ids.workcenter_group_id')
    def _compute_can_start(self):
        for rec in self:
            # Tahap = urutan (sequence). Baris dengan sequence SAMA adalah
            # pecahan paralel (mesin lain di tahap yang sama), tidak saling menunggu.
            prev = rec._previous_stage_lines()
            rec.can_start = all(l.state == 'done' for l in prev)

    @api.multi
    def _previous_stage_lines(self):
        """Semua baris pada tahap-tahap SEBELUM tahap baris ini (pecahan
        paralel di tahap yang sama tidak dihitung)."""
        self.ensure_one()
        prev = self.env['lpj.production.ok.line']
        if not self.ok_id:
            return prev
        for stage in self.ok_id._get_stages():
            if self.id in stage.ids:
                break
            prev |= stage
        return prev

    @api.multi
    def _check_ready_to_start(self, vals=None):
        """Sebelum tahap di-Start, Machine, Operator, dan Plan Date WAJIB
        sudah diisi -- supaya data siapa/di mana/kapan tidak kosong di OK.
        vals (opsional) = nilai yang sedang ditulis bersamaan dengan
        perubahan state, dipakai kalau field itu diisi di write yang sama."""
        vals = vals or {}
        labels = (
            ('workcenter_id', _('Machine')),
            ('operator_id', _('Operator')),
            ('plan_date', _('Plan Date')),
        )
        for rec in self:
            missing = [label for fname, label in labels
                       if not (vals[fname] if fname in vals else rec[fname])]
            if missing:
                raise UserError(_(
                    "Tahap '%s' belum bisa dimulai. Field berikut wajib "
                    "diisi dulu: %s."
                ) % (rec.workcenter_group_id.name or '-', ', '.join(missing)))
        return True

    @api.multi
    def _takeover_prompt(self, action_name):
        """Di papan operator, tampilkan popup konfirmasi (wizard
        lpj.production.ok.line.takeover) bila perlu:
        - 'start': Operator kosong / orang lain, atau Mesin kosong.
        - 'result' / 'done': tahap milik operator lain.
        - 'machine': selalu (tombol Ganti Mesin).
        Mengembalikan False kalau tidak perlu konfirmasi."""
        ctx = self.env.context
        if len(self) != 1 or not ctx.get('operator_board') or ctx.get('takeover_done'):
            return False
        rec = self
        other = bool(rec.operator_id and rec.operator_id.id != self.env.uid)
        if action_name == 'start':
            need = (not rec.operator_id) or other or not rec.workcenter_id
        elif action_name == 'machine':
            need = True
        else:
            need = other
        if not need:
            return False
        view = self.env.ref('lpj_production.view_ok_line_takeover_form')
        new_ctx = dict((k, v) for k, v in ctx.items() if not k.startswith('default_'))
        new_ctx.update({'default_line_id': rec.id, 'default_action': action_name,
                        'default_workcenter_id': rec.workcenter_id.id})
        return {
            'type': 'ir.actions.act_window',
            'name': _('Konfirmasi Operator & Mesin') if action_name in ('start', 'machine')
            else _('Ambil Alih Tugas?'),
            'res_model': 'lpj.production.ok.line.takeover',
            'view_type': 'form',
            'view_mode': 'form',
            'views': [(view.id, 'form')],
            'target': 'new',
            'context': new_ctx,
        }

    @api.multi
    def action_change_machine(self):
        """Tombol 'Ganti Mesin' di kartu In Progress."""
        self.ensure_one()
        if self.state != 'in_progress':
            raise UserError(_("Ganti Mesin hanya untuk tahap yang sedang In Progress."))
        return self.with_context(operator_board=True)._takeover_prompt('machine')

    @api.multi
    def action_start_line(self):
        """Operator mulai kerjakan tahap ini. Baris pertama yang dimulai
        otomatis memindahkan OK header dari Confirmed ke In Progress.
        Di papan operator: kalau tahap milik operator lain, tanya ambil
        alih dulu; kalau Operator masih kosong, otomatis diisi akun yang
        menekan Mulai."""
        for rec in self:
            if rec.state == 'draft' and not rec.can_start:
                raise UserError(_(
                    "Tahap '%s' belum bisa dimulai -- selesaikan dulu tahap "
                    "sebelumnya sesuai urutan Routing.") % (rec.workcenter_group_id.name or '-'))
        if self.filtered(lambda r: r.state == 'draft'):
            prompt = self._takeover_prompt('start')
            if prompt:
                return prompt
        for rec in self:
            if rec.state == 'draft' and not rec.operator_id \
                    and self.env.context.get('operator_board'):
                rec.write({'operator_id': self.env.uid})
            if rec.state == 'draft':
                rec._check_ready_to_start()
                rec.with_context(line_internal=True).write({'state': 'in_progress'})
                if not rec.date_start:
                    rec.with_context(line_times_internal=True).write(
                        {'date_start': fields.Datetime.now()})
            if rec.ok_id.state == 'confirmed':
                rec.ok_id.action_start()
        return True

    @api.multi
    def action_open_result_form(self):
        """Popup kecil untuk mengisi hasil output tahap ini (Meter Lari /
        Qty Pcs) dari tampilan kartu mobile, karena field di kartu Kanban
        tidak bisa diedit langsung."""
        self.ensure_one()
        if self.state == 'in_progress':
            prompt = self._takeover_prompt('result')
            if prompt:
                return prompt
        view = self.env.ref('lpj_production.view_production_ok_line_result_form')
        return {
            'type': 'ir.actions.act_window',
            'name': _('Input Hasil Tahap'),
            'res_model': 'lpj.production.ok.line',
            'view_type': 'form',
            'view_mode': 'form',
            'views': [(view.id, 'form')],
            'res_id': self.id,
            'target': 'new',
            'context': dict(self.env.context),
        }

    @api.multi
    def action_view_ok_popup(self):
        """Operator lihat seluruh OK (view only) dalam popup."""
        self.ensure_one()
        view = self.env.ref('lpj_production.view_production_ok_form_viewonly')
        return {
            'type': 'ir.actions.act_window',
            'name': _('Order Kerja'),
            'res_model': 'lpj.production.ok',
            'view_type': 'form',
            'view_mode': 'form',
            'views': [(view.id, 'form')],
            'res_id': self.ok_id.id,
            'target': 'new',
            'flags': {'form': {'action_buttons': False}},
        }

    @api.multi
    def action_save_and_done(self):
        """Tombol 'Simpan & Selesai' di popup Input Hasil -- operator cukup
        satu ketukan. Validasi hasil/QC tetap dijalankan oleh action_done_line."""
        self.ensure_one()
        return self.action_done_line()

    @api.multi
    def action_save_result(self):
        """Tombol Simpan di popup Input Hasil. Odoo 10 tidak mengenal
        special="save" (tombol tanpa type dianggap workflow, jadi error
        exec_workflow), jadi pakai tombol object biasa: record sudah
        otomatis tersimpan sebelum method ini dipanggil, tinggal tutup popup."""
        return {'type': 'ir.actions.act_window_close'}

    @api.multi
    def _new_split_line(self, extra=None):
        """Buat baris pecahan (tahap yang sama) tepat di bawah tahap induknya,
        lalu rapikan nomor Urutan semua baris (10, 20, ...)."""
        self.ensure_one()
        root = self.split_root_id or self
        vals = {
            'ok_id': self.ok_id.id, 'sequence': self.sequence,
            'workcenter_group_id': self.workcenter_group_id.id,
            'plan_date': self.plan_date or False,
            'split_root_id': root.id,
        }
        vals.update(extra or {})
        new = self.with_context(line_internal=True).create(vals)
        ordered = []
        lines = self.ok_id.ok_line_ids - new
        for l in lines.sorted(key=lambda x: (x.sequence, x.id)):
            ordered.append(l)
        last_idx = max(i for i, l in enumerate(ordered)
                       if l == root or l.split_root_id == root)
        ordered.insert(last_idx + 1, new)
        for i, l in enumerate(ordered):
            if l.sequence != 10 * (i + 1):
                l.with_context(line_internal=True, skip_change_log=True).write(
                    {'sequence': 10 * (i + 1)})
        return new

    @api.multi
    def action_split(self):
        """Pecah Proses: tambah satu baris di tahap (sequence) yang sama untuk
        mesin lain, yang dikerjakan paralel. Boleh saat OK Confirmed / In
        Progress, selama baris ini belum Done. Hanya PPIC / Supervisor / Manager."""
        self.ensure_one()
        if not self.ok_id._user_can_edit_duedate():
            raise UserError(_("Pecah Proses hanya boleh oleh PPIC, Supervisor atau Manager."))
        if self.ok_id.state not in ('confirmed', 'in_progress'):
            raise UserError(_("Pecah Proses hanya untuk OK berstatus Confirmed atau In Progress."))
        if self.state == 'done':
            raise UserError(_("Tahap '%s' sudah Done, tidak bisa dipecah.") %
                            (self.workcenter_group_id.name or '-'))
        self._new_split_line()
        try:
            with self.env.cr.savepoint():
                self.ok_id.sudo().message_post(
                    author_id=self.env.user.partner_id.id,
                    body=u"Tahap '%s' dipecah: ditambah baris untuk mesin lain." %
                         (self.workcenter_group_id.name or '-'),
                    subtype='mail.mt_note')
        except Exception:
            pass
        return {
            'type': 'ir.actions.act_window', 'res_model': 'lpj.production.ok',
            'view_type': 'form', 'view_mode': 'form',
            'res_id': self.ok_id.id, 'target': 'current',
        }

    @api.multi
    def _stage_shortfall(self):
        """Kalau baris ini adalah baris TERAKHIR yang belum Done di tahapnya dan
        TOTAL hasil tahap (semua mesin / operator / pecahan) kurang dari target
        melebihi selisih wajar, kembalikan dict info; kalau tidak, False.
        Target: tahap pertama = Qty Plan OK (pcs); tahap berikutnya = total
        hasil tahap sebelumnya (meter lari untuk tahap bermode meter, kalau ada;
        selain itu pcs)."""
        self.ensure_one()
        ok = self.ok_id
        stages = ok._get_stages()
        stage = None
        idx = 0
        for i, st in enumerate(stages):
            if self.id in st.ids:
                stage, idx = st, i
                break
        if not stage:
            return False
        if any(l.state != 'done' for l in stage if l.id != self.id):
            return False
        pct = ok.env.user.company_id.x_ok_shortfall_pct
        pct = 2.0 if pct is False or pct is None else pct
        metric = target = None
        if idx == 0:
            if ok.qty_plan:
                metric, target = 'pcs', ok.qty_plan
        else:
            if self.input_mode == 'meter_lari' and self.prev_meter_lari:
                metric, target = 'meter', self.prev_meter_lari
            elif self.prev_qty_pcs:
                metric, target = 'pcs', self.prev_qty_pcs
        if not metric or not target:
            return False
        total = sum(stage.mapped('meter_lari' if metric == 'meter' else 'qty_pcs'))
        if total >= target * (1.0 - pct / 100.0) - 0.000001:
            return False
        return {
            'metric': metric, 'total': total, 'target': target,
            'shortfall': target - total,
            'stage_name': u' + '.join(sorted(set(stage.mapped('workcenter_group_id.name')))),
        }

    @api.multi
    def _shortfall_prompt(self, info):
        view = self.env.ref('lpj_production.view_ok_line_shortfall_form')
        ctx = dict((k, v) for k, v in self.env.context.items() if not k.startswith('default_'))
        ctx.update({
            'default_line_id': self.id, 'default_metric': info['metric'],
            'default_total': info['total'], 'default_target': info['target'],
            'default_shortfall': info['shortfall'], 'default_stage_name': info['stage_name'],
        })
        return {
            'type': 'ir.actions.act_window',
            'name': _('Hasil Tahap Kurang dari Target'),
            'res_model': 'lpj.production.ok.line.shortfall',
            'view_type': 'form', 'view_mode': 'form',
            'views': [(view.id, 'form')], 'target': 'new', 'context': ctx,
        }

    @api.multi
    def action_done_line(self):
        """Operator tandai tahap ini selesai -- lewat write() supaya gating
        QC (lihat write() override di bawah) dan permintaan validasi SPV
        (kalau ini baris terakhir yang belum Done) sama-sama berjalan."""
        if self.filtered(lambda r: r.state == 'in_progress'):
            prompt = self._takeover_prompt('done')
            if prompt:
                return prompt
        if len(self) == 1 and self.state == 'in_progress' and \
                not self.env.context.get('skip_shortfall_check'):
            info = self._stage_shortfall()
            if info:
                return self._shortfall_prompt(info)
        for rec in self:
            rec.with_context(line_internal=True).write({'state': 'done'})
            if not rec.date_end:
                rec.with_context(line_times_internal=True).write(
                    {'date_end': fields.Datetime.now()})
        # Tahap terakhir (mis. Packing) selesai -> semua routing Done -> OK
        # otomatis berstatus 'Menunggu Validasi SPV' (tanpa klik Ajukan
        # Validasi lagi). Validasi akhir tetap oleh SPV/Manager.
        for ok in self.mapped('ok_id'):
            if ok.state == 'in_progress' and ok.all_lines_done:
                ok.action_request_validation()
        # Begitu satu tahap Done, tombol Mulai di tahap berikutnya (can_start)
        # dan tombol Ajukan Validasi di header OK perlu ikut berubah. Klien
        # Odoo 10 cuma me-refresh baris yang diklik, bukan baris lain / header,
        # jadi form OK dibuka ulang supaya langsung ter-update tanpa F5.
        if self.env.context.get('operator_board'):
            return {'type': 'ir.actions.client', 'tag': 'reload'}
        if len(self.mapped('ok_id')) == 1:
            return {
                'type': 'ir.actions.act_window',
                'res_model': 'lpj.production.ok',
                'view_type': 'form',
                'view_mode': 'form',
                'res_id': self.mapped('ok_id').id,
                'target': 'current',
            }
        return True

    @api.multi
    def _log_line_changes(self, names, old):
        """Catat perubahan tahap (operator, mesin, waktu, hasil, status) ke
        histori OK-nya."""
        for rec in self:
            body = _changes_html(rec, names, old)
            if not body:
                continue
            tahap = cgi.escape(u'%s' % (rec.workcenter_group_id.name or u'-'), True)
            try:
                with self.env.cr.savepoint():
                    rec.ok_id.sudo().message_post(
                        body=u'<b>Tahap %s</b>%s' % (tahap, body),
                        subtype='mail.mt_note',
                        author_id=self.env.user.partner_id.id)
            except Exception:
                _logger.exception("Gagal mencatat histori tahap %s", rec.id)

    @api.multi
    def write(self, vals):
        if 'state' in vals and not self.env.context.get('line_internal'):
            raise UserError(_(
                "Status tahap tidak bisa diubah dengan digeser. Gunakan "
                "tombol Mulai / Selesai."))
        if set(vals) <= set(['workcenter_id', 'workcenter_group_id']) and vals and \
                self.env.context.get('operator_board') and \
                not self.env.context.get('line_internal'):
            raise UserError(_(
                "Mesin / Proses tidak bisa diubah dengan menggeser kartu. "
                "Perubahan dilakukan PPIC di form OK."))
        if not self.env.context.get('line_internal'):
            if 'qty_pcs' in vals:
                meter = self.filtered(
                    lambda r: r.workcenter_group_id.x_input_mode == 'meter_lari')
                if meter:
                    if len(meter) != len(self):
                        raise UserError(_(
                            "Tahap bermode Meter Lari dan Qty Pcs tidak boleh "
                            "diubah bersamaan."))
                    # Qty Pcs dihitung otomatis dari Meter Lari x Layout
                    vals = dict(vals)
                    vals.pop('qty_pcs')
            if vals.get('meter_lari') and any(
                    r.workcenter_group_id.x_input_mode == 'qty_pcs' for r in self):
                raise UserError(_(
                    "Tahap ini bermode Qty Pcs -- Meter Lari tidak diisi."))
        if (vals.get('state') in ('in_progress', 'done') or any(
                f in vals for f in ('meter_lari', 'qty_pcs'))) and \
                any(r.ok_id.state == 'pending' for r in self):
            raise UserError(_(
                "OK ini sedang PENDING -- tahap tidak bisa dimulai / diisi / diselesaikan. "
                "Minta Supervisor melanjutkan OK dulu."))
        if vals.get('state') not in ('in_progress', 'done') and any(
                f in vals for f in ('date_start', 'date_end', 'meter_lari', 'qty_pcs')):
            for rec in self:
                if rec.state == 'draft':
                    raise UserError(_(
                        "Tahap '%s' belum dimulai -- Start, End, Meter Lari dan "
                        "Qty Pcs baru bisa diisi setelah tombol Mulai diklik.")
                        % (rec.workcenter_group_id.name or '-'))
        if ('date_start' in vals or 'date_end' in vals) and \
                not self.env.context.get('line_times_internal') and \
                not self._user_can_edit_times():
            raise UserError(_(
                "Start / End hanya boleh diubah manual oleh PPIC, "
                "Supervisor atau Manager Produksi."))
        if vals.get('state') == 'in_progress':
            self.filtered(lambda r: r.state != 'in_progress')._check_ready_to_start(vals)
        if vals.get('state') == 'done':
            self._check_result_filled()
            for rec in self:
                if not rec._qc_required_and_cleared():
                    raise UserError(_(
                        "Tidak bisa menandai tahap '%s' selesai -- checklist QC "
                        "untuk kategori proses ini masih ada aktivitas yang "
                        "belum dikonfirmasi. Isi & konfirmasi checklist-nya dulu."
                    ) % (rec.workcenter_group_id.name or '-'))
        log_names = [] if self.env.context.get('skip_change_log') else \
            [n for n in LINE_LOG_FIELDS if n in vals]
        old_log = _snapshot(self, log_names) if log_names else {}
        res = super(ProductionOkLine, self).write(vals)
        if log_names:
            self._log_line_changes(log_names, old_log)
        if 'meter_lari' in vals:
            for rec in self:
                qty = rec._calc_qty_pcs_from_meter()
                if qty:
                    rec.with_context(line_internal=True).write({'qty_pcs': qty})
        # PENTING -- SENGAJA TIDAK auto-pindah ke "Menunggu Validasi SPV" di
        # sini lagi begitu baris terakhir Done. OK header tetap di
        # 'in_progress'; tombol 'Ajukan Validasi' di header (lihat
        # all_lines_done & action_request_validation) yang baru MUNCUL
        # setelah semua baris Done, dan PIC/SPV yang klik tombol itu secara
        # sadar -- bukan auto-skip tanpa ada yang lihat/konfirmasi dulu.
        return res

    @api.multi
    def action_open_qc_checklist(self):
        """Tombol 'Isi Checklist' -- kalau sudah ada checklist yang selesai
        (done), buka checklist ITU (mode lihat), JANGAN buat baru. Kalau
        ada draft yang belum selesai, lanjutkan draft itu. Cuma kalau
        benar-benar belum pernah ada checklist sama sekali, baru dibuatkan
        baru (auto-populate aktivitas dari master lpj.qc.item.template
        sesuai KATEGORI proses baris ini). Tidak perlu menunggu mesin
        dipilih dulu -- aktivitas QC bersumber dari kategori
        (workcenter_group_id), yang sudah pasti terisi sejak baris ini
        dibuat dari Master Routing."""
        self.ensure_one()
        checklist = self.qc_checklist_ids.filtered(lambda c: c.state == 'done')[:1]
        if not checklist:
            checklist = self.qc_checklist_ids.filtered(lambda c: c.state != 'done')[:1]
        draft = checklist.filtered(lambda c: c.state != 'done')
        if draft and not any(draft.item_ids.mapped('result')):
            # Belum ada hasil terisi: QC Inspector default = user yang membuka
            # sekarang (masih bisa diubah manual di form).
            draft.write({'qc_inspector_id': self.env.uid,
                         'date_check': fields.Datetime.now()})
        if not checklist:
            templates = self.env['lpj.qc.item.template'].search(
                [('workcenter_group_id', '=', self.workcenter_group_id.id)])
            checklist = self.env['lpj.production.qc.checklist'].with_context(
                qc_items_internal=True).create({
                'ok_line_id': self.id,
                'item_ids': [(0, 0, {
                    'item_template_id': t.id,
                    'name': t.name,
                    'sequence': t.sequence,
                }) for t in templates],
            })
        return {
            'type': 'ir.actions.act_window',
            'name': _('Checklist QC'),
            'res_model': 'lpj.production.qc.checklist',
            'view_type': 'form',
            'view_mode': 'form',
            'res_id': checklist.id,
            'target': 'new',
        }


class ProductionOkHotprint(models.Model):
    """Hotprint Code milik satu OK (salinan dari Master Product saat OK dibuat)."""
    _name = 'lpj.production.ok.hotprint'
    _description = 'Hotprint Code OK'
    _order = 'sequence, id'

    ok_id = fields.Many2one(
        'lpj.production.ok', string='Order Kerja', required=True,
        ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    code_id = fields.Many2one(
        'lpj.hotprint.code', string='Hotprint Code',
        help="Pilih dari Master Hotprint Code.")
    name = fields.Char(string='Hotprint Code (teks)', readonly=True)

    @api.model
    def create(self, vals):
        return super(ProductionOkHotprint, self).create(sync_hotprint_vals(self.env, vals))

    @api.multi
    def write(self, vals):
        if 'code_id' in vals or 'name' in vals:
            vals = sync_hotprint_vals(self.env, vals)
        return super(ProductionOkHotprint, self).write(vals)


class ProductionOkPlate(models.Model):
    """Hot Print Plate Code milik satu OK (salinan dari Master Product saat OK dibuat)."""
    _name = 'lpj.production.ok.plate'
    _description = 'Hot Print Plate Code OK'
    _order = 'sequence, id'

    ok_id = fields.Many2one(
        'lpj.production.ok', string='Order Kerja', required=True,
        ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    code_id = fields.Many2one(
        'lpj.hotprint.plate.code', string='Hot Print Plate Code', required=True)
    name = fields.Char(related='code_id.name', string='Kode', store=True, readonly=True)
