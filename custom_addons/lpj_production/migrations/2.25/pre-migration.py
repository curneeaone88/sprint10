# -*- coding: utf-8 -*-
"""Kolom lpj_production_ok.x_folder_cetak berubah dari teks menjadi tanggal. Isi lama yang berformat
YYYY-MM-DD dipertahankan, selain itu dikosongkan (teks path tidak bisa jadi tanggal)."""


def migrate(cr, version):
    cr.execute("""SELECT data_type FROM information_schema.columns
                   WHERE table_name=%s AND column_name='x_folder_cetak'""", ('lpj_production_ok',))
    row = cr.fetchone()
    if row and row[0] != 'date':
        cr.execute("""ALTER TABLE lpj_production_ok ALTER COLUMN x_folder_cetak TYPE date USING
                      (CASE WHEN x_folder_cetak ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
                            THEN x_folder_cetak::date ELSE NULL END)""")
