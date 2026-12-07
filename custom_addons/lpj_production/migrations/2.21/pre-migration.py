# -*- coding: utf-8 -*-
"""OK Manual (tanpa SO): kolom SO Line boleh kosong."""


def migrate(cr, version):
    cr.execute("ALTER TABLE lpj_production_ok ALTER COLUMN sale_order_line_id DROP NOT NULL")
