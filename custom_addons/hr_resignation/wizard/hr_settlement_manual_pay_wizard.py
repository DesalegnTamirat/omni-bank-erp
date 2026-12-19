# -*- coding: utf-8 -*-
from odoo import fields, models, _
from odoo.exceptions import ValidationError


class HrSettlementManualPayWizard(models.TransientModel):
    _name = 'hr.settlement.manual.pay.wizard'
    _description = 'Manual Pay and Close Settlement Wizard'

    settlement_id = fields.Many2one('hr.resignation.settlement', string='Settlement', required=True, readonly=True)
    payment_reference = fields.Char(string='Payment Reference')
    justification = fields.Text(string='Justification', required=True)

    def action_confirm_manual_pay(self):
        self.ensure_one()
        if not self.justification or len(self.justification.strip()) < 5:
            raise ValidationError(_('Please provide a valid justification of at least 5 characters.'))
        return self.settlement_id.action_confirm_manual_pay(
            reference=(self.payment_reference or '').strip(),
            reason=self.justification.strip(),
        )
