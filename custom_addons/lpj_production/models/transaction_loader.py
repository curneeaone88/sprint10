# -*- coding: utf-8 -*-
"""Pemuat transaksi awal (hasil pindahan dari DB trial): user & Login Operator,
Status Desain per item SO, OK beserta tahapan/hasil/checklist QC/histori.

Data: data/transactions.json. Prinsip:
- Hanya MEMBUAT yang belum ada (OK dengan nomor sama dilewati) -- aman diulang.
- Pencocokan lewat login / nomor SO + kode produk / nama, BUKAN id.
- Transaksi STOK (transfer bahan baku) TIDAK dibawa, supaya stok live tidak
  terpotong dua kali. OK berstatus Done dibuat langsung Done tanpa transfer.
"""
import io
import json
import logging
import uuid

from odoo import models, api
from odoo.modules.module import get_module_resource

_logger = logging.getLogger(__name__)

ALLOWED_GROUP_PREFIX = ('lpj_design.', 'lpj_product.', 'lpj_production.')


class LpjTransactionLoader(models.AbstractModel):
    _name = 'lpj.transaction.loader'
    _description = 'Pemuat Transaksi Awal'

    @api.model
    def _read_data(self):
        path = get_module_resource('lpj_production', 'data', 'transactions.json')
        with io.open(path, encoding='utf-8') as f:
            return json.load(f)

    @api.model
    def load_all(self):
        data = self._read_data()
        base_env = self.sudo().with_context(
            lpj_import=True, tracking_disable=True, mail_create_nolog=True,
            mail_create_nosubscribe=True, mail_notrack=True, no_reset_password=True,
            active_test=False).env
        rep = {'dibuat': {}, 'sudah_ada': {}, 'dilewati': [], 'user_baru': []}

        def made(k):
            rep['dibuat'][k] = rep['dibuat'].get(k, 0) + 1

        def had(k):
            rep['sudah_ada'][k] = rep['sudah_ada'].get(k, 0) + 1

        Users = base_env['res.users']
        users = {}

        # ---- 1. User (hanya yang belum ada di live; cocok lewat login)
        def get_user(login):
            if not login:
                return Users.browse()
            return users.get(login) or Users.browse()

        for u in data['users']:
            rec = Users.search([('login', '=', u['login'])], limit=1)
            if rec:
                had('User')
            else:
                gids = set()
                for xid in u['groups']:
                    if xid.startswith(ALLOWED_GROUP_PREFIX):
                        g = base_env.ref(xid, raise_if_not_found=False)
                        if g:
                            gids.add(g.id)
                gids.add(base_env.ref('base.group_user').id)
                rec = Users.create({
                    'name': u['name'], 'login': u['login'], 'active': u['active'],
                    'password': uuid.uuid4().hex, 'groups_id': [(6, 0, list(gids))]})
                made('User')
                rep['user_baru'].append(u['login'])
            users[u['login']] = rec

        # ---- 2. Login Operator (PIN)
        Op = base_env['lpj.operator.login']
        for o in data['operator_logins']:
            user = get_user(o['login'])
            if not user:
                continue
            if Op.search([('user_id', '=', user.id)], limit=1):
                had('Login Operator')
                continue
            Op.create({'user_id': user.id, 'active': o['active'],
                       'pin_hash': o['pin_hash']})
            made('Login Operator')

        # ---- 3. Status Desain per item SO
        Sol = base_env['sale.order.line']

        def find_sol(d):
            lines = Sol.search([('order_id.name', '=', d['so']),
                                ('product_id.default_code', '=', d['code'])], order='id')
            if not lines:
                return Sol.browse()
            same_qty = lines.filtered(lambda l: abs(l.product_uom_qty - d['qty']) < 1e-6)
            if len(same_qty) == 1:
                return same_qty
            return lines[d['nth']] if d['nth'] < len(lines) else lines[0]

        for d in data['design']:
            line = find_sol(d)
            if not line:
                rep['dilewati'].append(u'Status Desain: %s / %s -- item SO tidak ada' % (d['so'], d['code']))
                continue
            if line.x_design_status == d['status']:
                had('Status Desain')
            else:
                line.with_context(design_status_internal=True).write(
                    {'x_design_status': d['status']})
                made('Status Desain')

        # ---- 4. OK + tahapan + QC + histori
        Ok = base_env['lpj.production.ok']
        OkLine = base_env['lpj.production.ok.line'].with_context(
            ok_internal=True, line_internal=True, skip_change_log=True)
        Group = base_env['lpj.workcenter.group']
        Wc = base_env['mrp.workcenter']
        Routing = base_env['lpj.routing']
        Cl = base_env['lpj.production.qc.checklist'].with_context(qc_items_internal=True)
        Tpl = base_env['lpj.qc.item.template']
        Msg = base_env['mail.message']
        admin_partner = base_env.ref('base.partner_root', raise_if_not_found=False) or \
            base_env['res.users'].browse(1).partner_id

        def by_name(model, name):
            if not name:
                return False
            return base_env[model].search([('name', '=', name)], limit=1).id or False

        ok_map = {}
        for d in data['oks']:
            exist = Ok.search([('name', '=', d['name'])], limit=1)
            if exist:
                ok_map[d['name']] = exist
                had('OK')
                continue
            line = find_sol(d)
            if not line:
                rep['dilewati'].append(u'OK %s -- SO %s / produk %s tidak ada di database ini' % (
                    d['name'], d['so'], d['code']))
                continue
            try:
                with base_env.cr.savepoint():
                    routing = Routing.search([('code', '=', d['routing'])], limit=1) if d['routing'] else Routing
                    feats = base_env['x.feature.cost.precost'].search(
                        [('name', 'in', d['features'])]) if d['features'] else base_env['x.feature.cost.precost']
                    vals = {
                        'name': d['name'], 'sale_order_line_id': line.id, 'state': d['state'],
                        'order_type': d['order_type'], 'routing_id': routing.id or False,
                        'responsible_id': get_user(d['responsible']).id or False,
                        'plan_ok': d['plan_ok'] or False, 'x_ref_kirim': d['x_ref_kirim'] or False,
                        'duedate_kirim': d['duedate_kirim'] or False,
                        'duedate_renego': d['duedate_renego'] or d['duedate_kirim'] or False,
                        'qty_plan': d['qty_plan'], 'tolerance_pct': d['tolerance_pct'],
                        'qty_production': d['qty_production'] or 0.0,
                        'x_length': d['x_length'], 'x_width': d['x_width'], 'x_satuan': d['x_satuan'] or False,
                        'x_material_id': by_name('x.config.bahan', d['x_material']),
                        'x_type_roll_id': by_name('x.config_typeroll_product', d['x_type_roll']),
                        'x_diecut_id': by_name('x.config_diecut', d['x_diecut']),
                        'x_diecut_code': d['x_diecut_code'] or False,
                        'x_folder_cetak': (d['x_folder_cetak'] or '')[:10] if len((d['x_folder_cetak'] or '')) >= 10 and (d['x_folder_cetak'] or '')[4:5] == '-' else False,
                        'notes': d['notes'] or False, 'date_done': d['date_done'] or False,
                        'x_feature_ids': [(6, 0, feats.ids)],
                        'x_hotprint_ids': [(0, 0, {'sequence': 10 * (i + 1), 'name': n})
                                           for i, n in enumerate(d['hotprint'])],
                    }
                    parent = ok_map.get(d['parent']) if d['parent'] else False
                    if parent:
                        vals['parent_ok_id'] = parent.id
                    ok = Ok.create(vals)
                    ok_map[d['name']] = ok
                    for ln in d['lines']:
                        grp = Group.search([('name', '=', ln['group'])], limit=1)
                        if not grp:
                            continue
                        line_rec = OkLine.create({
                            'ok_id': ok.id, 'sequence': ln['sequence'],
                            'workcenter_group_id': grp.id,
                            'workcenter_id': Wc.search([('name', '=', ln['workcenter'])], limit=1).id or False
                            if ln['workcenter'] else False,
                            'operator_id': get_user(ln['operator']).id or False,
                            'plan_date': ln['plan_date'] or False,
                            'date_start': ln['date_start'] or False, 'date_end': ln['date_end'] or False,
                            'meter_lari': ln['meter_lari'], 'qty_pcs': ln['qty_pcs'],
                            'state': ln['state'], 'notes': ln['notes'] or False,
                        })
                        for c in ln['checklists']:
                            items = []
                            for it in c['items']:
                                tpl = Tpl.search([('workcenter_group_id', '=', grp.id),
                                                  ('name', '=', it['template'])], limit=1) if it['template'] else Tpl
                                items.append((0, 0, {
                                    'name': it['name'], 'sequence': it['sequence'],
                                    'result': it['result'] or False, 'note': it['note'] or False,
                                    'item_template_id': tpl.id or False}))
                            Cl.create({
                                'ok_line_id': line_rec.id, 'state': c['state'],
                                'date_check': c['date_check'] or False,
                                'qc_inspector_id': get_user(c['inspector']).id or False,
                                'notes': c['notes'] or False, 'item_ids': items})
                            made('Checklist QC')
                    for m in d['messages']:
                        author = get_user(m['author']).partner_id or admin_partner
                        Msg.create({
                            'model': 'lpj.production.ok', 'res_id': ok.id, 'body': m['body'],
                            'date': m['date'], 'message_type': 'notification',
                            'subtype_id': base_env.ref('mail.mt_note').id,
                            'author_id': author.id})
                    made('OK')
            except Exception as e:
                _logger.exception("lpj_production: gagal memuat OK %s", d['name'])
                rep['dilewati'].append(u'OK %s -- error: %s' % (d['name'], e))

        # ---- 5. Nomor urut OK supaya OK baru di database ini tidak bentrok
        seq = base_env['ir.sequence'].search([('code', '=', 'lpj.production.ok')], limit=1)
        if seq and seq.number_next_actual <= data['max_ok_seq']:
            seq.write({'number_next_actual': data['max_ok_seq'] + 1})

        _logger.info("lpj_production transaksi awal: dibuat=%s, sudah ada=%s, user baru=%s",
                     rep['dibuat'], rep['sudah_ada'], rep['user_baru'])
        for line in rep['dilewati']:
            _logger.warning("lpj_production transaksi awal dilewati: %s", line)
        return rep
