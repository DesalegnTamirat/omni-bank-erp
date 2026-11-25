# -*- coding: utf-8 -*-

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class OfferAcceptanceConfig(models.TransientModel):
    """
    Dedicated Standalone Offer Letter & Acceptance Configuration model.
    Allows HR Officers and Recruitment Managers to configure offer response deadlines
    and automated rejection/escalation rules without navigating to system settings.
    """
    _name = 'offer.acceptance.config'
    _description = 'Offer Letter and Acceptance Configuration'

    # External Recruitment
    external_offer_deadline_days = fields.Integer(
        string="External Offer Response Deadline (Days)",
        default=3,
        help="Number of calendar days an external candidate has to accept or decline the offer."
    )
    external_auto_reject_enabled = fields.Boolean(
        string="Auto-Decline Expired External Offers",
        default=True,
        help="If enabled, external offers that pass the deadline without a response automatically move to Expired / Rejected."
    )

    # Internal Recruitment (Lateral Transfers & Promotions)
    internal_offer_deadline_days = fields.Integer(
        string="Internal Offer Response Deadline (Days)",
        default=5,
        help="Number of calendar days an internal candidate has to accept or decline the promotion or transfer offer."
    )
    internal_auto_reject_enabled = fields.Boolean(
        string="Auto-Decline Expired Internal Offers",
        default=True,
        help="If enabled, internal candidates who do not respond by the deadline automatically move to Rejected."
    )

    # Reserve Pool Policy
    auto_escalate_reserve_pool = fields.Boolean(
        string="Auto-Escalate to Next Reserve Candidate",
        default=True,
        help="If enabled, when an offer is declined or expired, the next top-ranked candidate from the Reserve Pool is automatically promoted."
    )

    # Rejection & Decline Cooling / Waiting Period Policy (12 Months / 1 Year)
    rejection_cooling_enabled = fields.Boolean(
        string="Enforce 1-Year Waiting Period on Offer Rejection / Refusal",
        default=True,
        help="If enabled, any employee who declines or rejects a promotion or transfer offer, or refuses an approved transfer, is restricted from applying or requesting a transfer for the configured waiting period."
    )
    rejection_cooling_months = fields.Integer(
        string="Rejection Waiting Period (Months)",
        default=12,
        help="Number of calendar months an employee must wait before they can apply for internal vacancies or submit transfer request forms after declining or rejecting an offer."
    )

    @api.constrains('external_offer_deadline_days', 'internal_offer_deadline_days', 'rejection_cooling_months')
    def _check_deadline_days(self):
        for rec in self:
            if rec.external_offer_deadline_days < 1:
                raise ValidationError(_("External Offer Deadline must be at least 1 day."))
            if rec.internal_offer_deadline_days < 1:
                raise ValidationError(_("Internal Offer Deadline must be at least 1 day."))
            if rec.rejection_cooling_months < 1:
                raise ValidationError(_("Rejection Waiting Period must be at least 1 month."))

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        ICPSudo = self.env["ir.config_parameter"].sudo()
        res.update({
            'external_offer_deadline_days': int(ICPSudo.get_param('custom_recruitment.external_offer_deadline_days', '3')),
            'external_auto_reject_enabled': ICPSudo.get_param('custom_recruitment.external_auto_reject_enabled', 'True') == 'True',
            'internal_offer_deadline_days': int(ICPSudo.get_param('custom_recruitment.internal_offer_deadline_days', '5')),
            'internal_auto_reject_enabled': ICPSudo.get_param('custom_recruitment.internal_auto_reject_enabled', 'True') == 'True',
            'auto_escalate_reserve_pool': ICPSudo.get_param('custom_recruitment.auto_escalate_reserve_pool', 'True') == 'True',
            'rejection_cooling_enabled': ICPSudo.get_param('custom_recruitment.rejection_cooling_enabled', 'True') == 'True',
            'rejection_cooling_months': int(ICPSudo.get_param('custom_recruitment.rejection_cooling_months',
                                            ICPSudo.get_param('custom_recruitment.transfer_refusal_penalty_months', '12'))),
        })
        return res

    def action_save(self):
        self.ensure_one()
        ICPSudo = self.env["ir.config_parameter"].sudo()
        ICPSudo.set_param('custom_recruitment.external_offer_deadline_days', str(self.external_offer_deadline_days))
        ICPSudo.set_param('custom_recruitment.external_auto_reject_enabled', str(self.external_auto_reject_enabled))
        ICPSudo.set_param('custom_recruitment.internal_offer_deadline_days', str(self.internal_offer_deadline_days))
        ICPSudo.set_param('custom_recruitment.internal_auto_reject_enabled', str(self.internal_auto_reject_enabled))
        ICPSudo.set_param('custom_recruitment.auto_escalate_reserve_pool', str(self.auto_escalate_reserve_pool))
        ICPSudo.set_param('custom_recruitment.rejection_cooling_enabled', str(self.rejection_cooling_enabled))
        ICPSudo.set_param('custom_recruitment.rejection_cooling_months', str(self.rejection_cooling_months))
        ICPSudo.set_param('custom_recruitment.transfer_refusal_penalty_months', str(self.rejection_cooling_months))

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Settings Saved'),
                'message': _('Offer Letter and Acceptance settings updated successfully.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }
