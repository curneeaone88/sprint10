# -*- coding: utf-8 -*-
def migrate(cr, version):
    """Hotprint Code lama di OK (satu Char) dipindah menjadi satu baris di daftar
    Hotprint Code OK. Kolom lama dibiarkan."""
    if not version:
        return
    cr.execute("""SELECT 1 FROM information_schema.columns
                   WHERE table_name='lpj_production_ok' AND column_name='x_hotprint_code'""")
    if not cr.fetchone():
        return
    cr.execute("""
        INSERT INTO lpj_production_ok_hotprint
               (ok_id, sequence, name, create_uid, create_date, write_uid, write_date)
        SELECT ok.id, 10, btrim(ok.x_hotprint_code), 1, now() at time zone 'utc', 1, now() at time zone 'utc'
          FROM lpj_production_ok ok
         WHERE COALESCE(btrim(ok.x_hotprint_code), '') <> ''
           AND NOT EXISTS (SELECT 1 FROM lpj_production_ok_hotprint h WHERE h.ok_id = ok.id)
    """)
