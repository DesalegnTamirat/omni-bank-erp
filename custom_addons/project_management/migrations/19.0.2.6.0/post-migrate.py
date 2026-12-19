# -*- coding: utf-8 -*-
def migrate(cr, version):
    """Backfill tasks_summary (Reached/Total) for existing Progress Updates."""
    if not version:
        return
    cr.execute("""
        UPDATE pm_project_progress_update u
        SET tasks_summary = CONCAT(
            COALESCE(t.reached_cnt, 0),
            ' / ',
            COALESCE(t.total_cnt, 0),
            ' reached'
        )
        FROM (
            SELECT
                project_id,
                COUNT(*) AS total_cnt,
                COUNT(*) FILTER (WHERE progress_rate >= 100.0 OR state IN ('done', 'completed')) AS reached_cnt
            FROM pm_task
            WHERE active = TRUE
            GROUP BY project_id
        ) t
        WHERE u.project_id = t.project_id
          AND (u.tasks_summary IS NULL OR u.tasks_summary = '');
    """)
