# -*- coding: utf-8 -*-
"""Pemuat data master awal (hasil pindahan dari DB trial).

Data ada di data/master_data.json. Prinsip: HANYA MEMBUAT YANG BELUM ADA,
tidak pernah menimpa data yang sudah ada -- aman dijalankan berulang.

Pencocokan memakai nama / kode, bukan id (id di DB trial dan live beda):
Kategori Proses (nama), Mesin (kode atau nama), Routing (kode),
Aktivitas QC (kategori + nama), Produk (Internal Reference).
"""
import io
import json
import logging

from odoo import models, api, tools
from odoo.modules.module import get_module_resource

_logger = logging.getLogger(__name__)


class LpjMasterLoader(models.AbstractModel):
    _name = 'lpj.master.loader'
    _description = 'Pemuat Data Master Awal'

    @api.model
    def _read_data(self):
        path = get_module_resource('lpj_design', 'data', 'master_data.json')
        with io.open(path, encoding='utf-8') as f:
            return json.load(f)

    @api.model
    def load_all(self):
        data = self._read_data()
        env = self.sudo().env
        rep = {'dibuat': {}, 'sudah_ada': {}, 'dilewati': []}

        def made(k):
            rep['dibuat'][k] = rep['dibuat'].get(k, 0) + 1

        def had(k):
            rep['sudah_ada'][k] = rep['sudah_ada'].get(k, 0) + 1

        # 1. Kategori Proses
        Group = env['lpj.workcenter.group'].with_context(active_test=False)
        gmap = {}
        for g in data['groups']:
            rec = Group.search([('name', '=', g['name'])], limit=1)
            if rec:
                had('Kategori Proses')
            else:
                rec = Group.create({
                    'name': g['name'], 'code': g['code'] or False,
                    'sequence': g['sequence'], 'x_input_mode': g['x_input_mode'],
                    'is_material_consumption_stage': g['is_material_consumption_stage']})
                made('Kategori Proses')
            gmap[g['name']] = rec

        # 2. Mesin
        Wc = env['mrp.workcenter'].with_context(active_test=False)
        for m in data['machines']:
            rec = False
            if m['code']:
                rec = Wc.search([('x_code', '=', m['code'])], limit=1)
            if not rec:
                rec = Wc.search([('name', '=', m['name'])], limit=1)
            if rec:
                had('Mesin')
                continue
            Wc.create({
                'name': m['name'], 'x_code': m['code'], 'capacity': m['capacity'] or 1.0,
                'oee_target': m['oee_target'] or 90.0,
                'x_capacity_qty': m['x_capacity_qty'], 'x_capacity_uom': m['x_capacity_uom'],
                'x_default_priority': m['x_default_priority'],
                'x_active_production': m['x_active_production'],
                'x_description': m['x_description'] or False,
                'x_workcenter_group_ids': [(6, 0, [gmap[n].id for n in m['groups'] if n in gmap])],
            })
            made('Mesin')

        # 3. Routing
        Routing = env['lpj.routing'].with_context(active_test=False)
        for r in data['routings']:
            if Routing.search([('code', '=', r['code'])], limit=1):
                had('Routing')
                continue
            lines = []
            for l in r['lines']:
                if l['group'] in gmap:
                    lines.append((0, 0, {'sequence': l['sequence'],
                                         'workcenter_group_id': gmap[l['group']].id}))
            Routing.create({'code': r['code'], 'name': r['name'],
                            'x_ref_days': r['x_ref_days'], 'line_ids': lines})
            made('Routing')

        # 4. Aktivitas QC
        Qc = env['lpj.qc.item.template'].with_context(active_test=False)
        for q in data['qc_items']:
            g = gmap.get(q['group'])
            if not g:
                continue
            if Qc.search([('workcenter_group_id', '=', g.id), ('name', '=', q['name'])], limit=1):
                had('Aktivitas QC')
                continue
            Qc.create({'name': q['name'], 'workcenter_group_id': g.id,
                       'sequence': q['sequence']})
            made('Aktivitas QC')

        # 5. Data produksi pada Master Product (cocok lewat Internal Reference)
        Product = env['product.product'].with_context(active_test=False)
        for p in data['products']:
            prod = Product.search([('default_code', '=', p['code'])], limit=1)
            if not prod:
                rep['dilewati'].append(u'%s (%s) -- produk tidak ada' % (p['code'], p['name']))
                continue
            tmpl = prod.product_tmpl_id
            vals = {}
            if p['routing'] and not tmpl.x_default_routing_id:
                routing = Routing.search([('code', '=', p['routing'])], limit=1)
                if routing:
                    vals['x_default_routing_id'] = routing.id
            if p['layout_qty_pcs'] and not tmpl.x_layout_qty_pcs:
                vals.update({'x_layout_qty_pcs': p['layout_qty_pcs'],
                             'x_layout_width': p['layout_width'] or 330.0,
                             'x_layout_length': p['layout_length']})
            if p['diecut_code'] and not tmpl.x_diecut_code:
                vals['x_diecut_code'] = p['diecut_code']
            if p['hotprint'] and not tmpl.x_hotprint_ids:
                vals['x_hotprint_ids'] = [(0, 0, {'sequence': 10 * (i + 1), 'name': n})
                                          for i, n in enumerate(p['hotprint'])]
            if vals:
                tmpl.write(vals)
                made('Data produksi produk')
            else:
                had('Data produksi produk')
            if p['bom'] and not tmpl.bom_line_ids:
                cmds = []
                for b in p['bom']:
                    mat = Product.search([('default_code', '=', b['material'])], limit=1)
                    if mat:
                        cmds.append((0, 0, {'sequence': b['sequence'],
                                            'material_product_id': mat.id,
                                            'qty_per_unit': b['qty']}))
                    else:
                        rep['dilewati'].append(u'BOM %s: bahan %s tidak ada' % (p['code'], b['material']))
                if cmds:
                    tmpl.write({'bom_line_ids': cmds})
                    made('BOM produk')
            # Unlock OK hanya kalau datanya lengkap (Routing & Layout)
            if p['unlock'] and not tmpl.x_can_be_production:
                if tmpl._get_design_missing():
                    rep['dilewati'].append(
                        u'%s (%s) -- tetap Lock OK, data belum lengkap: %s' % (
                            p['code'], p['name'], u', '.join(tmpl._get_design_missing())))
                else:
                    tmpl.write({'x_can_be_production': True})
                    made('Produk di-Unlock OK')

        _logger.info("lpj_design master awal: dibuat=%s, sudah ada=%s",
                     rep['dibuat'], rep['sudah_ada'])
        for line in rep['dilewati']:
            _logger.warning("lpj_design master awal dilewati: %s", line)
        return rep
