# -*- coding: utf-8 -*-
"""Pemuat data delta dari DB LIVE ke DB trial (periode 7 - 14 Des 2026).

Isi data/live_delta.json: Customer (res.partner), Master Product, Pre-costing
(SQ + biaya + history), Sales Order beserta barisnya (draft / confirmed).

Prinsip:
- Pencocokan pakai kunci alami, BUKAN id (id live dan trial bisa beda):
  SO = nomor, SQ = nomor, Produk = Internal Reference, Customer = nama.
  Yang sudah ada di trial DIPERBARUI mengikuti data live; yang belum ada DIBUAT.
- Aman dijalankan berulang (pemetaan id live -> trial disimpan di
  ir.model.data dengan nama live1214_<tabel>_<id>).
- Isian khusus modul desain/produksi (Status Desain, Unlock OK, dst) tidak
  ditimpa; baris SO confirmed yang punya SQ otomatis dinilai Status Desainnya.
- Dokumen turunan (DO / invoice / OK) tidak ikut disalin.
"""
import io
import json
import logging

from odoo import models, api
from odoo.modules.module import get_module_resource

_logger = logging.getLogger(__name__)

MODEL_OF = {
    'res_partner': 'res.partner',
    'product_template': 'product.template',
    'product_product': 'product.product',
    'sale_order': 'sale.order',
    'sale_order_line': 'sale.order.line',
    'x_sales_quotation': 'x.sales.quotation',
    'x_summary_precosting': 'x.summary.precosting',
    'x_history_precosting': 'x.history.precosting',
}
TRANS = ('res_partner', 'product_template', 'product_product', 'sale_order',
         'x_sales_quotation', 'sale_order_line', 'x_summary_precosting',
         'x_history_precosting')
NEVER_COPY = ('procurement_group_id',)
SKIP = object()
PREFIX = 'live1214'


def fields_now():
    import datetime
    return datetime.datetime.utcnow().strftime('%Y-%m-%d %H:%M:%S')


