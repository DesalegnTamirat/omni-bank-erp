# -*- coding: utf-8 -*-
from odoo import models, fields, api, SUPERUSER_ID


class ResUsers(models.Model):
    _inherit = 'res.users'

    privacy_policy_accepted = fields.Boolean(
        string='Privacy Policy Accepted',
        default=False,
        copy=False,
    )
    privacy_policy_accepted_date = fields.Datetime(
        string='Privacy Policy Accepted On',
        copy=False,
    )
    privacy_policy_version = fields.Char(
        string='Accepted Policy Version',
        copy=False,
    )

    @api.model
    def _get_audit_icp_bool(self, key, default=True):
        val = self.env['ir.config_parameter'].sudo().get_param(key, str(default))
        return str(val).strip().lower() not in ('false', '0', 'off', 'no', '')

    def needs_privacy_policy_acceptance(self):
        self.ensure_one()
        if self.id == SUPERUSER_ID or self._is_public() or self.share:
            return False
        if not self._get_audit_icp_bool('audit.privacy_policy_enabled', True):
            return False
        current_ver = (
            self.env['ir.config_parameter'].sudo().get_param('audit.privacy_policy_version', '1.0') or '1.0'
        ).strip()
        return not (
            self.privacy_policy_accepted
            and (self.privacy_policy_version or '').strip() == current_ver
        )

    def needs_profile_validation_confirmation(self):
        self.ensure_one()
        if self.id == SUPERUSER_ID or self._is_public() or self.share:
            return False
        if not self._get_audit_icp_bool('audit.profile_validation_enabled', True):
            return False
        # Enforce ONLY after the user has accepted the current Privacy Policy
        privacy_enabled = self._get_audit_icp_bool('audit.privacy_policy_enabled', True)
        current_ver = (
            self.env['ir.config_parameter'].sudo().get_param('audit.privacy_policy_version', '1.0') or '1.0'
        ).strip()
        if privacy_enabled and not (
            self.privacy_policy_accepted
            and (self.privacy_policy_version or '').strip() == current_ver
        ):
            return False
        if self.needs_privacy_policy_acceptance():
            return False

        if 'hr.employee' not in self.env or 'audit.profile.confirmation' not in self.env:
            return False

        employee = self.env['hr.employee'].sudo().search([
            ('user_id', '=', self.id),
            ('active', '=', True),
        ], limit=1)
        if not employee:
            return False

        Confirmation = self.env['audit.profile.confirmation'].sudo()
        cycle = Confirmation._get_current_cycle()
        rec = Confirmation.search([
            ('employee_id', '=', employee.id),
            ('cycle_number', '=', cycle),
        ], limit=1)
        if not rec:
            return True
        return rec.status == 'pending'
