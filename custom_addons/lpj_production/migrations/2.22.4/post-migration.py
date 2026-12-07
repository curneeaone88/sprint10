# -*- coding: utf-8 -*-
"""Pecahan Proses yang sudah terlanjur dibuat (kategori proses sama muncul
lebih dari satu kali di satu OK) -> tautkan ke baris induknya (yang paling
awal), supaya jalan paralel tanpa bergantung nomor Urutan."""


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        UPDATE lpj_production_ok_line l SET split_root_id = r.id
          FROM (
            SELECT DISTINCT ON (ok_id, workcenter_group_id) id, ok_id, workcenter_group_id
              FROM lpj_production_ok_line
             ORDER BY ok_id, workcenter_group_id, sequence, id
          ) r
         WHERE l.ok_id = r.ok_id AND l.workcenter_group_id = r.workcenter_group_id
           AND l.id <> r.id AND l.split_root_id IS NULL
    """)
