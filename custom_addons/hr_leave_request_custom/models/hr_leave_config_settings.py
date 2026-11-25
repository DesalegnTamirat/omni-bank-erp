# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
from datetime import date


class HrLeaveConfigSettings(models.Model):
    _name = 'hr.leave.config.settings'
    _description = 'Leave & Accrual Configuration'
    _rec_name = 'name'

    name = fields.Char(string='Name', default='Leave Configuration', required=True)
    company_id = fields.Many2one('res.company', string='Company', default=lambda self: self.env.company, required=True)

    # =========================================================
    # 1. Accrual Policy Configuration
    # =========================================================
    policy_opening_date = fields.Date(
        string='Policy Opening Date',
        default=fields.Date.from_string('2023-08-31'),
        required=True,
        help='Cutoff date for opening balance load and leaves taken tracking.',
    )
    base_entitlement = fields.Integer(
        string='Base Annual Leave Entitlement',
        default=16,
        required=True,
        help='Base annual leave days for year 0 of service (e.g. 16 days).',
    )
    managerial_cap_years = fields.Integer(
        string='Managerial Carryover Cap (Years)',
        default=3,
        required=True,
        help='Number of years entitlement allowed for carryover cap for Managerial employees (e.g. 3 years).',
    )
    non_managerial_cap_years = fields.Integer(
        string='Non-Managerial Carryover Cap (Years)',
        default=2,
        required=True,
        help='Number of years entitlement allowed for carryover cap for Non-Managerial employees (e.g. 2 years).',
    )
    opening_balance_name = fields.Char(
        string='Opening Balance Record Name',
        default='Opening Balance Load',
        required=True,
        help='Allocation record description used to identify the initial opening balance load.',
    )


    @api.model
    def get_settings(self):
        """Retrieve singleton config record or create it if missing, keeping ir.config_parameter in sync."""
        record = self.search([('company_id', '=', self.env.company.id)], limit=1)
        if not record:
            record = self.search([], limit=1)
        if not record:
            get_param = self.env['ir.config_parameter'].sudo().get_param
            policy_date_str = get_param('hr_leave_request_custom.policy_opening_date', '2023-08-31')
            try:
                policy_date = fields.Date.from_string(policy_date_str) or date(2023, 8, 31)
            except Exception:
                policy_date = date(2023, 8, 31)

            try:
                base_ent = int(get_param('hr_leave_request_custom.base_entitlement', '16'))
            except (ValueError, TypeError):
                base_ent = 16

            try:
                mgr_cap = int(get_param('hr_leave_request_custom.managerial_cap_years', '3'))
            except (ValueError, TypeError):
                mgr_cap = 3

            try:
                non_mgr_cap = int(get_param('hr_leave_request_custom.non_managerial_cap_years', '2'))
            except (ValueError, TypeError):
                non_mgr_cap = 2

            op_name = get_param('hr_leave_request_custom.opening_balance_name', 'Opening Balance Load')

            record = self.create({
                'policy_opening_date': policy_date,
                'base_entitlement': base_ent,
                'managerial_cap_years': mgr_cap,
                'non_managerial_cap_years': non_mgr_cap,
                'opening_balance_name': op_name,
            })
        return record

    @api.model
    def action_open_settings(self):
        """Action for Configuration > Settings menu to open the dedicated singleton configuration form."""
        settings = self.get_settings()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Leave Configuration'),
            'res_model': 'hr.leave.config.settings',
            'res_id': settings.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def write(self, vals):
        res = super(HrLeaveConfigSettings, self).write(vals)
        self._sync_to_config_parameters()
        return res

    @api.model_create_multi
    def create(self, vals_list):
        records = super(HrLeaveConfigSettings, self).create(vals_list)
        records._sync_to_config_parameters()
        return records

    def _sync_to_config_parameters(self):
        """Sync configuration fields with ir.config_parameter for fast system-wide access."""
        set_param = self.env['ir.config_parameter'].sudo().set_param
        for rec in self:
            if rec.policy_opening_date:
                set_param('hr_leave_request_custom.policy_opening_date', fields.Date.to_string(rec.policy_opening_date))
            set_param('hr_leave_request_custom.base_entitlement', str(rec.base_entitlement))
            set_param('hr_leave_request_custom.managerial_cap_years', str(rec.managerial_cap_years))
            set_param('hr_leave_request_custom.non_managerial_cap_years', str(rec.non_managerial_cap_years))
            if rec.opening_balance_name:
                set_param('hr_leave_request_custom.opening_balance_name', rec.opening_balance_name)
