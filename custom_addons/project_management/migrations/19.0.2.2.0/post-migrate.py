# -*- coding: utf-8 -*-
def migrate(cr, version):
    """Remap legacy risk status 'closed' to 'mitigated' on upgrade."""
    if not version:
        return
    cr.execute("""
        UPDATE pm_project_risk
        SET status = 'mitigated'
        WHERE status = 'closed';
    """)
    cr.execute("""
        UPDATE pm_project_update_risk_line
        SET status = 'mitigated'
        WHERE status = 'closed';
    """)
