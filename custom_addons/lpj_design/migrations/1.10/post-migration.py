# -*- coding: utf-8 -*-
"""Kode Diecut / Hotprint teks bebas di Master Product -> Master Diecut Code /
Hotprint Code. Kode unik dibuatkan masternya, lalu produk ditautkan."""


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        INSERT INTO lpj_diecut_code (name, active, create_uid, create_date, write_uid, write_date)
        SELECT DISTINCT btrim(x_diecut_code), true, 1, now() at time zone 'utc', 1, now() at time zone 'utc'
          FROM product_template
         WHERE COALESCE(btrim(x_diecut_code), '') <> ''
           AND btrim(x_diecut_code) NOT IN (SELECT name FROM lpj_diecut_code)
    """)
    cr.execute("""
        UPDATE product_template pt SET x_diecut_code_id = d.id
          FROM lpj_diecut_code d
         WHERE d.name = btrim(pt.x_diecut_code) AND pt.x_diecut_code_id IS NULL
    """)
    cr.execute("""
        INSERT INTO lpj_hotprint_code (name, active, create_uid, create_date, write_uid, write_date)
        SELECT DISTINCT btrim(name), true, 1, now() at time zone 'utc', 1, now() at time zone 'utc'
          FROM lpj_product_hotprint
         WHERE COALESCE(btrim(name), '') <> ''
           AND btrim(name) NOT IN (SELECT name FROM lpj_hotprint_code)
    """)
    cr.execute("""
        UPDATE lpj_product_hotprint h SET code_id = c.id
          FROM lpj_hotprint_code c
         WHERE c.name = btrim(h.name) AND h.code_id IS NULL
    """)
