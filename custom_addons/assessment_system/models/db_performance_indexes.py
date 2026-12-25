# -*- coding: utf-8 -*-
import logging
from psycopg2 import sql
from odoo import models

_logger = logging.getLogger(__name__)


class AssessmentSystemDbIndexes(models.AbstractModel):
    """Database Performance Indexes Manager for Assessment System.

    Ensures foreign keys, status fields, date filters, and multi-column composite
    indexes are automatically created and maintained upon module install/upgrade.
    """
    _name = 'assessment.system.db.indexes'
    _description = 'Assessment System Database Performance Indexes'

    def init(self):
        composite_indexes = [
            ('idx_exam_attempt_sess_state', 'exam_candidate_attempt', ('session_id', 'state')),
            ('idx_cbis_cand_sess_state', 'cbis_interview_candidate', ('session_id', 'state')),
            ('idx_cbis_eval_sess_int', 'cbis_interviewer_evaluation', ('session_id', 'interviewer_user_id')),
            ('idx_interview_final_status', 'interview_final_result', ('result_status',)),
        ]
        self._ensure_module_performance_indexes('assessment_system', composite_indexes)

    def _ensure_module_performance_indexes(self, module_name, composite_indexes=None):
        cr = self.env.cr
        if composite_indexes:
            for iname, tbl, cols in composite_indexes:
                try:
                    with cr.savepoint():
                        col_idents = sql.SQL(", ").join(sql.Identifier(c) for c in cols)
                        cr.execute(
                            sql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} ({});").format(
                                sql.Identifier(iname),
                                sql.Identifier(tbl),
                                col_idents,
                            )
                        )
                except Exception as e:
                    _logger.debug("Composite index %s skipped: %s", iname, e)

        try:
            cr.execute("""
                SELECT replace(im.model, '.', '_') as table_name
                FROM ir_model im
                JOIN ir_model_data imd ON imd.res_id = im.id AND imd.model = 'ir.model'
                WHERE imd.module = %s;
            """, (module_name,))
            tables = [r[0] for r in cr.fetchall()]
            if not tables:
                return

            cr.execute("""
                SELECT table_name 
                FROM information_schema.tables 
                WHERE table_schema = 'public' AND table_type = 'BASE TABLE' AND table_name = ANY(%s);
            """, (tables,))
            valid_tables = [r[0] for r in cr.fetchall()]

            cr.execute("""
                SELECT table_name, column_name, data_type
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = ANY(%s)
                  AND (
                      column_name LIKE '%%_id'
                      OR column_name IN ('job_position', 'job_grade', 'operating_unit', 'employee_id',
                                         'department_id', 'workunit_id', 'candidate_id', 'vacancy_id',
                                         'plan_id', 'exam_id', 'session_id', 'employee_name', 'interviewer_user_id')
                      OR (column_name IN ('state', 'active', 'application_status', 'vacancy_status', 'status', 'stage_id', 'result_status') AND data_type IN ('character varying', 'boolean', 'integer'))
                      OR (column_name IN ('start_date', 'end_date', 'reference_date', 'opening_date', 'last_date_to_apply', 'sent_date', 'effective_date', 'job_history_start_date') AND data_type IN ('date', 'timestamp without time zone'))
                  );
            """, (valid_tables,))
            candidates = cr.fetchall()
            for tbl, col, dtype in candidates:
                short_tbl = tbl[:25]
                short_col = col[:25]
                idx_name = f"idx_{short_tbl}_{short_col}"
                if len(idx_name) > 63:
                    idx_name = idx_name[:63]
                try:
                    with cr.savepoint():
                        cr.execute(
                            sql.SQL("CREATE INDEX IF NOT EXISTS {} ON {} ({});").format(
                                sql.Identifier(idx_name),
                                sql.Identifier(tbl),
                                sql.Identifier(col),
                            )
                        )
                except Exception as e:
                    _logger.debug("Index %s on %s.%s skipped: %s", idx_name, tbl, col, e)
            _logger.info("Performance indexes for module '%s' verified/created.", module_name)
        except Exception as e:
            _logger.error("Failed to generate dynamic indexes for module '%s': %s", module_name, e)
