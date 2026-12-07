# -*- coding: utf-8 -*-
"""Hot Print Plate Code: Many2one (sempat ada di build sebelumnya) -> baris
one2many. Nilai lama dipindah jadi satu baris per produk."""


def migrate(cr, version):
    if not version:
        return
    cr.execute("""SELECT 1 FROM information_schema.columns
                   WHERE table_name='product_template' AND column_name='x_plate_code_id'""")
    if not cr.fetchone():
        return
    cr.execute("""
        INSERT INTO lpj_product_plate (product_tmpl_id, sequence, code_id, name, create_uid, create_date, write_uid, write_date)
        SELECT pt.id, 10, pt.x_plate_code_id, c.name, 1, now() at time zone 'utc', 1, now() at time zone 'utc'
          FROM product_template pt JOIN lpj_hotprint_plate_code c ON c.id = pt.x_plate_code_id
         WHERE pt.x_plate_code_id IS NOT NULL
           AND NOT EXISTS (SELECT 1 FROM lpj_product_plate x WHERE x.product_tmpl_id = pt.id)
    """)
