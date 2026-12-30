# -*- coding: utf-8 -*-
"""Isi Bentuk pada OK yang sudah ada (kolom baru, masih kosong) dari Master Product."""


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        UPDATE lpj_production_ok ok SET x_bentuk_id = pt.x_bentuk
          FROM product_product pp
          JOIN product_template pt ON pt.id = pp.product_tmpl_id
         WHERE pp.id = ok.product_id AND ok.x_bentuk_id IS NULL
           AND pt.x_bentuk IS NOT NULL""")
