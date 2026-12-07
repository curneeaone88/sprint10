# -*- coding: utf-8 -*-
"""Pastikan setiap tabel lpj_* punya sequence id (nextval) -- ada DB yang
tabelnya tanpa sequence sehingga create() gagal: relation
"lpj_production_ok_line_id_seq" does not exist."""


def migrate(cr, version):
    cr.execute("""
    DO $$
    DECLARE r record; seq text; mx bigint;
    BEGIN
      FOR r IN
        SELECT c.relname AS t FROM pg_class c
          JOIN pg_namespace n ON n.oid = c.relnamespace
          JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'id' AND NOT a.attisdropped
         WHERE c.relkind = 'r' AND n.nspname = 'public' AND c.relname LIKE 'lpj\\_%'
      LOOP
        seq := r.t || '_id_seq';
        IF NOT EXISTS (SELECT 1 FROM pg_class WHERE relkind = 'S' AND relname = seq) THEN
          EXECUTE format('CREATE SEQUENCE %I', seq);
          EXECUTE format('SELECT COALESCE(MAX(id), 0) + 1 FROM %I', r.t) INTO mx;
          EXECUTE format('SELECT setval(%L, %s, false)', seq, mx);
          EXECUTE format('ALTER TABLE %I ALTER COLUMN id SET DEFAULT nextval(%L)', r.t, seq);
          EXECUTE format('ALTER SEQUENCE %I OWNED BY %I.id', seq, r.t);
        END IF;
      END LOOP;
    END $$;
    """)
