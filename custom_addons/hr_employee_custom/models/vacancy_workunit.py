# -*- coding: utf-8 -*-

from odoo import models, fields,api
from odoo import tools


class VacancyWorkunit(models.Model):
    _name = 'vacancy.workunit'
    _auto = False
    _description = 'Vacancy Workunit'

    workunit_id=fields.Integer(string="Workunit Id")
    workunit_name=fields.Char(string="Workunit Name")
    _rec_name = 'workunit_name'
    
    def init(self):
        self._ensure_vacancy_workunit_view()

    def _register_hook(self):
        res = super()._register_hook()
        self._ensure_vacancy_workunit_view()
        return res

    def _ensure_vacancy_workunit_view(self):
        cr = self.env.cr
        cr.execute("SELECT to_regclass('operating_unit') IS NOT NULL")
        if not cr.fetchone()[0]:
            return
        tools.drop_view_if_exists(cr, 'vacancy_workunit')
        cr.execute("""
            CREATE OR REPLACE VIEW vacancy_workunit AS (
                SELECT row_number() OVER () AS id, id AS workunit_id, name AS workunit_name
                FROM operating_unit
            )
        """)