class LpjLiveDeltaLoader(models.AbstractModel):
    _name = 'lpj.live.delta.loader'
    _description = 'Pemuat Data Delta Live -> Trial'

    # ---------------------------------------------------------------- util
    @api.model
    def _data(self, fname='live_delta.json'):
        path = get_module_resource('lpj_design', 'data', fname)
        with io.open(path, encoding='utf-8') as f:
            return json.load(f)

    def _setup(self, data):
        self._cr_ = self.env.cr
        self.D = data
        self.map = dict((t, {}) for t in TRANS)
        self._cols = {}
        self._exists = {}
        self._users = {}
        self._defaults = {}
        self.touched = dict((t, set()) for t in TRANS)   # id trial
        self.rep = {}

    def _count(self, key, what):
        self.rep.setdefault(key, {}).setdefault(what, 0)
        self.rep[key][what] += 1

    def table_cols(self, table):
        if table not in self._cols:
            self.env.cr.execute("""SELECT column_name FROM information_schema.columns
                                    WHERE table_schema='public' AND table_name=%s""", (table,))
            self._cols[table] = set(r[0] for r in self.env.cr.fetchall())
        return self._cols[table]

    def row_exists(self, table, rid):
        if table not in self._exists:
            if not self.table_cols(table):
                self._exists[table] = set()
            else:
                self.env.cr.execute('SELECT id FROM "%s"' % table)
                self._exists[table] = set(r[0] for r in self.env.cr.fetchall())
        return int(rid) in self._exists[table]

    def user_id(self, live_id, fallback):
        if live_id is None:
            return fallback
        if live_id not in self._users:
            login = self.D['users'].get(live_id)
            res = None
            if login:
                self.env.cr.execute("SELECT id FROM res_users WHERE login=%s", (login,))
                r = self.env.cr.fetchone()
                res = r[0] if r else None
            self._users[live_id] = res
        return self._users[live_id] if self._users[live_id] else fallback

    def fk_value(self, table, col, val):
        if val is None:
            return None
        if col in NEVER_COPY:
            return None
        if col in ('create_uid', 'write_uid'):
            return self.user_id(val, 1)
        tgt = self.D['fk'].get(table, {}).get(col)
        if not tgt:
            return val
        if tgt == 'res_users':
            return self.user_id(val, None)
        if tgt in self.map:
            res = self.map[tgt].get(val)
        else:
            res = int(val) if self.row_exists(tgt, val) else None
        # tidak bisa dipetakan -> kolom dilewati (nilai lama trial dipertahankan)
        return res if res is not None else SKIP

    def defaults_for(self, table, provided):
        """Nilai default ORM untuk kolom yang tidak ada di data live
        (kolom tambahan modul trial)."""
        if table not in self._defaults:
            if MODEL_OF[table] not in self.env.registry:
                self._defaults[table] = {}
                return self._defaults[table]
            Model = self.env[MODEL_OF[table]]
            names = [n for n, f in Model._fields.items()
                     if f.store and f.column_type and n != 'id'
                     and n not in provided and n in self.table_cols(table)]
            self._defaults[table] = Model.default_get(names) if names else {}
        return self._defaults[table]

    def xmlid_get(self, table, live_id):
        name = '%s_%s_%s' % (PREFIX, table, live_id)
        self.env.cr.execute("""SELECT res_id FROM ir_model_data
                                WHERE module='lpj_design' AND name=%s AND model=%s""",
                            (name, MODEL_OF[table]))
        r = self.env.cr.fetchone()
        if r and self.row_exists(table, r[0]):
            return r[0]
        return None

    def xmlid_set(self, table, live_id, res_id):
        name = '%s_%s_%s' % (PREFIX, table, live_id)
        self.env.cr.execute("""DELETE FROM ir_model_data WHERE module='lpj_design' AND name=%s""", (name,))
        self.env.cr.execute("""INSERT INTO ir_model_data (module, name, model, res_id, noupdate, create_date, write_date, create_uid, write_uid)
                               VALUES ('lpj_design', %s, %s, %s, true, now() at time zone 'utc', now() at time zone 'utc', 1, 1)""",
                            (name, MODEL_OF[table], res_id))

    def build_vals(self, table, cols, row, skip=()):
        have = self.table_cols(table)
        vals = {}
        for c, v in zip(cols, row):
            if c == 'id' or c not in have or c in skip:
                continue
            nv = self.fk_value(table, c, v)
            if nv is not SKIP:
                vals[c] = nv
        return vals

    def required_cols(self, table):
        """Kolom NOT NULL tanpa default di DB trial: {kolom: (tipe, tabel_fk)}."""
        if not hasattr(self, '_req'):
            self._req = {}
        if table not in self._req:
            cr = self.env.cr
            cr.execute("""SELECT column_name, data_type FROM information_schema.columns
                            WHERE table_schema='public' AND table_name=%s
                              AND is_nullable='NO' AND column_default IS NULL
                              AND column_name <> 'id'""", (table,))
            cols = dict(cr.fetchall())
            cr.execute("""SELECT a.attname, cf.relname
                            FROM pg_constraint c
                            JOIN pg_class ct ON ct.oid = c.conrelid
                            JOIN pg_class cf ON cf.oid = c.confrelid
                            JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
                           WHERE c.contype = 'f' AND ct.relname = %s AND array_length(c.conkey, 1) = 1""", (table,))
            fks = dict(cr.fetchall())
            self._req[table] = dict((c, (t, fks.get(c))) for c, t in cols.items())
        return self._req[table]

    def _fallback(self, col, dtype, fk_table):
        if fk_table:
            cr = self.env.cr
            cr.execute('SELECT id FROM "%s" ORDER BY id LIMIT 1' % fk_table)
            r = cr.fetchone()
            return r[0] if r else None
        if dtype in ('integer', 'bigint', 'smallint', 'numeric', 'double precision', 'real'):
            return 0
        if dtype == 'boolean':
            return False
        if dtype in ('character varying', 'text', 'character'):
            return ''
        if dtype.startswith('timestamp'):
            return fields_now()
        if dtype == 'date':
            return fields_now()[:10]
        return None

    def _next_id(self, table):
        """ID baru. Beberapa tabel di trial tidak punya sequence yang terhubung
        ke kolom id (pg_get_serial_sequence = NULL) -> buat / pakai <tabel>_id_seq."""
        cr = self.env.cr
        cr.execute('SELECT pg_get_serial_sequence(%s, %s)', ('"%s"' % table, 'id'))
        seq = cr.fetchone()[0]
        if not seq:
            seq_name = '%s_id_seq' % table
            cr.execute("SELECT 1 FROM pg_class WHERE relkind='S' AND relname=%s", (seq_name,))
            if not cr.fetchone():
                cr.execute('SELECT COALESCE(MAX(id), 0) + 1 FROM "%s"' % table)
                start = cr.fetchone()[0]
                cr.execute('CREATE SEQUENCE "%s" START WITH %s' % (seq_name, start))
                cr.execute('ALTER TABLE "%s" ALTER COLUMN id SET DEFAULT nextval(\'"%s"\'::regclass)' % (table, seq_name))
                cr.execute('ALTER SEQUENCE "%s" OWNED BY "%s".id' % (seq_name, table))
            seq = '"%s"' % seq_name
        cr.execute('SELECT nextval(%s)', (seq,))
        nid = cr.fetchone()[0]
        # pastikan tidak bentrok dengan id yang sudah ada (sequence ketinggalan)
        cr.execute('SELECT 1 FROM "%s" WHERE id=%%s' % table, (nid,))
        if cr.fetchone():
            cr.execute('SELECT COALESCE(MAX(id), 0) FROM "%s"' % table)
            mx = cr.fetchone()[0]
            cr.execute('SELECT setval(%s, %s)', (seq, mx))
            cr.execute('SELECT nextval(%s)', (seq,))
            nid = cr.fetchone()[0]
        return nid

    def _d_insert(self, table, vals):
        vals = dict(vals)
        for k, v in self.defaults_for(table, set(vals)).items():
            if k not in vals and v is not None:
                vals[k] = v
        # kolom wajib yang masih kosong (mis. master konfigurasi belum ada di trial)
        for col, (dtype, fk_table) in self.required_cols(table).items():
            if vals.get(col) is None:
                fb = self._fallback(col, dtype, fk_table)
                if fb is not None:
                    vals[col] = fb
                    self._count(table, 'kolom wajib diisi pengganti: %s' % col)
        cols = sorted(vals)
        new_id = self._next_id(table)
        self.env.cr.execute(
            'INSERT INTO "%s" (id, %s) VALUES (%%s, %s)' % (
                table, ', '.join('"%s"' % c for c in cols), ', '.join(['%s'] * len(cols))),
            [new_id] + [vals[c] for c in cols])
        self._exists.get(table, set()).add(new_id)
        return new_id

    def _d_update(self, table, rid, vals):
        vals = dict((k, v) for k, v in vals.items() if k not in ('create_uid', 'create_date'))
        if not vals:
            return
        cols = sorted(vals)
        self.env.cr.execute(
            'UPDATE "%s" SET %s WHERE id=%%s' % (table, ', '.join('"%s"=%%s' % c for c in cols)),
            [vals[c] for c in cols] + [rid])

    def _d_lookup(self, sql, params):
        self.env.cr.execute(sql, params)
        r = self.env.cr.fetchone()
        return r[0] if r else None

    # --------------------------------------------------------------- generic
    def _run_table(self, table, finder, skip_update_ref=True, skip_cols=()):
        """finder(row_dict) -> id trial atau None. Isi self.map[table]."""
        blocks = self.D['tables'][table]
        for part in ('ref', 'core'):
            blk = blocks.get(part)
            if not blk:
                continue
            cols = blk['cols']
            for row in blk['rows']:
                live_id = row[cols.index('id')]
                rd = dict(zip(cols, row))
                tid = self.xmlid_get(table, live_id) or finder(rd)
                vals = self.build_vals(table, cols, row, skip=skip_cols)
                if table == 'product_product' and vals.get('barcode'):
                    # barcode harus unik: kalau dipakai produk lain di trial, dikosongkan
                    other = self._d_lookup("SELECT id FROM product_product WHERE barcode=%s AND id<>%s LIMIT 1",
                                           (vals['barcode'], tid or 0))
                    if other:
                        vals.pop('barcode')
                        self._count(table, 'barcode bentrok dilewati')
                if tid:
                    self.map[table][live_id] = tid
                    if part == 'core':
                        self._d_update(table, tid, vals)
                        self.touched[table].add(tid)
                        self._count(table, 'diperbarui')
                    else:
                        self._count(table, 'sudah ada (referensi)')
                else:
                    tid = self._d_insert(table, vals)
                    self.map[table][live_id] = tid
                    self.touched[table].add(tid)
                    self._count(table, 'dibuat' if part == 'core' else 'dibuat (referensi)')
                self.xmlid_set(table, live_id, tid)

    # --------------------------------------------------------------- main
    @api.model
    def load_all(self, fname='live_delta.json'):
        data = self._data(fname)
        self = self.sudo()
        self._setup(data)
        cr = self.env.cr

        # 1. Customer: kunci = nama (+ email kalau ada)
        def find_partner(r):
            if r.get('id') and self.row_exists('res_partner', r['id']):
                n = self._d_lookup("SELECT name FROM res_partner WHERE id=%s", (int(r['id']),))
                if n == r['name']:
                    return int(r['id'])
            if r.get('email'):
                x = self._d_lookup("SELECT id FROM res_partner WHERE name=%s AND email=%s ORDER BY id LIMIT 1",
                                (r['name'], r['email']))
                if x:
                    return x
            return self._d_lookup("SELECT id FROM res_partner WHERE name=%s AND COALESCE(parent_id,0)=0 AND active ORDER BY id LIMIT 1",
                               (r['name'],))
        self._run_table('res_partner', find_partner,
                        skip_cols=('parent_id', 'commercial_partner_id'))
        # kolom self-FK diisi setelah semua partner terpetakan
        for part in ('ref', 'core'):
            blk = data['tables']['res_partner'].get(part)
            cols = blk['cols']
            for row in blk['rows']:
                rd = dict(zip(cols, row))
                tid = self.map['res_partner'].get(rd['id'])
                if not tid:
                    continue
                vals = {}
                if rd.get('parent_id') and self.map['res_partner'].get(rd['parent_id']):
                    vals['parent_id'] = self.map['res_partner'][rd['parent_id']]
                cp = self.map['res_partner'].get(rd.get('commercial_partner_id')) or tid
                vals['commercial_partner_id'] = cp
                self._d_update('res_partner', tid, vals)

        # 2. Master Product: template dicocokkan lewat kode produknya
        prod_rows = data['tables']['product_product']
        codes_by_tmpl = {}
        barcodes_by_tmpl = {}
        for part in ('ref', 'core'):
            blk = prod_rows.get(part)
            cols = blk['cols']
            for row in blk['rows']:
                rd = dict(zip(cols, row))
                codes_by_tmpl.setdefault(rd['product_tmpl_id'], []).append(rd['default_code'])
                if rd.get('barcode'):
                    barcodes_by_tmpl.setdefault(rd['product_tmpl_id'], []).append(rd['barcode'])

        tmpl_name = {}
        for part in ('ref', 'core'):
            blk = data['tables']['product_template'].get(part)
            for row in blk['rows']:
                tmpl_name[row[blk['cols'].index('id')]] = row[blk['cols'].index('name')]

        def find_tmpl(r):
            # id sama + nama sama (data sebelum DB trial diambil) -> paling pasti
            x = self._d_lookup("SELECT id FROM product_template WHERE id=%s AND name=%s",
                               (int(r['id']), r['name']))
            if x:
                return x
            for code in codes_by_tmpl.get(r['id'], []):
                if code:
                    x = self._d_lookup("SELECT product_tmpl_id FROM product_product WHERE default_code=%s ORDER BY id LIMIT 1", (code,))
                    if x:
                        return x
            for bc in barcodes_by_tmpl.get(r['id'], []):
                x = self._d_lookup("SELECT product_tmpl_id FROM product_product WHERE barcode=%s ORDER BY id LIMIT 1", (bc,))
                if x:
                    return x
            return None
        self._run_table('product_template', find_tmpl)

        def find_prod(r):
            x = self._d_lookup(
                "SELECT p.id FROM product_product p JOIN product_template t ON t.id=p.product_tmpl_id "
                "WHERE p.id=%s AND t.name=%s", (int(r['id']), tmpl_name.get(r['product_tmpl_id'])))
            if x:
                return x
            if r.get('default_code'):
                x = self._d_lookup("SELECT id FROM product_product WHERE default_code=%s ORDER BY id LIMIT 1",
                                   (r['default_code'],))
                if x:
                    return x
            if r.get('barcode'):
                return self._d_lookup("SELECT id FROM product_product WHERE barcode=%s ORDER BY id LIMIT 1",
                                      (r['barcode'],))
            return None
        # product_tmpl_id dipetakan lewat self.map (FK ke product_template)
        self.D['fk']['product_product']['product_tmpl_id'] = 'product_template'
        self._run_table('product_product', find_prod)

        # 3. SO
        def find_so(r):
            return self._d_lookup("SELECT id FROM sale_order WHERE name=%s", (r['name'],))
        self._run_table('sale_order', find_so)

        # 4. SQ (Pre-costing)
        def find_sq(r):
            return self._d_lookup("SELECT id FROM x_sales_quotation WHERE name=%s", (r['name'],))
        self._run_table('x_sales_quotation', find_sq)

        # 5. Baris SO: cocok lewat (SO, produk, urutan ke-n)
        sol = data['tables']['sale_order_line']['core']
        c = sol['cols']
        so_name_by_live = {}
        sob = data['tables']['sale_order']['core']
        for row in sob['rows']:
            rd = dict(zip(sob['cols'], row))
            so_name_by_live[rd['id']] = rd['name']
        nth = {}
        sol_rows = sorted(sol['rows'], key=lambda r: int(r[c.index('id')]))
        used = set()
        for row in sol_rows:
            rd = dict(zip(c, row))
            live_id = rd['id']
            tid = self.xmlid_get('sale_order_line', live_id)
            so_t = self.map['sale_order'].get(rd['order_id'])
            pr_t = self.map['product_product'].get(rd['product_id'])
            if not tid and so_t and self.row_exists('sale_order_line', live_id):
                # id sama & SO sama = baris yang sama (id lama sebelum trial diambil)
                if self._d_lookup("SELECT id FROM sale_order_line WHERE id=%s AND order_id=%s",
                                  (int(live_id), so_t)) and int(live_id) not in used:
                    tid = int(live_id)
            if not tid and so_t:
                cands = [x[0] for x in self._query_all(
                    "SELECT id FROM sale_order_line WHERE order_id=%s AND product_id IS NOT DISTINCT FROM %s ORDER BY id",
                    (so_t, pr_t))]
                cands = [x for x in cands if x not in used]
                if cands:
                    tid = cands[0]
            vals = self.build_vals('sale_order_line', c, row)
            if tid:
                used.add(tid)
                self._d_update('sale_order_line', tid, vals)
                self._count('sale_order_line', 'diperbarui')
            else:
                tid = self._d_insert('sale_order_line', vals)
                used.add(tid)
                self._count('sale_order_line', 'dibuat')
            self.map['sale_order_line'][live_id] = tid
            self.touched['sale_order_line'].add(tid)
            self.xmlid_set('sale_order_line', live_id, tid)

        # 5b. Baris yang dulu dimuat loader tetapi sudah dihapus di live -> hapus juga
        live_ids = set(r[c.index('id')] for r in sol_rows)
        so_ids = [t for t in self.map['sale_order'].values()]
        if so_ids:
            self.env.cr.execute("""SELECT l.id, d.name FROM sale_order_line l
                                    JOIN ir_model_data d ON d.res_id = l.id AND d.model = 'sale.order.line'
                                         AND d.module = 'lpj_design' AND d.name LIKE %s
                                   WHERE l.order_id IN %s""", (PREFIX + '_sale_order_line_%', tuple(so_ids)))
            for lid, nm in self.env.cr.fetchall():
                live_id = nm.rsplit('_', 1)[1]
                if live_id in live_ids or lid in used:
                    continue
                if self.table_cols('lpj_production_ok') and 'sale_order_line_id' in self.table_cols('lpj_production_ok'):
                    self.env.cr.execute("SELECT 1 FROM lpj_production_ok WHERE sale_order_line_id=%s LIMIT 1", (lid,))
                    if self.env.cr.fetchone():
                        continue
                self.env.cr.execute("SAVEPOINT live_del")
                try:
                    self.env.cr.execute("DELETE FROM sale_order_line WHERE id=%s", (lid,))
                    self.env.cr.execute("DELETE FROM ir_model_data WHERE module='lpj_design' AND name=%s", (nm,))
                    self.env.cr.execute("RELEASE SAVEPOINT live_del")
                    self._count('sale_order_line', 'dihapus (sudah dihapus di live)')
                except Exception:
                    self.env.cr.execute("ROLLBACK TO SAVEPOINT live_del")
                    self._count('sale_order_line', 'gagal dihapus (masih dipakai)')

        # 6. Anak pre-costing (hanya yang dibuat dalam periode, tanpa duplikat)
        for table, parent_col in (('x_summary_precosting', 'x_sq'), ('x_history_precosting', 'x_id_sq')):
            blk = data['tables'][table]['core']
            cols = blk['cols']
            for row in blk['rows']:
                live_id = row[cols.index('id')]
                if self.xmlid_get(table, live_id):
                    self._count(table, 'sudah ada')
                    continue
                vals = self.build_vals(table, cols, row)
                if not vals.get(parent_col):
                    continue
                tid = self._d_insert(table, vals)
                self.map[table][live_id] = tid
                self.xmlid_set(table, live_id, tid)
                self._count(table, 'dibuat')

        # 7. Relasi fitur
        self._rel('x_feature_cost_precost_x_sales_quotation_rel', 'x_sales_quotation_id',
                  'x_feature_cost_precost_id', data['rel_sq'], 'x_sales_quotation')
        self._rel('product_template_x_feature_cost_precost_rel', 'product_template_id',
                  'x_feature_cost_precost_id', data['rel_pt'], 'product_template')

        self._fixups()
        _logger.info("lpj_design live delta: %s", self.rep)
        return self.rep

    def _query_all(self, sql, params):
        self.env.cr.execute(sql, params)
        return self.env.cr.fetchall()

    def _rel(self, table, col_parent, col_feat, rows, parent_table):
        if not self.table_cols(table):
            return
        by_parent = {}
        for p, f in rows:
            by_parent.setdefault(p, []).append(f)
        for live_p, feats in by_parent.items():
            tp = self.map[parent_table].get(live_p)
            if not tp:
                continue
            self.env.cr.execute('DELETE FROM "%s" WHERE "%s"=%%s' % (table, col_parent), (tp,))
            for f in feats:
                if self.row_exists('x_feature_cost_precost', f):
                    self.env.cr.execute('INSERT INTO "%s" ("%s","%s") VALUES (%%s,%%s)' % (table, col_parent, col_feat),
                                        (tp, int(f)))
            self._count(table, 'orang/produk diatur')

    def _fixups(self):
        cr = self.env.cr
        lines = sorted(self.touched['sale_order_line'])
        if lines and 'x_so_confirm_date' in self.table_cols('sale_order_line'):
            cr.execute("""UPDATE sale_order_line l SET x_so_confirm_date = o.confirmation_date
                            FROM sale_order o WHERE o.id = l.order_id AND l.id IN %s""", (tuple(lines),))
        self.env.invalidate_all()
        # Status Desain untuk baris SO confirmed yang punya SQ
        Sol = self.env['sale.order.line'].sudo()
        recs = Sol.browse(lines).filtered(lambda l: l.order_id.state in ('sale', 'done'))
        if hasattr(recs, '_init_design_status'):
            recs._init_design_status()
        self.rep['status_desain_dinilai'] = {'baris': len(recs)}

    @api.model
    def action_load_live_delta(self):
        # idempotent: file lama (7-14 Des) lalu file baru (14-18 Des)
        self.load_all('live_delta.json')
        self.load_all('live_delta_1218.json')
        return {
            'type': 'ir.actions.client', 'tag': 'reload',
        }
