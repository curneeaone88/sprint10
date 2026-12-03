# -*- coding: utf-8 -*-
def migrate(cr, version):
    """OK yang sudah ada: Renego Duedate Kirim diisi sama dengan Duedate Kirim."""
    if not version:
        return
    cr.execute("""
        UPDATE lpj_production_ok SET duedate_renego = duedate_kirim
         WHERE duedate_renego IS NULL AND duedate_kirim IS NOT NULL
    """)
