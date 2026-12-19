# -*- coding: utf-8 -*-
def migrate(cr, version):
    """Remap legacy milestone delay_status ('overdue' -> 'delayed', 'pending' -> 'in_schedule') on upgrade."""
    if not version:
        return
    cr.execute("""
        UPDATE pm_project_update_milestone_line
        SET delay_status = CASE delay_status
            WHEN 'overdue' THEN 'delayed'
            WHEN 'pending' THEN 'in_schedule'
            ELSE delay_status
        END
        WHERE delay_status IN ('overdue', 'pending');
    """)
