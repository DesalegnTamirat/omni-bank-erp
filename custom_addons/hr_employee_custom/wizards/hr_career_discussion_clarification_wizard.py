# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class HrCareerDiscussionClarificationWizard(models.TransientModel):
    _name = 'hr.career.discussion.clarification.wizard'
    _description = 'Career Discussion Clarification / Disagreement Wizard'

    discussion_id = fields.Many2one(
        'hr.career.discussion',
        string='Career Discussion',
        required=True,
        readonly=True,
        default=lambda self: self.env.context.get('default_discussion_id') or self.env.context.get('active_id'),
    )
    employee_id = fields.Many2one(
        'hr.employee',
        string='Employee',
        related='discussion_id.employee_id',
        readonly=True,
    )
    manager_id = fields.Many2one(
        'hr.employee',
        string='Coach / Manager',
        related='discussion_id.manager_id',
        readonly=True,
    )
    discussion_date = fields.Date(
        string='Discussion Date',
        related='discussion_id.discussion_date',
        readonly=True,
    )
    feedback = fields.Text(
        string='Clarification / Disagreement Comments',
        required=True,
        help='Explain which points in the recorded Career Discussion need clarification or why you disagree.',
    )

    def action_submit_clarification(self):
        """Submit employee disagreement/clarification comments and notify manager."""
        self.ensure_one()
        feedback_clean = (self.feedback or '').strip()
        if len(feedback_clean) < 5:
            raise ValidationError(_("Please enter clear comments (at least 5 characters) explaining your concern or requested clarification."))

        self.discussion_id.action_request_clarification(feedback_clean)

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Clarification Requested'),
                'message': _('Your comments have been sent to your Coach/Manager for review.'),
                'type': 'warning',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }
