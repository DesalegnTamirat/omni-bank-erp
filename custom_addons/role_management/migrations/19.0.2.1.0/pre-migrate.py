# -*- coding: utf-8 -*-
"""Existing active rules must stay active after the 'state' field is added."""


def migrate(cr, version):
    cr.execute("ALTER TABLE hr_auto_role_rule ADD COLUMN IF NOT EXISTS state varchar")
    cr.execute("""
        UPDATE hr_auto_role_rule
           SET state = CASE WHEN active THEN 'active' ELSE 'draft' END
         WHERE state IS NULL
    """)
