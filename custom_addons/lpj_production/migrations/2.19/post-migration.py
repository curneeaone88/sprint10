# -*- coding: utf-8 -*-
"""Diecut / Hotprint Code di OK -> tautkan ke master (dibuat bila belum ada)."""


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        INSERT INTO lpj_diecut_code (name, active, create_uid, create_date, write_uid, write_date)
        SELECT DISTINCT btrim(x_diecut_code), true, 1, now() at time zone 'utc', 1, now() at time zone 'utc'
          FROM lpj_production_ok
         WHERE COALESCE(btrim(x_diecut_code), '') <> ''
           AND btrim(x_diecut_code) NOT IN (SELECT name FROM lpj_diecut_code)
    """)
    cr.execute("""
        UPDATE lpj_production_ok ok SET x_diecut_code_id = d.id
          FROM lpj_diecut_code d
         WHERE d.name = btrim(ok.x_diecut_code) AND ok.x_diecut_code_id IS NULL
    """)
    cr.execute("""
        INSERT INTO lpj_hotprint_code (name, active, create_uid, create_date, write_uid, write_date)
        SELECT DISTINCT btrim(name), true, 1, now() at time zone 'utc', 1, now() at time zone 'utc'
          FROM lpj_production_ok_hotprint
         WHERE COALESCE(btrim(name), '') <> ''
           AND btrim(name) NOT IN (SELECT name FROM lpj_hotprint_code)
    """)
    cr.execute("""
        UPDATE lpj_production_ok_hotprint h SET code_id = c.id
          FROM lpj_hotprint_code c
         WHERE c.name = btrim(h.name) AND h.code_id IS NULL
    """)
