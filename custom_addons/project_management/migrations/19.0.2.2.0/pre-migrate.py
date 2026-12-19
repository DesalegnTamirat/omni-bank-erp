# -*- coding: utf-8 -*-
def migrate(cr, version):
    """Safely drop legacy res.users FK constraints on owner_id before converting to Reference."""
    if not version:
        return
    for table in ('pm_project_risk', 'pm_project_dependency'):
        cr.execute("""
            SELECT tc.constraint_name
            FROM information_schema.table_constraints tc
            JOIN information_schema.key_column_usage kcu
              ON tc.constraint_name = kcu.constraint_name
             AND tc.table_schema = kcu.table_schema
            WHERE tc.table_schema = 'public'
              AND tc.table_name = %s
              AND tc.constraint_type = 'FOREIGN KEY'
              AND kcu.column_name = 'owner_id';
        """, (table,))
        for (cname,) in cr.fetchall():
            cr.execute(f'ALTER TABLE "{table}" DROP CONSTRAINT IF EXISTS "{cname}";')
        cr.execute(f'UPDATE "{table}" SET owner_id = NULL;')
        cr.execute("""
            SELECT data_type
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = %s AND column_name = 'owner_id';
        """, (table,))
        row = cr.fetchone()
        if row and row[0] != 'character varying':
            cr.execute(f'ALTER TABLE "{table}" ALTER COLUMN owner_id TYPE varchar USING NULL;')
