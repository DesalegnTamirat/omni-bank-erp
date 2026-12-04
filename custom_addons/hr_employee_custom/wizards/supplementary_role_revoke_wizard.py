# -*- coding: utf-8 -*-
from odoo import fields, models, api, _
from odoo.exceptions import ValidationError


class SupplementaryRoleRevokeWizard(models.TransientModel):
    _name = "supplementary.role.revoke.wizard"
    _description = "Revoke Acting / Supplementary Role Wizard"

    supplementary_role_id = fields.Many2one(
        "supplementary.role",
        string="Supplementary Role",
        required=True,
        readonly=True,
    )
    employee_id = fields.Many2one(
        "hr.employee",
        string="Employee",
        readonly=True,
    )
    acting_position_id = fields.Many2one(
        "hr.job",
        string="Acting Position",
        readonly=True,
    )
    revoked_date = fields.Date(
        string="Effective Revocation Date",
        required=True,
        default=fields.Date.context_today,
        help="Date from which the acting role, allowances, and benefits are terminated."
    )
    revocation_reason = fields.Text(
        string="Reason for Revocation",
        required=True,
    )

    def action_confirm_revoke(self):
        self.ensure_one()
        if not self.revocation_reason or not self.revocation_reason.strip():
            raise ValidationError(_("Please specify a reason for revoking the acting role."))
        return self.supplementary_role_id.action_revoke_acting_role(
            self.revoked_date,
            self.revocation_reason.strip()
        )
