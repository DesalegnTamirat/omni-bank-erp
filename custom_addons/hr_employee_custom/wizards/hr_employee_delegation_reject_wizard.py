# -*- coding: utf-8 -*-
from odoo import models, fields, _
from odoo.exceptions import UserError


class HrEmployeeDelegationRejectWizard(models.TransientModel):
    _name = 'hr.employee.delegation.reject.wizard'
    _description = 'Delegation Rejection Wizard'

    delegation_id = fields.Many2one(
        'hr.employee.delegation',
        string="Delegation Request",
        required=True,
        readonly=True,
        default=lambda self: self.env.context.get('active_id'),
    )
    delegator_id = fields.Many2one(
        'hr.employee',
        string="Manager / Delegator",
        related='delegation_id.employee_id',
        readonly=True,
    )
    delegate_id = fields.Many2one(
        'hr.employee',
        string="Delegated Staff / Delegate",
        related='delegation_id.delegate_id',
        readonly=True,
    )
    start_date = fields.Date(
        string="Start Date",
        related='delegation_id.start_date',
        readonly=True,
    )
    end_date = fields.Date(
        string="End Date",
        related='delegation_id.end_date',
        readonly=True,
    )
    reason = fields.Text(
        string="Rejection Reason",
        required=True,
    )

    def action_confirm_reject(self):
        self.ensure_one()
        delegation = self.delegation_id
        if not delegation:
            raise UserError(_("No delegation record found to reject."))

        delegation.action_coach_reject(reason=self.reason)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _("Delegation Rejected"),
                'message': _("Delegation request %s has been rejected.") % delegation.name,
                'type': 'warning',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }
