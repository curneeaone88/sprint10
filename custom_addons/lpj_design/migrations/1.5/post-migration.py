# -*- coding: utf-8 -*-
def migrate(cr, version):
    """Hotprint Code lama (satu Char di product_template) dipindah menjadi
    satu baris di daftar Hotprint Code (one2many). Kolom lama dibiarkan."""
    if not version:
        return
    cr.execute("""SELECT 1 FROM information_schema.columns
                   WHERE table_name='product_template' AND column_name='x_hotprint_code'""")
    if not cr.fetchone():
        return
    cr.execute("""
        INSERT INTO lpj_product_hotprint
               (product_tmpl_id, sequence, name, create_uid, create_date, write_uid, write_date)
        SELECT pt.id, 10, btrim(pt.x_hotprint_code), 1, now() at time zone 'utc', 1, now() at time zone 'utc'
          FROM product_template pt
         WHERE COALESCE(btrim(pt.x_hotprint_code), '') <> ''
           AND NOT EXISTS (SELECT 1 FROM lpj_product_hotprint h WHERE h.product_tmpl_id = pt.id)
    """)
