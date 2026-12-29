# -*- coding: utf-8 -*-
"""Alur baru: Master Product yang sudah punya OK (di-confirm, bukan draft/batal)
dikunci kembali (Lock OK) dan approval AW/Layout direset, sehingga repeat order
masuk Desain lagi. Item SO yang sudah ada tidak diubah."""


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        UPDATE product_template pt
           SET x_can_be_production = FALSE,
               x_aw_approved = FALSE, x_aw_approved_by = NULL, x_aw_approved_date = NULL,
               x_layout_approved = FALSE, x_layout_approved_by = NULL, x_layout_approved_date = NULL
         WHERE pt.x_can_be_production
           AND pt.id IN (
               SELECT pp.product_tmpl_id
                 FROM lpj_production_ok ok
                 JOIN product_product pp ON pp.id = ok.product_id
                WHERE ok.state NOT IN ('draft', 'cancel'))""")
