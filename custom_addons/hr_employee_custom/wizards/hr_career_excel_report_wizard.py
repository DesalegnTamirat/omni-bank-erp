# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import UserError


class HrCareerExcelReportWizard(models.TransientModel):
    """Excel Report Generation Wizard for Career Aspirations & IDPs."""
    _name = 'hr.career.excel.report.wizard'
    _description = 'Career Path Excel Report Wizard'

    report_type = fields.Selection([
        ('aspiration', 'Career Aspirations Report'),
        ('idp', 'Individual Development Plans (IDP) Report'),
    ], string='Report Type', default='aspiration', required=True)

    date_from = fields.Date(string='Date From')
    date_to = fields.Date(string='Date To')

    aspiration_state = fields.Selection([
        ('all', 'All Statuses'),
        ('draft', 'Draft'),
        ('submitted', 'Submitted / Pending Review'),
        ('approved', 'Approved / Active'),
        ('achieved', 'Achieved'),
        ('cancelled', 'Cancelled'),
    ], string='Aspiration Status', default='all')

    idp_state = fields.Selection([
        ('all', 'All Statuses'),
        ('draft', 'Draft'),
        ('submitted', 'Submitted to Manager'),
        ('ppdd_review', 'Pending Approval'),
        ('active', 'Active / In Progress'),
        ('extension_requested', 'Extension - Manager Review'),
        ('extension_ppdd_review', 'Extension - Pending Approval'),
        ('completed', 'Completed'),
    ], string='IDP Status', default='all')

    department_id = fields.Many2one('hr.department', string='Department')
    employee_id = fields.Many2one('hr.employee', string='Employee')

    def action_export_excel(self):
        self.ensure_one()
        from ..models.hr_career_excel_export import export_aspiration_excel_file, export_idp_excel_file

        domain = []
        if self.report_type == 'aspiration':
            if self.date_from:
                domain.append(('submission_date', '>=', self.date_from))
            if self.date_to:
                domain.append(('submission_date', '<=', self.date_to))
            if self.aspiration_state and self.aspiration_state != 'all':
                if self.aspiration_state == 'submitted':
                    domain.append(('state', 'in', ['submitted', 'manager_review']))
                elif self.aspiration_state == 'cancelled':
                    domain.append(('state', 'in', ['cancelled', 'withdrawn']))
                else:
                    domain.append(('state', '=', self.aspiration_state))
            if self.department_id:
                domain.append(('current_department_id', '=', self.department_id.id))
            if self.employee_id:
                domain.append(('employee_id', '=', self.employee_id.id))
            return export_aspiration_excel_file(self.env, domain=domain)
        else:
            if self.date_from:
                domain.append(('start_date', '>=', self.date_from))
            if self.date_to:
                domain.append(('target_completion_date', '<=', self.date_to))
            if self.idp_state and self.idp_state != 'all':
                domain.append(('state', '=', self.idp_state))
            if self.department_id:
                domain.append(('employee_id.department_id', '=', self.department_id.id))
            if self.employee_id:
                domain.append(('employee_id', '=', self.employee_id.id))
            return export_idp_excel_file(self.env, domain=domain)
