# -*- coding: utf-8 -*-
from odoo import fields, models, _
from odoo.exceptions import ValidationError


class HrSettlementAuditConfirmWizard(models.TransientModel):
    _name = 'hr.settlement.audit.confirm.wizard'
    _description = 'Auditor Confirmation & Manual Payment Recommendation Wizard'

    settlement_id = fields.Many2one('hr.resignation.settlement', string='Settlement', required=True, readonly=True)
    recommend_manual_payment = fields.Boolean(string='Recommend Manual Payment', default=False)
    manual_payment_reason = fields.Text(string='Reason for Manual Payment')

    def action_confirm(self):
        self.ensure_one()
        reason = (self.manual_payment_reason or '').strip()
        if self.recommend_manual_payment and len(reason) < 5:
            raise ValidationError(_('Please provide a valid reason (at least 5 characters) when recommending Manual Payment.'))
        return self.settlement_id.with_context(
            audit_manual_payment=self.recommend_manual_payment,
            audit_manual_reason=reason,
        ).action_audit_confirm()
