# -*- coding: utf-8 -*-
"""Plate Code di OK: Many2one lama -> baris one2many."""


def migrate(cr, version):
    if not version:
        return
    cr.execute("""SELECT 1 FROM information_schema.columns
                   WHERE table_name='lpj_production_ok' AND column_name='x_plate_code_id'""")
    if not cr.fetchone():
        return
    cr.execute("""
        INSERT INTO lpj_production_ok_plate (ok_id, sequence, code_id, name, create_uid, create_date, write_uid, write_date)
        SELECT ok.id, 10, ok.x_plate_code_id, c.name, 1, now() at time zone 'utc', 1, now() at time zone 'utc'
          FROM lpj_production_ok ok JOIN lpj_hotprint_plate_code c ON c.id = ok.x_plate_code_id
         WHERE ok.x_plate_code_id IS NOT NULL
           AND NOT EXISTS (SELECT 1 FROM lpj_production_ok_plate x WHERE x.ok_id = ok.id)
    """)
