# -*- coding: utf-8 -*-
def migrate(cr, version):
    """Remap legacy risk statuses ('materialized' -> 'open', 'mitigated' -> 'closed') on upgrade."""
    if not version:
        return
    for table in ('pm_project_risk', 'pm_project_update_risk_line'):
        cr.execute(f"""
            UPDATE "{table}"
            SET status = CASE status
                WHEN 'mitigated' THEN 'closed'
                WHEN 'materialized' THEN 'open'
                ELSE status
            END
            WHERE status IN ('mitigated', 'materialized');
        """)
