# -*- coding: utf-8 -*-
import logging
from odoo import fields, models, tools

_logger = logging.getLogger(__name__)


class OperatingUnitDivision(models.Model):
    _name = 'operating.unit.division'
    _auto = False
    _description = 'Operating Unit Divisions (Coach Positions)'
    _rec_name = 'job_position_id'
    _order = 'operating_unit_id, job_position_id'

    operating_unit_id = fields.Many2one(
        comodel_name='operating.unit',
        string='Work Unit',
        readonly=True,
    )
    job_position_id = fields.Many2one(
        comodel_name='hr.job',
        string='Position',
        readonly=True,
    )
    coach_names = fields.Char(
        string='Coach Employee',
        readonly=True,
    )
    coach_count = fields.Integer(
        string='Coaches',
        readonly=True,
    )
    subordinate_count = fields.Integer(
        string='Assigned Employees',
        readonly=True,
    )

    def init(self):
        self._ensure_division_view(only_if_missing=False)

    def _register_hook(self):
        res = super()._register_hook()
        self._ensure_division_view(only_if_missing=True)
        return res

    def _ensure_division_view(self, only_if_missing=False):
        cr = self.env.cr
        if only_if_missing:
            cr.execute("""
                SELECT EXISTS (
                    SELECT 1
                    FROM pg_class c
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = current_schema()
                      AND c.relname = %s
                      AND c.relkind = 'v'
                )
            """, (self._table,))
            if cr.fetchone()[0]:
                return

        cr.execute("""
            SELECT
                to_regclass('operating_unit') IS NOT NULL
                AND to_regclass('hr_employee_operating_unit_rel') IS NOT NULL
                AND to_regclass('hr_version') IS NOT NULL
                AND EXISTS (
                    SELECT 1 FROM information_schema.columns
                    WHERE table_schema = current_schema()
                      AND table_name = 'hr_employee'
                      AND column_name = 'default_operating_unit_id'
                )
                AND EXISTS (
                    SELECT 1 FROM information_schema.columns
                    WHERE table_schema = current_schema()
                      AND table_name = 'hr_employee'
                      AND column_name = 'job_position'
                )
        """)
        if not cr.fetchone()[0]:
            return

        view_sql = """
            CREATE OR REPLACE VIEW operating_unit_division AS (
                WITH employee_unit AS (
                    SELECT
                        e.id AS emp_id,
                        e.name AS emp_name,
                        e.coach_id AS coach_id,
                        COALESCE(e.job_position, v.job_id) AS job_position_id,
                        e.default_operating_unit_id AS operating_unit_id
                    FROM hr_employee e
                    LEFT JOIN hr_version v ON v.id = e.current_version_id
                    WHERE e.active IS TRUE
                      AND e.default_operating_unit_id IS NOT NULL
                    UNION
                    SELECT
                        e.id AS emp_id,
                        e.name AS emp_name,
                        e.coach_id AS coach_id,
                        COALESCE(e.job_position, v.job_id) AS job_position_id,
                        rel.operating_unit_id AS operating_unit_id
                    FROM hr_employee e
                    LEFT JOIN hr_version v ON v.id = e.current_version_id
                    JOIN hr_employee_operating_unit_rel rel ON rel.hr_employee_id = e.id
                    WHERE e.active IS TRUE
                      AND e.default_operating_unit_id IS NULL
                ),
                coach_links AS (
                    SELECT DISTINCT
                        coach.operating_unit_id,
                        coach.job_position_id,
                        coach.emp_id AS coach_id,
                        coach.emp_name AS coach_name,
                        sub.emp_id AS sub_id
                    FROM employee_unit sub
                    JOIN employee_unit coach
                      ON coach.emp_id = sub.coach_id
                     AND coach.operating_unit_id = sub.operating_unit_id
                    JOIN operating_unit ou
                      ON ou.id = coach.operating_unit_id
                    WHERE sub.emp_id <> coach.emp_id
                      AND coach.job_position_id IS NOT NULL
                      AND (ou.manager_id IS NULL OR coach.emp_id <> ou.manager_id)
                ),
                unique_coaches AS (
                    SELECT DISTINCT
                        cl.operating_unit_id,
                        cl.job_position_id,
                        cl.coach_id,
                        cl.coach_name
                    FROM coach_links cl
                ),
                coach_agg AS (
                    SELECT
                        uc.operating_unit_id,
                        uc.job_position_id,
                        STRING_AGG(uc.coach_name, ', ' ORDER BY uc.coach_name) AS coach_names,
                        COUNT(*) AS coach_count
                    FROM unique_coaches uc
                    GROUP BY uc.operating_unit_id, uc.job_position_id
                ),
                sub_agg AS (
                    SELECT
                        cl.operating_unit_id,
                        cl.job_position_id,
                        COUNT(DISTINCT cl.sub_id) AS subordinate_count
                    FROM coach_links cl
                    GROUP BY cl.operating_unit_id, cl.job_position_id
                )
                SELECT
                    ROW_NUMBER() OVER (ORDER BY ca.operating_unit_id, ca.job_position_id)::integer AS id,
                    ca.operating_unit_id,
                    ca.job_position_id,
                    ca.coach_names,
                    ca.coach_count,
                    sa.subordinate_count
                FROM coach_agg ca
                JOIN sub_agg sa
                  ON sa.operating_unit_id = ca.operating_unit_id
                 AND sa.job_position_id = ca.job_position_id
            )
        """
        try:
            with cr.savepoint(flush=False):
                cr.execute("SELECT pg_try_advisory_xact_lock(hashtext('hr_emp_custom_ou_division_view'))")
                if not cr.fetchone()[0]:
                    return
                try:
                    with cr.savepoint(flush=False):
                        cr.execute(view_sql)
                        return
                except Exception as exc:
                    if "lock timeout" in str(exc).lower():
                        raise
                    tools.drop_view_if_exists(cr, self._table)
                    cr.execute(view_sql)
        except Exception as exc:
            _logger.warning("Skipped recreating view %s due to lock/concurrency: %s", self._table, exc)
