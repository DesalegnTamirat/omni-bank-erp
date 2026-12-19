# -*- coding: utf-8 -*-
import logging
from odoo import models

_logger = logging.getLogger(__name__)


class HrEmployeeCustomDbIndexes(models.AbstractModel):
    """Database Performance Indexes Manager for HR Employee Custom.

    Ensures foreign keys, status fields, date filters, and multi-column composite
    indexes are automatically created and maintained upon module install/upgrade.
    """
    _name = 'hr.employee.custom.db.indexes'
    _description = 'HR Employee Custom Database Performance Indexes'

    def init(self):
        return

    def _register_hook(self):
        res = super()._register_hook()
        composite_indexes = [
            ('idx_hr_emp_job_ou_active', 'hr_employee', '(job_position, default_operating_unit_id, active)'),
            ('idx_hr_emp_dept_active', 'hr_employee', '(department_id, active)'),
            ('idx_hr_version_emp_state_ou', 'hr_version', '(employee_id, state, operating_unit_id)'),
            ('idx_ou_job_pos_ou_job_act', 'operating_unit_job_position', '(operating_unit_id, job_position_id, active)'),
            ('idx_supp_role_emp_state', 'supplementary_role', '(employee_name, state)'),
        ]
        try:
            with self.env.cr.savepoint(flush=False):
                self.env.cr.execute("SELECT pg_try_advisory_xact_lock(hashtext('hr_emp_custom_perf_idx'))")
                if self.env.cr.fetchone()[0]:
                    self._ensure_module_performance_indexes('hr_employee_custom', composite_indexes)
        except Exception as e:
            _logger.debug("Performance index hook skipped: %s", e)
        return res

    def _ensure_module_performance_indexes(self, module_name, composite_indexes=None):
        cr = self.env.cr
        candidate_specs = []
        if composite_indexes:
            for iname, tbl, cols in composite_indexes:
                candidate_specs.append((iname, tbl, cols))

        try:
            cr.execute("""
                SELECT replace(im.model, '.', '_') as table_name
                FROM ir_model im
                JOIN ir_model_data imd ON imd.res_id = im.id AND imd.model = 'ir.model'
                WHERE imd.module = %s;
            """, (module_name,))
            tables = [r[0] for r in cr.fetchall()]
            if tables:
                cr.execute("""
                    SELECT table_name
                    FROM information_schema.tables
                    WHERE table_schema = 'public' AND table_type = 'BASE TABLE' AND table_name = ANY(%s);
                """, (tables,))
                valid_tables = [r[0] for r in cr.fetchall()]
                if valid_tables:
                    cr.execute("""
                        SELECT table_name, column_name, data_type
                        FROM information_schema.columns
                        WHERE table_schema = 'public'
                          AND table_name = ANY(%s)
                          AND (
                              column_name LIKE '%%_id'
                              OR column_name IN ('job_position', 'job_grade', 'operating_unit', 'employee_id',
                                                 'department_id', 'workunit_id', 'candidate_id', 'vacancy_id',
                                                 'plan_id', 'exam_id', 'session_id', 'employee_name', 'interviewer_id')
                              OR (column_name IN ('state', 'active', 'application_status', 'vacancy_status', 'status', 'stage_id') AND data_type IN ('character varying', 'boolean', 'integer'))
                              OR (column_name IN ('start_date', 'end_date', 'reference_date', 'opening_date', 'last_date_to_apply', 'sent_date', 'effective_date', 'job_history_start_date') AND data_type IN ('date', 'timestamp without time zone'))
                          );
                    """, (valid_tables,))
                    for tbl, col, _dtype in cr.fetchall():
                        idx_name = f"idx_{tbl[:25]}_{col[:25]}"[:63]
                        candidate_specs.append((idx_name, tbl, f"({col})"))

            if not candidate_specs:
                return

            all_names = list({spec[0] for spec in candidate_specs})
            cr.execute("""
                SELECT indexname
                FROM pg_indexes
                WHERE schemaname = current_schema()
                  AND indexname = ANY(%s);
            """, (all_names,))
            existing_indexes = {r[0] for r in cr.fetchall()}

            created_count = 0
            for idx_name, tbl, cols_expr in candidate_specs:
                if idx_name in existing_indexes:
                    continue
                existing_indexes.add(idx_name)
                try:
                    with cr.savepoint(flush=False):
                        cr.execute("SET LOCAL lock_timeout = '3s';")
                        cr.execute(f"CREATE INDEX IF NOT EXISTS {idx_name} ON {tbl} {cols_expr};")
                        created_count += 1
                except Exception as e:
                    _logger.debug("Index %s on %s%s skipped (lock/error): %s", idx_name, tbl, cols_expr, e)
            _logger.info("Performance indexes for module '%s': %d created, %d total verified.", module_name, created_count, len(all_names))
        except Exception as e:
            _logger.error("Failed to generate dynamic indexes for module '%s': %s", module_name, e)
