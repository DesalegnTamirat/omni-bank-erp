# -*- coding: utf-8 -*-
from markupsafe import Markup, escape
from odoo import fields, models, api, _
from odoo.exceptions import ValidationError


class HrCareerIdpExtensionWizard(models.TransientModel):
    """
    Employee IDP Completion Date Extension Request Wizard.
    Allows an employee on an active IDP to submit a proposed revised date with justification.
    """
    _name = "hr.career.idp.extension.wizard"
    _description = "Request IDP Completion Date Extension"

    idp_id = fields.Many2one(
        'hr.career.idp', string='Development Plan', required=True, readonly=True
    )
    employee_id = fields.Many2one(
        'hr.employee', related='idp_id.employee_id', string='Employee', readonly=True
    )
    current_completion_date = fields.Date(
        string='Current Completion Date',
        related='idp_id.target_completion_date',
        readonly=True
    )
    proposed_completion_date = fields.Date(
        string='Proposed New Completion Date', required=True
    )
    days_extended = fields.Integer(
        string='Additional Days Requested',
        compute='_compute_days_extended'
    )
    reason = fields.Text(
        string='Extension Justification / Reason',
        required=True,
        help='Please explain why the extension is needed (e.g., operational workload, course availability, medical leave).'
    )

    @api.depends('proposed_completion_date', 'current_completion_date')
    def _compute_days_extended(self):
        for rec in self:
            if rec.proposed_completion_date and rec.current_completion_date:
                delta = (rec.proposed_completion_date - rec.current_completion_date).days
                rec.days_extended = max(0, delta)
            else:
                rec.days_extended = 0

    @api.constrains('proposed_completion_date', 'current_completion_date')
    def _check_dates(self):
        for rec in self:
            if rec.current_completion_date and rec.proposed_completion_date:
                if rec.proposed_completion_date <= rec.current_completion_date:
                    raise ValidationError(_(
                        "The Proposed New Completion Date (%s) must be strictly after the current completion date (%s)."
                    ) % (rec.proposed_completion_date, rec.current_completion_date))

    def action_submit_extension(self):
        self.ensure_one()
        idp = self.idp_id
        if idp.state != 'active':
            raise ValidationError(_(
                "An extension request can only be submitted when the Development Plan is Active / In Progress."
            ))

        idp.sudo().with_context(force_write=True).write({
            'state': 'extension_requested',
            'proposed_completion_date': self.proposed_completion_date,
            'extension_reason': self.reason,
            'extension_request_date': fields.Date.today(),
            'extension_manager_feedback': False,
            'extension_manager_approved_by_id': False,
            'extension_manager_approval_date': False,
            'extension_ppdd_comments': False,
            'extension_ppdd_approved_by_id': False,
            'extension_ppdd_approval_date': False,
        })

        days_added = (self.proposed_completion_date - (idp.target_completion_date or fields.Date.today())).days
        idp_sudo = idp.sudo()
        emp = idp_sudo.employee_id
        emp_name = (emp.name if emp else False) or _('Employee')
        mgr_users = idp._get_idp_approver_users(exclude_actor=True)
        greeting = (idp_sudo.manager_id.name if idp_sudo.manager_id else False) or (
            mgr_users[:1].name if mgr_users else _('Approver')
        )
        idp._notify_idp_event(
            title=_('IDP Extension Requested'),
            notify_users=mgr_users,
            greeting_name=None,
            intro=Markup(
                _('A completion date extension request has been submitted on Individual Development Plan (<b>%s</b>) '
                  'for proposed date <b>%s</b>. Please open it below to approve or decline.')
            ) % (escape(idp.name or ''), escape(str(self.proposed_completion_date))),
            highlight_label=_('Reason:'),
            highlight_text=self.reason,
            highlight_tone='info',
            toast_title=_('IDP Extension Requested'),
            toast_message=_('A completion date extension request has been submitted on IDP (%s).') % idp.name,
            toast_type='info',
        )
        idp._schedule_career_activity(
            mgr_users,
            summary=_('IDP Extension Request: %s') % idp.name,
            note=_('Completion date extension requested on IDP %s to %s (+%d days). Reason: %s') % (
                idp.name, self.proposed_completion_date, days_added, self.reason),
        )

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Extension Request Submitted'),
                'message': _('Your completion date extension request has been submitted to your manager for review.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            }
        }


