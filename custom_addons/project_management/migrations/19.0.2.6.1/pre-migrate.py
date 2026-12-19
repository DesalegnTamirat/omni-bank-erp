# -*- coding: utf-8 -*-


def migrate(cr, version):
    """Ensure updated security record rules apply cleanly on production upgrade."""
    if not version:
        return
    cr.execute("""
        UPDATE ir_model_data
           SET noupdate = FALSE
         WHERE module = 'project_management'
           AND model = 'ir.rule'
    """)
    cr.execute("""
        UPDATE ir_rule
           SET active = FALSE
         WHERE id IN (
             SELECT res_id
               FROM ir_model_data
              WHERE module = 'project_management'
                AND model = 'ir.rule'
                AND name IN (
                    'rule_pm_task_member_write',
                    'rule_pm_task_manager_all',
                    'rule_pm_progress_log_member',
                    'rule_pm_progress_log_manager'
                )
         )
    """)
