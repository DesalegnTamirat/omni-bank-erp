# -*- coding: utf-8 -*-
from odoo import fields, models, api, _


class PrintEmployeeReport(models.TransientModel):
    _name = 'print.employee.report'
    _description = 'Print Employee Report Wizard'

    employee_id = fields.Many2one(
        "hr.employee", string='Employee', required=True,
    )
    report_type = fields.Selection([
        ('experience', 'Employee Experience Report'),
    ], string='Report Type', default='experience', required=True, readonly=True)

    def action_print_report(self):
        """Generate the appropriate PDF report."""
        self.ensure_one()
        report = self.env.ref(
            'hr_employee_custom.action_report_employee_experience_letter'
        ).with_context(_exp_letter_entry_point='Print Employee Experience Wizard')
        return report.report_action(self.employee_id)
