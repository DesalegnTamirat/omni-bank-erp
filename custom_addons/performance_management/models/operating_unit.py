# -*- coding: utf-8 -*-
from odoo import api, fields, models


class OperatingUnit(models.Model):
    _inherit = 'operating.unit'

    work_unit_type = fields.Selection(
        selection_add=[('area_office', 'Area Office')],
        ondelete={'area_office': 'cascade'}
    )

    allowed_directorate_ids = fields.Many2many(
        'operating.unit',
        'operating_unit_district_directorate_rel',
        'district_id',
        'directorate_id',
        string='Cascading Directorates',
        domain="[('work_unit_type', 'in', ['head_office', 'other', 'regional_office'])]",
        help="Directorates/Departments from which this District can cascade Strategic Objectives. "
             "If left empty, the District can cascade from all active Directorates.",
    )

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._sync_performance_objectives()
        records._sync_manager_access_groups()
        return records

    def write(self, vals):
        old_managers = self.mapped('manager_id') if 'manager_id' in vals else self.env['hr.employee']
        res = super().write(vals)
        if 'manager_id' in vals:
            self._sync_performance_objectives(old_managers=old_managers)
        if 'manager_id' in vals or 'active' in vals:
            self._sync_manager_access_groups()
        return res

    def _sync_manager_access_groups(self):
        user_ids = self.filtered('active').mapped('manager_id.user_id').ids
        if user_ids:
            self.env['res.users'].sudo()._sync_operating_unit_manager_groups(user_ids=user_ids)

    def _sync_performance_objectives(self, old_managers=None):
        Objective = self.env['performance.objective'].sudo()
        emp_ids = set()

        for unit in self:
            if unit.manager_id:
                emp_ids.add(unit.manager_id.id)

        if old_managers:
            for old_mgr in old_managers:
                if old_mgr:
                    emp_ids.add(old_mgr.id)

        if emp_ids or self.ids:
            objectives = Objective.search([
                '|', '|',
                ('employee_id', 'in', list(emp_ids)),
                ('coach_id', 'in', list(emp_ids)),
                ('coach_operating_unit_id', 'in', self.ids),
            ])
            for obj in objectives:
                obj._compute_operating_units()
                obj._compute_coach_operating_unit_id()
                obj._compute_coach_id()
                self.env.cr.execute("""
                    UPDATE performance_objective
                    SET employee_operating_unit_id = %s,
                        coach_operating_unit_id = %s,
                        coach_id = %s
                    WHERE id = %s
                """, (
                    obj.employee_operating_unit_id.id or None,
                    obj.coach_operating_unit_id.id or None,
                    obj.coach_id.id or None,
                    obj.id
                ))
            self.env.invalidate_all()


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    @api.model_create_multi
    def create(self, vals_list):
        employees = super().create(vals_list)
        user_ids = employees.mapped('user_id').ids
        if user_ids:
            self.env['res.users'].sudo()._sync_operating_unit_manager_groups(user_ids=user_ids)
        return employees

    def write(self, vals):
        res = super().write(vals)
        if 'user_id' in vals:
            user_ids = self.mapped('user_id').ids
            if user_ids:
                self.env['res.users'].sudo()._sync_operating_unit_manager_groups(user_ids=user_ids)
        return res
