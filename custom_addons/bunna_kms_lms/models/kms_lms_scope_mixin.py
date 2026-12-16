# -*- coding: utf-8 -*-
from odoo import api, models


class KmsLmsScopeMixin(models.AbstractModel):
    """
    Shared cascading Department -> Operating Unit -> Job Position -> Employee
    target-group resolution helper across KMS and LMS models.
    """
    _name = 'kms.lms.scope.mixin'
    _description = 'KMS/LMS Cascading Org Scope Mixin'

    @api.model
    def resolve_cascading_scope_ids(self, dept_ids=None, ou_ids=None, job_ids=None):
        """
        Return tuple (avail_ou_ids, avail_job_ids, avail_emp_ids) cascading cleanly:
        - Operating Units depend on selected Departments (if any)
        - Job Positions depend on selected Operating Units (if any), else selected Departments
        - Employees depend on all selected upper filters (Departments, Operating Units, Job Positions)
        """
        Emp = self.env['hr.employee'].sudo()
        OU = self.env['operating.unit'].sudo()
        Job = self.env['hr.job'].sudo()

        dept_list = dept_ids.ids if dept_ids else []
        ou_list = ou_ids.ids if ou_ids else []
        job_list = job_ids.ids if job_ids else []

        # Fast path: when no upper scope filters are selected (e.g. on "New" click),
        # avoid scanning all active OUs, Jobs, and thousands of Employees.
        if not dept_list and not ou_list and not job_list:
            return [], [], []

        # 1. Operating Units filtered by Departments
        if dept_list:
            ou_set = set(OU.search([
                ('department', 'in', dept_list),
                ('active', '=', True),
            ]).ids)
            if 'parent_unit' in OU._fields:
                ou_set.update(OU.search([
                    ('parent_unit.department', 'in', dept_list),
                    ('active', '=', True),
                ]).ids)
            depts = self.env['hr.department'].sudo().browse(dept_list)
            if 'operating_unit_id' in depts._fields:
                ou_set.update(depts.mapped('operating_unit_id').filtered('active').ids)
            dept_emps = Emp.search([
                ('department_id', 'in', dept_list),
                ('active', '=', True),
            ])
            if 'default_operating_unit_id' in Emp._fields:
                ou_set.update(dept_emps.mapped('default_operating_unit_id').filtered('active').ids)
            if 'operating_unit_ids' in Emp._fields:
                ou_set.update(dept_emps.mapped('operating_unit_ids').filtered('active').ids)
            avail_ou_ids = list(ou_set)
        else:
            avail_ou_ids = OU.search([('active', '=', True)]).ids

        # 2. Job Positions filtered by Operating Units (or Departments if OU empty)
        if ou_list:
            job_set = set()
            if 'operating.unit.job.position' in self.env:
                ou_pos = self.env['operating.unit.job.position'].sudo().search([
                    ('operating_unit_id', 'in', ou_list),
                    ('active', '=', True),
                ])
                job_set.update(ou_pos.mapped('job_position_id').filtered('active').ids)
            emp_domain = [('active', '=', True)]
            if 'operating_unit_ids' in Emp._fields and 'default_operating_unit_id' in Emp._fields:
                emp_domain += ['|', ('default_operating_unit_id', 'in', ou_list), ('operating_unit_ids', 'in', ou_list)]
            elif 'default_operating_unit_id' in Emp._fields:
                emp_domain.append(('default_operating_unit_id', 'in', ou_list))
            emps = Emp.search(emp_domain)
            job_set.update(emps.mapped('job_id').filtered('active').ids)
            if 'job_position' in emps._fields:
                job_set.update(emps.mapped('job_position').filtered('active').ids)
            if 'operating_unit_id' in self.env['hr.department']._fields:
                job_set.update(Job.search([
                    ('department_id.operating_unit_id', 'in', ou_list),
                    ('active', '=', True),
                ]).ids)
            avail_job_ids = list(job_set)
        elif dept_list:
            job_set = set(Job.search([
                ('department_id', 'in', dept_list),
                ('active', '=', True),
            ]).ids)
            dept_emps = Emp.search([('department_id', 'in', dept_list), ('active', '=', True)])
            job_set.update(dept_emps.mapped('job_id').filtered('active').ids)
            if 'job_position' in dept_emps._fields:
                job_set.update(dept_emps.mapped('job_position').filtered('active').ids)
            avail_job_ids = list(job_set)
        else:
            avail_job_ids = Job.search([('active', '=', True)]).ids

        # 3. Employees filtered by Department, Operating Unit, and Job Position
        emp_dom = [('active', '=', True)]
        if dept_list:
            emp_dom.append(('department_id', 'in', dept_list))
        if ou_list:
            if 'operating_unit_ids' in Emp._fields and 'default_operating_unit_id' in Emp._fields:
                emp_dom += ['|', ('default_operating_unit_id', 'in', ou_list), ('operating_unit_ids', 'in', ou_list)]
            elif 'default_operating_unit_id' in Emp._fields:
                emp_dom.append(('default_operating_unit_id', 'in', ou_list))
        if job_list:
            if 'job_position' in Emp._fields:
                emp_dom += ['|', ('job_id', 'in', job_list), ('job_position', 'in', job_list)]
            else:
                emp_dom.append(('job_id', 'in', job_list))
        avail_emp_ids = list(Emp._search(emp_dom))

        return avail_ou_ids, avail_job_ids, avail_emp_ids

    @api.model
    def matches_org_scope(self, emp, dept_ids=None, ou_ids=None, job_ids=None, emp_ids=None):
        """
        Return True if all 4 scope sets are empty, or if employee satisfies
        every populated filter tier (AND across tiers, OR within each tier).
        """
        if not (dept_ids or ou_ids or job_ids or emp_ids):
            return True
        if not emp:
            return False
        if dept_ids and (not emp.department_id or emp.department_id not in dept_ids):
            return False
        if ou_ids:
            emp_ous = set(emp.operating_unit_ids.ids) if 'operating_unit_ids' in emp._fields else set()
            if 'default_operating_unit_id' in emp._fields and emp.default_operating_unit_id:
                emp_ous.add(emp.default_operating_unit_id.id)
            if not emp_ous.intersection(ou_ids.ids):
                return False
        if job_ids:
            emp_jobs = {emp.job_id.id} if emp.job_id else set()
            if 'job_position' in emp._fields and emp.job_position:
                emp_jobs.add(emp.job_position.id)
            if not emp_jobs.intersection(job_ids.ids):
                return False
        if emp_ids and emp not in emp_ids:
            return False
        return True

    @api.model
    def resolve_scope_employees(self, company_id=False, dept_ids=None, ou_ids=None, job_ids=None, emp_ids=None):
        """Return hr.employee recordset matching the given cascading target scope (or active company staff if all empty)."""
        dom = [('active', '=', True)]
        if company_id:
            dom += ['|', ('company_id', '=', company_id), ('company_id', '=', False)]
        emps = self.env['hr.employee'].sudo().search(dom)
        if not (dept_ids or ou_ids or job_ids or emp_ids):
            return emps
        return emps.filtered(lambda e: self.matches_org_scope(e, dept_ids, ou_ids, job_ids, emp_ids))
