# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import UserError


class ProductionQcChecklist(models.Model):
    """Checklist QC terpisah per tahap (per OK Line), bukan tab statis di
    form OK -- lihat diskusi desain: aktivitas QC beda-beda tiap mesin,
    dan satu tahap bisa diulang (reject -> reproses) sehingga butuh record
    tersendiri, bukan field yang menempel langsung ke OK.

    Diakses dari dua arah:
    - Kontekstual: tombol "Isi Checklist" per baris di tab Routing pada OK
      (muncul sebagai popup, lihat production_ok.py: action_open_qc_checklist).
    - Overview: smart button "Checklist QC" di header OK (lihat production_ok.py).
    """
    _name = 'lpj.production.qc.checklist'
    _description = 'Checklist Kualitas (QC) per Tahap'
    _order = 'id desc'
    _rec_name = 'display_name'

    ok_line_id = fields.Many2one(
        'lpj.production.ok.line', string='OK Line', required=True,
        ondelete='cascade', index=True)
    ok_id = fields.Many2one(
        'lpj.production.ok', string='Order Kerja',
        related='ok_line_id.ok_id', store=True, readonly=True)
    workcenter_group_id = fields.Many2one(
        'lpj.workcenter.group', string='Kategori Proses',
        related='ok_line_id.workcenter_group_id', store=True, readonly=True)
    workcenter_id = fields.Many2one(
        'mrp.workcenter', string='Mesin',
        related='ok_line_id.workcenter_id', store=True, readonly=True,
        help="Mesin fisik yang mengerjakan tahap ini (informasi saja, bukan "
             "sumber aktivitas QC -- aktivitas QC berasal dari kategori "
             "tahapan/workcenter_group_id, dipakai bersama semua mesin "
             "sejenis).")
    display_name = fields.Char(compute='_compute_display_name', store=False)

    qc_inspector_id = fields.Many2one(
        'res.users', string='QC Inspector', default=lambda self: self.env.user,
        help="Orang yang melakukan pengecekan QC -- BUKAN operator mesin "
             "(lihat lpj.production.ok.line.operator_id yang terpisah). "
             "Hanya user di grup QC Inspector/Supervisor/Manager yang bisa "
             "mengisi & mengonfirmasi checklist ini (lihat security.xml).")
    date_check = fields.Datetime(string='Tanggal Pengecekan', default=fields.Datetime.now)
    confirm_uid = fields.Many2one(
        'res.users', string='Dikonfirmasi oleh', readonly=True, copy=False,
        help="User yang menekan tombol Konfirmasi Checklist.")
    confirm_date = fields.Datetime(
        string='Waktu Konfirmasi', readonly=True, copy=False)

    state = fields.Selection([
        ('draft', 'Draft'),
        ('done', 'Selesai'),
    ], string='Status', default='draft', readonly=True, copy=False)

    item_ids = fields.One2many(
        'lpj.production.qc.checklist.item', 'checklist_id', string='Aktivitas QC')

    result_summary = fields.Selection([
        ('pending', 'Belum Lengkap'),
        ('ok', 'Sesuai (atau Tidak Berlaku)'),
        ('not_ok', 'Ada yang Tidak Sesuai'),
    ], string='Ringkasan Hasil', compute='_compute_result_summary', store=True)

    notes = fields.Text(string='Catatan')

    @api.multi
    @api.depends('ok_line_id', 'ok_line_id.workcenter_id')
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = u"%s - %s" % (
                rec.ok_line_id.ok_id.name or '',
                rec.workcenter_id.name or rec.workcenter_group_id.name or '')

    @api.multi
    @api.depends('item_ids.result')
    def _compute_result_summary(self):
        """'none' (tidak berlaku untuk job ini) dihitung sebagai 'sudah
        diisi' dan tidak mempengaruhi hasil akhir -- cuma 'not_ok' yang
        bikin ringkasan jadi gagal. Yang masih kosong (belum dipilih sama
        sekali) baru dianggap 'pending'."""
        for rec in self:
            results = rec.item_ids.mapped('result')
            if not results or any(r == False for r in results):
                rec.result_summary = 'pending'
            elif any(r == 'not_ok' for r in results):
                rec.result_summary = 'not_ok'
            else:
                rec.result_summary = 'ok'

    @api.multi
    def _reopen_action(self):
        """Buka lagi form checklist ini (popup) -- dipakai setelah aksi yang
        mengganti/menutup popup, supaya QC tetap di daftar aktivitas."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Checklist QC'),
            'res_model': 'lpj.production.qc.checklist',
            'view_type': 'form',
            'view_mode': 'form',
            'res_id': self.id,
            'target': 'new',
        }

    @api.multi
    def action_set_all_ok(self):
        """Tombol 'OK Semua': hanya mengisi aktivitas yang MASIH KOSONG
        dengan OK. Yang sudah diisi (OK / Not OK / None) tidak diubah."""
        if not (self.env.uid == 1 or self.env.user.has_group('base.group_system')):
            raise UserError(_("Tombol OK Semua hanya untuk Administrator."))
        for rec in self:
            if rec.state == 'done':
                raise UserError(_("Checklist ini sudah dikonfirmasi (Done)."))
            rec.item_ids.filtered(lambda i: not i.result).write({'result': 'ok'})
        if len(self) == 1:
            return self._reopen_action()
        return True

    @api.multi
    def action_confirm_checklist(self):
        """Operator konfirmasi checklist selesai diisi -- ini yang berfungsi
        sebagai pengganti tanda tangan kertas (Bagian 3.4 PRD). Semua
        aktivitas wajib dipilih statusnya dulu -- termasuk yang 'None' kalau
        memang tidak berlaku, tidak boleh dibiarkan kosong."""
        for rec in self:
            if any(not item.result for item in rec.item_ids):
                raise UserError(_(
                    "Masih ada aktivitas QC yang belum diisi hasilnya "
                    "(pilih OK, Not OK, atau None kalau tidak berlaku)."))
            if any(i.result == 'not_ok' and not (i.note or '').strip()
                   for i in rec.item_ids):
                raise UserError(_(
                    "Aktivitas yang Not OK wajib punya catatan. Tekan tombol "
                    "Not OK pada aktivitas tersebut untuk mengisi catatannya."))
            rec.write({
                'state': 'done',
                'qc_inspector_id': self.env.user.id,
                'date_check': fields.Datetime.now(),
                'confirm_uid': self.env.uid,
                'confirm_date': fields.Datetime.now(),
            })
        return True


class ProductionQcChecklistItem(models.Model):
    """Satu baris = satu AKTIVITAS pengecekan (bukan produk/barang), mis.
    'Cek Warna', 'Cek Bleeding'. Hasilnya salah satu dari 3 opsi:
    - OK: aktivitas dicek dan sesuai.
    - Not OK: aktivitas dicek dan tidak sesuai.
    - None: aktivitas ini tidak berlaku untuk job/produk ini (mis. produk
      tertentu yang lewat mesin ini memang tidak perlu dicek hal tersebut).
    """
    _name = 'lpj.production.qc.checklist.item'
    _description = 'Aktivitas QC'
    _order = 'sequence, id'

    checklist_id = fields.Many2one(
        'lpj.production.qc.checklist', string='Checklist', required=True, ondelete='cascade')
    checklist_state = fields.Selection(
        related='checklist_id.state', string='Status Checklist', readonly=True, store=True,
        help="Cuma dipakai di tampilan Kanban (lihat views/qc_checklist_view.xml) "
             "untuk menyembunyikan tombol OK/Not OK/None begitu checklist induknya "
             "sudah dikonfirmasi (Done) -- tanpa ini, template kanban tidak bisa "
             "tahu status checklist induk dari baris item saja.")
    # Field khusus laporan QC (tidak ditampilkan di form)
    ok_id = fields.Many2one(
        'lpj.production.ok', string='Order Kerja',
        related='checklist_id.ok_id', store=True, readonly=True)
    workcenter_group_id = fields.Many2one(
        'lpj.workcenter.group', string='Kategori Proses',
        related='checklist_id.workcenter_group_id', store=True, readonly=True)
    workcenter_id = fields.Many2one(
        'mrp.workcenter', string='Mesin',
        related='checklist_id.workcenter_id', store=True, readonly=True)
    qc_inspector_id = fields.Many2one(
        'res.users', string='QC Inspector',
        related='checklist_id.qc_inspector_id', store=True, readonly=True)
    date_check = fields.Datetime(
        string='Tanggal Pengecekan',
        related='checklist_id.date_check', store=True, readonly=True)
    result_uid = fields.Many2one(
        'res.users', string='Diisi oleh', readonly=True, copy=False,
        help="User yang terakhir menekan tombol OK / Not OK / N/A.")
    result_date = fields.Datetime(
        string='Waktu Diisi', readonly=True, copy=False,
        help="Waktu terakhir tombol OK / Not OK / N/A ditekan.")
    item_template_id = fields.Many2one('lpj.qc.item.template', string='Referensi Aktivitas QC')
    sequence = fields.Integer(default=10)
    name = fields.Char(string='Aktivitas QC', required=True)
    result = fields.Selection([
        ('ok', 'OK (QC Pass)'),
        ('not_ok', 'Not OK'),
        ('none', 'None (Tidak Berlaku)'),
    ], string='Hasil')
    note = fields.Char(string='Catatan')

    @api.model
    def create(self, vals):
        if not self.env.context.get('qc_items_internal'):
            raise UserError(_(
                "Aktivitas QC tidak bisa ditambah manual -- daftar aktivitas "
                "diambil dari Master Aktivitas QC."))
        return super(ProductionQcChecklistItem, self).create(vals)

    @api.multi
    def unlink(self):
        if not self.env.context.get('qc_items_internal'):
            raise UserError(_(
                "Aktivitas QC tidak bisa dihapus -- daftar aktivitas "
                "diambil dari Master Aktivitas QC."))
        return super(ProductionQcChecklistItem, self).unlink()

    @api.multi
    def write(self, vals):
        if 'result' in vals and 'result_uid' not in vals:
            vals = dict(vals, result_uid=self.env.uid,
                        result_date=fields.Datetime.now())
        return super(ProductionQcChecklistItem, self).write(vals)

    @api.multi
    def _check_checklist_editable(self):
        for rec in self:
            if rec.checklist_id.state == 'done':
                raise UserError(_(
                    "Checklist ini sudah dikonfirmasi (Done) -- tidak bisa "
                    "diubah lagi lewat tombol cepat. Set ke Draft dulu kalau "
                    "memang perlu dikoreksi."))

    @api.multi
    def _reopen_after_item_action(self):
        """Di popup, tombol object yang mengembalikan False menutup popup.
        Kembalikan aksi buka-ulang checklist supaya QC tetap di daftar."""
        if len(self) == 1:
            return self.checklist_id._reopen_action()
        return True

    @api.multi
    def action_set_ok(self):
        """Tombol cepat 'OK' di kartu Kanban mobile -- 1 tap langsung set
        hasil, tanpa buka dropdown/form terpisah."""
        self._check_checklist_editable()
        self.write({'result': 'ok', 'note': False})
        return self._reopen_after_item_action()

    @api.multi
    def action_set_not_ok(self):
        """Not OK wajib disertai catatan: buka popup catatan (wizard); hasil
        baru tersimpan setelah catatan diisi."""
        self.ensure_one()
        self._check_checklist_editable()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Not OK -- isi catatan'),
            'res_model': 'lpj.production.qc.notok.wizard',
            'view_type': 'form',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_item_id': self.id,
                        'default_note': self.note if self.result == 'not_ok' else False},
        }

    @api.multi
    def action_set_none(self):
        self._check_checklist_editable()
        self.write({'result': 'none', 'note': False})
        return self._reopen_after_item_action()


class ProductionQcNotOkWizard(models.TransientModel):
    """Popup catatan wajib saat satu aktivitas QC ditandai Not OK."""
    _name = 'lpj.production.qc.notok.wizard'
    _description = 'Catatan Not OK Aktivitas QC'

    item_id = fields.Many2one(
        'lpj.production.qc.checklist.item', string='Aktivitas', required=True,
        readonly=True)
    item_name = fields.Char(related='item_id.name', readonly=True, string='Aktivitas QC')
    note = fields.Char(string='Catatan (wajib)')  # wajib dicek di action_save, bukan required: supaya tombol Batal tidak terblokir validasi form

    @api.multi
    def action_save(self):
        self.ensure_one()
        note = (self.note or '').strip()
        if not note:
            raise UserError(_("Catatan wajib diisi untuk hasil Not OK."))
        self.item_id._check_checklist_editable()
        self.item_id.write({'result': 'not_ok', 'note': note})
        return self.item_id.checklist_id._reopen_action()

    @api.multi
    def action_back(self):
        """Batal: kembali ke daftar aktivitas checklist, tanpa mengubah hasil."""
        self.ensure_one()
        return self.item_id.checklist_id._reopen_action()
