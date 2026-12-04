# -*- coding: utf-8 -*-
import re
from odoo import api, fields, models, _
from odoo.exceptions import UserError


class PayrollCbsReplaceWizard(models.TransientModel):
    _name = 'payroll.cbs.replace.wizard'
    _description = 'CBS Bulk Account Replace Wizard'

    bulk_id = fields.Many2one(
        'payroll.cbs.bulk',
        string='CBS Bulk Batch',
        required=True,
        readonly=True,
    )
    bulk_code = fields.Char(related='bulk_id.bulk_code', string='Bulk Code', readonly=True)
    period_id = fields.Many2one(related='bulk_id.period_id', string='Payroll Period', readonly=True)
    group_code = fields.Selection(related='bulk_id.group_code', string='Group Code', readonly=True)

    replace_mode = fields.Selection([
        ('bulk', 'Bulk Suspense Replace (Whole Batch — No Input Needed)'),
        ('employees', 'Employee Suspense Replace (Requires Employee IDs)'),
    ], string='Replace API', default='bulk', required=True)

    employee_ids = fields.Many2many(
        'hr.employee',
        string='Select Employees',
        help='Select one or more employees whose accounts should be replaced.',
    )
    employee_id_codes = fields.Char(
        string='Employee IDs (comma-separated)',
        help='Optionally type or paste one or more Employee IDs separated by commas (e.g. 10123, 10456).',
    )

    def _collect_employee_ids(self):
        """Return deduplicated list of employee ID strings from selected employees and/or text input."""
        codes = []
        seen = set()
        for emp in self.employee_ids:
            code = (emp.barcode or emp.identification_id or str(emp.id)).strip()
            if code and code not in seen:
                seen.add(code)
                codes.append(code)
        if self.employee_id_codes:
            for token in re.split(r'[,\s;]+', self.employee_id_codes.strip()):
                tok = token.strip()
                if tok and tok not in seen:
                    seen.add(tok)
                    codes.append(tok)
        return codes

    def action_confirm_replace(self):
        """Execute the selected CBS Suspense Replace API."""
        self.ensure_one()
        if not self.bulk_id:
            raise UserError(_("CBS Bulk Batch reference is missing."))

        if self.replace_mode == 'bulk':
            return self.bulk_id._execute_suspense_replace_bulk()

        employee_id_list = self._collect_employee_ids()
        if not employee_id_list:
            raise UserError(_(
                "Please select at least one employee or enter at least one Employee ID."
            ))
        return self.bulk_id._execute_suspense_replace_employees(employee_id_list)