class HrCareerIdpExtensionRejectWizard(models.TransientModel):
    """
    IDP Completion Date Extension Rejection Wizard.
    Allows a manager or PPDD reviewer to provide formal feedback when declining an extension request.
    """
    _name = "hr.career.idp.extension.reject.wizard"
    _description = "Reject IDP Date Extension"

    idp_id = fields.Many2one(
        'hr.career.idp', string='Development Plan', required=True, readonly=True
    )
    rejection_reason = fields.Text(
        string='Reason for Rejection / Feedback',
        required=True,
        help='Provide guidance on why the extension cannot be granted and next steps.'
    )

    def action_confirm_rejection(self):
        self.ensure_one()
        idp = self.idp_id
        is_admin = self.env.is_superuser() or self.env.user._is_admin() or self.env.user.id in (1, 2)
        current_emp = self.env.user.employee_id
        is_self = bool(
            (idp.employee_id and idp.sudo().employee_id.user_id == self.env.user) or
            (idp.employee_id and current_emp and idp.employee_id.id == current_emp.id)
        )
        if is_self and not is_admin:
            raise ValidationError(_(
                "Maker-Checker Violation: You cannot review or decline your own extension request. "
                "Only your Direct Supervisor / Line Manager or PPDD can review it."
            ))

        is_ppdd = (idp.state == 'extension_ppdd_review')
        role_label = _("PPDD") if is_ppdd else _("Line Manager")
        declined_proposed_date = idp.proposed_completion_date

        idp.sudo().with_context(force_write=True).write({
            'state': 'active',
            'proposed_completion_date': False,
            'extension_reason': False,
            'extension_manager_feedback': False,
            'extension_manager_approved_by_id': False,
            'extension_manager_approval_date': False,
            'extension_ppdd_comments': False,
        })

        idp._complete_career_activities(all_users=True)
        idp_sudo = idp.sudo()
        emp = idp_sudo.employee_id
        emp_user = idp._get_career_employee_user()
        emp_name = (emp.name if emp else False) or _('Employee')
        mgr_users = idp._get_career_manager_users().filtered(lambda u: u != self.env.user) if is_ppdd else self.env['res.users']
        recipients = emp_user | mgr_users
        idp._notify_idp_event(
            title=_('IDP Extension Declined'),
            notify_users=recipients,
            greeting_name=None,
            intro=Markup(
                _('Your completion date extension request on Individual Development Plan (<b>%s</b>) has been declined; '
                  'the existing target date remains active.')
            ) % escape(idp.name or ''),
            highlight_label=_('Feedback:'),
            highlight_text=self.rejection_reason,
            highlight_tone='danger',
            toast_title=_('IDP Extension Declined'),
            toast_message=_('Your completion date extension request on IDP (%s) has been declined.') % idp.name,
            toast_type='warning',
        )
        idp._schedule_career_activity(
            emp_user,
            summary=_('IDP Extension Declined: %s') % idp.name,
            note=_('Extension request on IDP %s was declined. Feedback: %s') % (
                idp.name, self.rejection_reason),
        )
        if is_ppdd and mgr_users:
            idp._schedule_career_activity(
                mgr_users,
                summary=_('IDP Extension Declined by PPDD: %s') % idp.name,
                note=_('PPDD declined the date extension request for %s.\nFeedback: %s') % (
                    emp_name, self.rejection_reason),
            )

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Extension Declined'),
                'message': _('Extension request declined by %s. The plan continues Active with the current target date.') % role_label,
                'type': 'info',
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            }
        }
