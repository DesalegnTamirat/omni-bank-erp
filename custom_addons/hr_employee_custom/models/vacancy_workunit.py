# -*- coding: utf-8 -*-
import logging
from odoo import models, fields, api
from odoo import tools

_logger = logging.getLogger(__name__)


class VacancyWorkunit(models.Model):
    _name = 'vacancy.workunit'
    _auto = False
    _description = 'Vacancy Workunit'

    workunit_id=fields.Integer(string="Workunit Id")
    workunit_name=fields.Char(string="Workunit Name")
    _rec_name = 'workunit_name'
    
    def init(self):
        self._ensure_vacancy_workunit_view(only_if_missing=False)

    def _register_hook(self):
        res = super()._register_hook()
        self._ensure_vacancy_workunit_view(only_if_missing=True)
        return res

    def _ensure_vacancy_workunit_view(self, only_if_missing=False):
        cr = self.env.cr
        if only_if_missing:
            cr.execute("""
                SELECT EXISTS (
                    SELECT 1
                    FROM pg_class c
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = current_schema()
                      AND c.relname = 'vacancy_workunit'
                      AND c.relkind = 'v'
                )
            """)
            if cr.fetchone()[0]:
                return

        cr.execute("SELECT to_regclass('operating_unit') IS NOT NULL")
        if not cr.fetchone()[0]:
            return

        view_sql = """
            CREATE OR REPLACE VIEW vacancy_workunit AS (
                SELECT row_number() OVER () AS id, id AS workunit_id, name AS workunit_name
                FROM operating_unit
            )
        """
        try:
            with cr.savepoint(flush=False):
                cr.execute("SELECT pg_try_advisory_xact_lock(hashtext('hr_emp_custom_vacancy_workunit_view'))")
                if not cr.fetchone()[0]:
                    return
                try:
                    with cr.savepoint(flush=False):
                        cr.execute(view_sql)
                        return
                except Exception as exc:
                    if "lock timeout" in str(exc).lower():
                        raise
                    tools.drop_view_if_exists(cr, 'vacancy_workunit')
                    cr.execute(view_sql)
        except Exception as exc:
            _logger.warning("Skipped recreating view vacancy_workunit due to lock/concurrency: %s", exc)
