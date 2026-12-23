# -*- coding: utf-8 -*-
from markupsafe import Markup, escape
from odoo import api, fields, models, Command, _
from odoo.exceptions import ValidationError, UserError


class HrCareerDiscussion(models.Model):
    """
    Structured Career Discussion Management (FR-MHT-003).
    Allows managers to record structured career discussions, agreed development
    actions, employee aspirations, and follow-up commitments.
    """
    _name = 'hr.career.discussion'
    _description = 'Career Discussion Record'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'hr.career.notification.mixin']
    _order = 'discussion_date desc, id desc'
    _rec_name = 'display_name'

    name = fields.Char(string='Reference', readonly=True, copy=False, default='New')
    display_name = fields.Char(string='Discussion', compute='_compute_display_name', store=True)

    def _default_employee_id(self):
        return self.env.context.get('default_employee_id') or False

    def _default_manager_id(self):
        mgr_id = self.env.context.get('default_manager_id')
        if mgr_id:
            return mgr_id
        user = self.env.user
        is_admin = (
            user.has_group('hr_employee_custom.group_career_path_admin') or
            user.has_group('hr_employee_custom.group_career_path_officer') or
            user.has_group('hr.group_hr_manager') or
            user.has_group('base.group_system') or
            self.env.is_superuser()
        )
        if is_admin:
            return False
        current_emp = user.employee_id
        return current_emp.id if current_emp else False

    # Core Participants
    employee_id = fields.Many2one(
        'hr.employee', string='Employee', required=True, tracking=True,
        default=_default_employee_id,
        index=True, help='Employee participating in the career discussion.')
    department_id = fields.Many2one(
        'hr.department', string='Department', related='employee_id.department_id',
        store=True, readonly=True)
    job_id = fields.Many2one(
        'hr.job', string='Current Position', related='employee_id.job_id',
        store=True, readonly=True)
    job_grade_id = fields.Many2one(
        'employee.grade', string='Job Grade', compute='_compute_job_grade_id',
        store=True, readonly=True)

    manager_id = fields.Many2one(
        'hr.employee', string='Coach / Manager', required=True, tracking=True,
        default=_default_manager_id,
        help='Line Manager or Coach conducting the discussion.')

    discussion_date = fields.Date(
        string='Discussion Date', required=True, default=fields.Date.context_today,
        tracking=True, index=True)

    employee_acknowledged = fields.Boolean(
        string='Employee Acknowledged', default=False, readonly=True, tracking=True,
        help='Automatically set when the employee reviews and acknowledges the career discussion.')

    discussion_type = fields.Selection([
        ('annual_review', 'Annual Career Review'),
        ('mid_year', 'Mid-Year Career Check-in'),
        ('aspiration_alignment', 'Career Aspiration Alignment'),
        ('readiness_discussion', 'Promotion & Mobility Readiness'),
        ('idp_review', 'Development Plan (IDP) Review'),
        ('ad_hoc', 'Ad-hoc Career Discussion'),
    ], string='Discussion Type', required=True, default='annual_review', tracking=True)

    # Integration with Career Aspiration & IDP
    aspiration_id = fields.Many2one(
        'hr.career.aspiration', string='Linked Aspiration',
        domain="[('employee_id', '=', employee_id)]",
        tracking=True, help='Select active or declared career aspiration for this employee.')
    target_job_id = fields.Many2one(
        'hr.job', string='Target Role (Aspiration)',
        required=False, tracking=True,
        help='Target position the employee aspires to.')
    idp_id = fields.Many2one(
        'hr.career.idp', string='Linked Development Plan (IDP)',
        domain="[('employee_id', '=', employee_id)]",
        tracking=True, help='Select associated Individual Development Plan.')

    # Discussion Content
    employee_aspirations = fields.Text(
        string='Employee Career Interests & Aspirations', required=False,
        help="Record the employee's stated career aspirations, short and long-term career goals.")
    mobility_preferences = fields.Char(
        string='Mobility / Location Preferences',
        help='Preferred work locations, branches, or readiness for relocation.')
    strengths_discussed = fields.Text(
        string='Key Strengths & Accomplishments Discussed', required=True,
        help='Demonstrated strengths, high-performance areas, and positive contributions.')
    development_areas = fields.Text(
        string='Development Areas & Gaps Identified', required=True,
        help='Key development areas, functional skills, or gaps requiring targeted intervention.')
    manager_guidance = fields.Text(
        string='Manager Guidance & Developmental Recommendations', required=True,
        help='Constructive feedback, coaching advice, organizational context, and suggested pathways.')

    # Agreed Action Items (Itemized Plan)
    action_line_ids = fields.One2many(
        'hr.career.discussion.action', 'discussion_id',
        string='Agreed Development Actions')

    # Commitments & Follow-Up
    employee_commitment = fields.Text(
        string='Employee Commitment Statement',
        help='Commitment from employee to dedicate time and energy to achieving agreed actions.')
    manager_commitment = fields.Text(
        string='Manager Support Commitment',
        help='Commitment from manager to provide mentorship, exposure, resources, and coaching.')
    follow_up_date = fields.Date(
        string='Follow-Up Review Date', required=False, tracking=True,
        help='Scheduled date for manager and employee to review progress against agreed actions.')
    follow_up_notes = fields.Text(
        string='Follow-Up Review Notes',
        help='Notes and reflections documented during or after the follow-up meeting.')

    # Sign-Off & Status Workflow
    state = fields.Selection([
        ('draft', 'Draft'),
        ('waiting_employee', 'Pending Employee Acknowledgment'),
        ('disagreed', 'Clarification Requested'),
        ('confirmed', 'Acknowledged & Confirmed'),
    ], string='Status', default='draft', tracking=True, index=True)

    manager_signed_off = fields.Boolean(
        string='Manager Signed Off', default=False, readonly=True, tracking=True)
    manager_sign_date = fields.Date(
        string='Manager Sign-Off Date', readonly=True)
    manager_sign_user_id = fields.Many2one(
        'res.users', string='Signed By (Manager)', readonly=True)

    employee_signed_off = fields.Boolean(
        string='Employee Confirmed & Signed Off', default=False, readonly=True, tracking=True)
    employee_sign_date = fields.Date(
        string='Employee Confirmation Date', readonly=True)
    clarification_request_date = fields.Date(
        string='Clarification Requested Date', readonly=True)
    employee_feedback = fields.Text(
        string='Employee Feedback / Clarification Comments',
        tracking=True,
        help='Comments or clarification concerns provided by the employee when reviewing this discussion.')

    active = fields.Boolean(string='Active', default=True)

    # Computed fields to govern button visibility
    is_manager = fields.Boolean(string='Is Conducting Manager', compute='_compute_user_roles')
    is_employee = fields.Boolean(string='Is Subject Employee', compute='_compute_user_roles')

    allowed_employee_ids = fields.Many2many(
        'hr.employee',
        compute='_compute_allowed_employee_ids',
        string='Allowed Employees for Discussion'
    )

    @api.depends_context('uid', 'is_all_career_discussions')
    def _compute_allowed_employee_ids(self):
        user = self.env.user
        current_emp = user.employee_id
        is_admin = (
            user.has_group('hr_employee_custom.group_career_path_admin') or
            user.has_group('hr_employee_custom.group_career_path_officer') or
            user.has_group('hr.group_hr_manager') or
            user.has_group('base.group_system') or
            self.env.is_superuser()
        )
        if is_admin:
            all_emps = self.env['hr.employee'].sudo().search([('active', '=', True)])
            for rec in self:
                rec.allowed_employee_ids = all_emps
        else:
            if current_emp:
                subs = self.env['hr.employee'].sudo().search([
                    ('active', '=', True),
                    ('id', '!=', current_emp.id),
                    '|', ('coach_id', '=', current_emp.id),
                         ('parent_id', '=', current_emp.id),
                ])
            else:
                subs = self.env['hr.employee'].sudo().browse([])
            for rec in self:
                rec.allowed_employee_ids = subs

    @api.depends('name', 'employee_id', 'discussion_date')
    def _compute_display_name(self):
        for rec in self:
            emp_name = rec.employee_id.name if rec.employee_id else _('Unknown')
            date_str = str(rec.discussion_date) if rec.discussion_date else ''
            ref_str = f"[{rec.name}] " if rec.name and rec.name != 'New' else ''
            rec.display_name = f"{ref_str}{emp_name} - {date_str}"

    @api.depends('employee_id')
    def _compute_job_grade_id(self):
        for rec in self:
            emp = rec.employee_id.sudo() if rec.employee_id else False
            grade = False
            if emp:
                if hasattr(emp, 'job_grade') and emp.job_grade:
                    grade = emp.job_grade
                elif hasattr(emp, 'grade_id') and emp.grade_id:
                    grade = emp.grade_id
            rec.job_grade_id = grade if (grade and getattr(grade, '_name', '') == 'employee.grade') else False

    @api.depends_context('uid')
    @api.depends('employee_id', 'manager_id')
    def _compute_user_roles(self):
        current_user = self.env.user
        current_emp = current_user.employee_id
        is_admin = (
            current_user.has_group('hr_employee_custom.group_career_path_admin') or
            current_user.has_group('hr_employee_custom.group_career_path_officer') or
            current_user.has_group('hr.group_hr_manager') or
            current_user.has_group('base.group_system') or
            self.env.is_superuser()
        )
        for rec in self:
            emp = rec.employee_id.sudo()
            mgr = rec.manager_id.sudo()
            rec.is_employee = bool(
                emp and (
                    emp.user_id == current_user or
                    (current_emp and emp.id == current_emp.id)
                )
            )
            is_mgr = bool(
                (mgr and (mgr.user_id == current_user or (current_emp and mgr.id == current_emp.id))) or
                (emp and emp.parent_id and emp.parent_id.user_id == current_user) or
                (emp and emp.coach_id and emp.coach_id.user_id == current_user) or
                is_admin
            )
            rec.is_manager = is_mgr

    @api.constrains('employee_id', 'manager_id')
    def _check_participants(self):
        for rec in self:
            if rec.employee_id and rec.manager_id and rec.employee_id == rec.manager_id:
                raise ValidationError(_(
                    "Maker-Checker Violation: A manager cannot hold or record a career discussion with themselves. "
                    "Discussions must be conducted between a line manager and their subordinate or coachee."
                ))

    @api.onchange('employee_id')
    def _onchange_employee_id(self):
        if self.employee_id:
            # Auto-suggest reviewing manager
            current_user_emp = self.env.user.employee_id
            emp = self.employee_id.sudo()
            if current_user_emp and (emp.parent_id == current_user_emp or emp.coach_id == current_user_emp):
                self.manager_id = current_user_emp
            elif emp.parent_id:
                self.manager_id = emp.parent_id
            elif emp.coach_id:
                self.manager_id = emp.coach_id

            # Auto-assign active IDP
            idp = self.env['hr.career.idp'].sudo().search([
                ('employee_id', '=', self.employee_id.id),
                ('state', 'in', ['active', 'submitted', 'draft'])
            ], limit=1, order='id desc')
            if idp:
                self.idp_id = idp.id

    @api.model_create_multi
    def create(self, vals_list):
        is_admin = (
            self.env.user.has_group('hr_employee_custom.group_career_path_admin') or
            self.env.user.has_group('hr_employee_custom.group_career_path_officer') or
            self.env.user.has_group('hr.group_hr_manager') or
            self.env.user.has_group('base.group_system') or
            self.env.is_superuser()
        )
        current_emp = self.env.user.employee_id
        for vals in vals_list:
            if not vals.get('name') or vals.get('name') in ('New', '/', 'CDIS'):
                seq_date = vals.get('discussion_date') or fields.Date.context_today(self)
                vals['name'] = self.env['ir.sequence'].sudo().next_by_code(
                    'hr.career.discussion',
                    sequence_date=seq_date,
                ) or '/'

            # Security: If not admin, must be for an employee in your team (direct report or coachee).
            if not is_admin:
                emp_id = vals.get('employee_id')
                if emp_id:
                    target_emp = self.env['hr.employee'].sudo().browse(emp_id)
                    is_coach = bool(target_emp.coach_id and (target_emp.coach_id == current_emp or target_emp.coach_id.user_id == self.env.user))
                    is_line_mgr = bool(target_emp.parent_id and (target_emp.parent_id == current_emp or target_emp.parent_id.user_id == self.env.user))
                    if not (is_coach or is_line_mgr):
                        raise ValidationError(_(
                            "Permission Denied: You can only create Career Discussions for employees in your team (employees you coach or manage)."
                        ))
        records = super(HrCareerDiscussion, self).create(vals_list)
        for rec in records:
            if not rec.name or rec.name in ('New', '/', 'CDIS'):
                disc_date = rec.discussion_date or fields.Date.context_today(rec)
                rec.sudo().with_context(mail_notrack=True).write({
                    'name': f"BB-CDIS-{disc_date.year}-{rec.id:04d}",
                })
            # Do not send notifications while the discussion is in Draft.
            rec.sudo().with_context(
                mail_notify_noemail=True,
                mail_create_nosubscribe=True,
            ).message_post(
                body=_("Career Discussion '%s' created in Draft.") % rec.name,
                message_type='notification',
                subtype_xmlid='mail.mt_note',
            )
        return records

    @api.model
    def _backfill_reference_numbers(self):
        """Assign sequential BB-CDIS-YYYY-XXXX references to legacy unnumbered discussion records."""
        legacy_recs = self.sudo().with_context(active_test=False).search(
            [('name', 'in', ('CDIS', 'New', '/', False, ''))],
            order='id asc',
        )
        for rec in legacy_recs:
            disc_date = rec.discussion_date or fields.Date.context_today(rec)
            seq_val = self.env['ir.sequence'].sudo().next_by_code(
                'hr.career.discussion',
                sequence_date=disc_date,
            )
            if not seq_val or seq_val in ('New', '/', 'CDIS'):
                seq_val = f"BB-CDIS-{disc_date.year}-{rec.id:04d}"
            rec.with_context(mail_notrack=True).write({'name': seq_val})

    def write(self, vals):
        self._check_career_archive_access(vals, _('Career Discussion'))
        return super(HrCareerDiscussion, self).write(vals)

    def unlink(self):
        return self._career_soft_delete_or_unlink(
            _('Career Discussion'),
            lambda recs: super(HrCareerDiscussion, recs.sudo()).unlink(),
        )

    # ---------------------------------------------------------
    # NOTIFICATION & WORKFLOW HELPERS
    # ---------------------------------------------------------

    def _get_manager_notify_users(self):
        """Return unique active res.users records for the conducting manager/coach."""
        return self._get_career_manager_users(include_signer=True)

    def _get_record_url(self):
        """Return the Odoo backend URL opening this Career Discussion record."""
        return self._get_career_record_url()

    def _schedule_participant_activity(self, target_user, summary, note, date_deadline=False):
        """Safely schedule a To-Do activity via sudo() for the Activities menu."""
        self._schedule_career_activity(target_user, summary, note, date_deadline=date_deadline)

    def _complete_user_activities(self, target_user=None):
        """Mark pending activities assigned to target_user on this discussion as done."""
        self._complete_career_activities(target_user=target_user)

    def _post_discussion_message(
        self,
        html_body,
        notify_users=None,
        subject=None,
        toast_title=None,
        toast_message=None,
        toast_type='info',
    ):
        """Log an internal chatter note and notify participants via Discuss DM and live toast."""
        self._send_career_notification(
            html_body,
            notify_users=notify_users,
            button_label=_('Open Career Discussion'),
            toast_title=toast_title,
            toast_message=toast_message,
            toast_type=toast_type,
            subject=subject,
        )

    # ---------------------------------------------------------
    # WORKFLOW ACTIONS
    # ---------------------------------------------------------

    def action_confirm_and_sign_off(self):
        """Coach / Manager fills the form, confirms & signs off, and notifies the employee."""
        missing_user_notice = False
        for rec in self:
            if not rec.is_manager:
                raise UserError(_("Only the conducting Coach/Manager or HR Administrator can confirm and sign off."))
            if rec.state not in ('draft', 'disagreed'):
                raise UserError(_("Only Draft or Clarification Requested discussions can be confirmed and signed off."))

            missing = []
            if not rec.strengths_discussed:
                missing.append(_("Key Strengths Discussed"))
            if not rec.development_areas:
                missing.append(_("Development Areas & Gaps Identified"))
            if not rec.manager_guidance:
                missing.append(_("Coach Guidance & Recommendations"))
            if missing:
                raise ValidationError(_(
                    "The following required fields must be completed before confirming the career discussion:\n• %s"
                ) % "\n• ".join(missing))

            rec.write({
                'manager_signed_off': True,
                'manager_sign_date': fields.Date.today(),
                'manager_sign_user_id': self.env.user.id,
                'employee_acknowledged': False,
                'employee_signed_off': False,
                'employee_sign_date': False,
                'state': 'waiting_employee',
            })
            rec._complete_user_activities(self.env.user)

            rec_sudo = rec.sudo()
            emp = rec_sudo.employee_id
            mgr = rec_sudo.manager_id
            mgr_name = (mgr.name if mgr else False) or self.env.user.name
            emp_user = rec._get_career_employee_user()

            msg_html = rec._build_career_notification_html(
                title=_('Career Discussion Ready for Acknowledgment'),
                greeting_name=None,
                intro=Markup(
                    _('A Career Discussion record (<b>%s</b>) has been signed off and is ready for your review and acknowledgment. '
                      'Please open it below to acknowledge or request clarification.')
                ) % escape(rec.name or ''),
            )

            rec._post_discussion_message(
                msg_html,
                notify_users=emp_user,
                subject=_('Career Discussion Ready for Review (%s)') % rec.name,
                toast_title=_('Career Discussion Ready'),
                toast_message=_('Career Discussion (%s) has been signed off and is ready for your review.') % rec.name,
                toast_type='info',
            )

            if emp_user:
                rec._schedule_participant_activity(
                    emp_user,
                    summary=_('Career Discussion Ready for Acknowledgment (%s)') % rec.name,
                    note=_(
                        'Career Discussion %s (%s) has been signed off by %s for your review and acknowledgment.'
                    ) % (rec.name, rec.discussion_date or '', mgr_name),
                )
            else:
                missing_user_notice = True
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Sent for Employee Acknowledgment'),
                'message': (
                    _('Career Discussion has been signed off. Note: the employee does not have an active Odoo user account to receive notifications.')
                    if missing_user_notice else
                    _('Career Discussion has been signed off and the employee has been notified for acknowledgment.')
                ),
                'type': 'warning' if missing_user_notice else 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_manager_sign_off(self):
        """Alias for backward compatibility."""
        return self.action_confirm_and_sign_off()

    def action_set_to_draft(self):
        """Reopen discussion to allow edits by coach."""
        for rec in self:
            if not rec.is_manager:
                raise UserError(_("Only the conducting Coach/Manager or HR Administrator can reopen this discussion."))
            prev_state = rec.state
            rec.write({
                'manager_signed_off': False,
                'employee_acknowledged': False,
                'employee_signed_off': False,
                'employee_sign_date': False,
                'state': 'draft',
            })
            rec._complete_career_activities(all_users=True)
            if prev_state != 'draft':
                emp_user = rec._get_career_employee_user()
                notify_users = emp_user if (emp_user and emp_user != self.env.user) else self.env['res.users']
                body = rec._build_career_notification_html(
                    title=_('Career Discussion Reopened'),
                    greeting_name=None,
                    intro=Markup(
                        _('Career Discussion (<b>%s</b>) has been reopened for updates. '
                          'You will be notified once it is signed off again.')
                    ) % escape(rec.name or ''),
                )
                rec._post_discussion_message(
                    body,
                    notify_users=notify_users,
                    subject=_('Career Discussion Reopened (%s)') % rec.name,
                    toast_title=_('Career Discussion Reopened'),
                    toast_message=_('Career Discussion (%s) has been reopened for updates.') % rec.name,
                    toast_type='info',
                )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Reopened'),
                'message': _('Career Discussion reopened to Draft for editing.'),
                'type': 'info',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_employee_confirm(self):
        """Employee reviews and clicks Acknowledge to confirm the career discussion."""
        for rec in self:
            rec_sudo = rec.sudo()
            emp = rec_sudo.employee_id
            mgr = rec_sudo.manager_id
            if not rec.is_employee:
                raise UserError(_("Only the employee (%s) can acknowledge this career discussion record.") % (emp.name if emp else ''))
            if rec.state != 'waiting_employee':
                raise UserError(_("This career discussion is not awaiting employee acknowledgment."))

            rec_sudo.write({
                'employee_acknowledged': True,
                'employee_signed_off': True,
                'employee_sign_date': fields.Date.today(),
                'state': 'confirmed',
            })
            rec._complete_user_activities(self.env.user)

            mgr_users = rec._get_manager_notify_users()
            ack_html = rec._build_career_notification_html(
                title=_('Career Discussion Acknowledged'),
                greeting_name=None,
                intro=Markup(
                    _('Career Discussion (<b>%s</b>) has been reviewed and acknowledged. Please open it below for reference.')
                ) % escape(rec.name or ''),
            )

            rec._post_discussion_message(
                ack_html,
                notify_users=mgr_users,
                subject=_('Career Discussion Acknowledged (%s)') % rec.name,
                toast_title=_('Career Discussion Acknowledged'),
                toast_message=_('Career Discussion (%s) has been reviewed and acknowledged.') % rec.name,
                toast_type='success',
            )

            # Notify all linked conducting managers / signers with a follow-up / review activity
            for mgr_user in mgr_users:
                if rec.follow_up_date:
                    rec._schedule_participant_activity(
                        mgr_user,
                        date_deadline=rec.follow_up_date,
                        summary=_('Career Discussion Follow-Up Review (%s)') % rec.name,
                        note=_(
                            'Career Discussion %s has been acknowledged. Follow-up review session scheduled for %s.'
                        ) % (rec.name, rec.follow_up_date),
                    )
                else:
                    rec._schedule_participant_activity(
                        mgr_user,
                        summary=_('Career Discussion Acknowledged (%s)') % rec.name,
                        note=_(
                            'Career Discussion %s has been reviewed and acknowledged on %s.'
                        ) % (rec.name, fields.Date.today()),
                    )
        if len(self) == 1:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Discussion Acknowledged'),
                    'message': _('You have successfully acknowledged your Career Discussion record.'),
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

    def action_open_clarification_wizard(self):
        """Open a wizard popup for the employee to submit clarification/disagreement feedback."""
        self.ensure_one()
        emp = self.sudo().employee_id
        if not self.is_employee:
            raise UserError(_("Only the employee (%s) can request clarification on this career discussion.") % (emp.name if emp else ''))
        if self.state != 'waiting_employee':
            raise UserError(_("Clarification can only be requested when the discussion is awaiting your acknowledgment."))
        return {
            'name': _('Request Clarification / Disagree'),
            'type': 'ir.actions.act_window',
            'res_model': 'hr.career.discussion.clarification.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_discussion_id': self.id,
            },
        }

    def action_request_clarification(self, feedback=None):
        """Employee disagrees or requests clarification with comments, notifying the manager."""
        feedback_clean = (feedback or '').strip()
        for rec in self:
            rec_sudo = rec.sudo()
            emp = rec_sudo.employee_id
            if not rec.is_employee:
                raise UserError(_("Only the employee (%s) can request clarification.") % (emp.name if emp else ''))
            if rec.state != 'waiting_employee':
                raise UserError(_("Clarification can only be requested when the discussion is awaiting your acknowledgment."))

            comment = feedback_clean or (rec.employee_feedback or '').strip()
            if len(comment) < 5:
                raise ValidationError(_("Please provide comments or feedback (at least 5 characters) explaining what needs clarification."))

            rec_sudo.write({
                'employee_acknowledged': False,
                'employee_signed_off': False,
                'employee_sign_date': False,
                'employee_feedback': comment,
                'clarification_request_date': fields.Date.today(),
                'manager_signed_off': False,
                'state': 'disagreed',
            })
            rec._complete_user_activities(self.env.user)

            mgr_users = rec._get_manager_notify_users()

            clar_html = rec._build_career_notification_html(
                title=_('Clarification Requested on Discussion'),
                greeting_name=None,
                intro=Markup(
                    _('Clarification has been requested on Career Discussion (<b>%s</b>). '
                      'Please review the feedback, update if needed, and sign off again.')
                ) % escape(rec.name or ''),
                highlight_label=_('Comments:'),
                highlight_text=comment,
                highlight_tone='warning',
            )

            rec._post_discussion_message(
                clar_html,
                notify_users=mgr_users,
                subject=_('Clarification Requested (%s)') % rec.name,
                toast_title=_('Clarification Requested'),
                toast_message=_('Clarification has been requested on Career Discussion (%s).') % rec.name,
                toast_type='warning',
            )
            for mgr_user in mgr_users:
                rec._schedule_participant_activity(
                    mgr_user,
                    summary=_('Career Discussion Clarification Requested (%s)') % rec.name,
                    note=_('Clarification requested on Career Discussion %s.\n\nComments: %s') % (
                        rec.name, comment),
                )

    def action_request_revision(self):
        """Backward-compatible wrapper: opens clarification wizard or submits feedback."""
        self.ensure_one()
        if (self.employee_feedback or '').strip() and len((self.employee_feedback or '').strip()) >= 5:
            self.action_request_clarification(self.employee_feedback)
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Clarification Requested'),
                    'message': _('Your clarification comments have been sent to your Coach/Manager.'),
                    'type': 'warning',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }
        return self.action_open_clarification_wizard()

    def action_mark_followup_completed(self):
        """Manager closes the discussion record after holding the follow-up meeting."""
        for rec in self:
            if not rec.is_manager:
                raise UserError(_("Only the manager or HR administrator can mark follow-up as completed."))
            if rec.state != 'confirmed':
                rec.write({'state': 'confirmed'})
            rec._complete_career_activities(all_users=True)
            emp_user = rec._get_career_employee_user()
            followup_text = (rec.follow_up_notes or '').strip()
            notify_users = emp_user if (emp_user and emp_user != self.env.user) else self.env['res.users']
            body = rec._build_career_notification_html(
                title=_('Career Discussion Follow-Up Completed'),
                greeting_name=None,
                intro=Markup(
                    _('The follow-up review for Career Discussion (<b>%s</b>) has been completed.')
                ) % escape(rec.name or ''),
                highlight_label=_('Follow-Up Notes:') if followup_text else None,
                highlight_text=followup_text[:200] if followup_text else None,
                highlight_tone='success',
            )
            rec._post_discussion_message(
                body,
                notify_users=notify_users,
                subject=_('Follow-Up Completed (%s)') % rec.name,
                toast_title=_('Follow-Up Completed'),
                toast_message=_('The follow-up review for Career Discussion (%s) has been completed.') % rec.name,
                toast_type='success',
            )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Follow-up Completed'),
                'message': _('Career Discussion has been marked as completed.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_sync_to_idp(self):
        """Pushes agreed development action items directly into the employee's IDP."""
        self.ensure_one()
        if not self.action_line_ids:
            raise UserError(_("There are no agreed development actions in this discussion to sync."))

        # Find or create IDP
        idp = self.idp_id
        if not idp:
            idp = self.env['hr.career.idp'].sudo().search([
                ('employee_id', '=', self.employee_id.id),
                ('state', 'in', ['draft', 'submitted', 'active'])
            ], limit=1, order='id desc')

        if not idp:
            emp_sudo = self.sudo().employee_id
            idp = self.env['hr.career.idp'].sudo().create({
                'employee_id': emp_sudo.id,
                'aspiration_id': self.aspiration_id.id if self.aspiration_id else False,
                'target_job_id': emp_sudo.job_id.id if emp_sudo.job_id else False,
                'state': 'draft',
            })
            self.idp_id = idp.id

        created_count = 0
        synced_names = []
        for act in self.action_line_ids:
            existing = idp.line_ids.filtered(lambda l: l.name == act.name)
            if not existing:
                self.env['hr.career.idp.line'].with_context(skip_resource_required_check=True).sudo().create({
                    'idp_id': idp.id,
                    'name': act.name,
                    'activity_type': act.action_type or 'training_program',
                    'target_date': act.target_date,
                    'status': 'pending',
                })
                created_count += 1
                if act.name:
                    synced_names.append(act.name)

        emp_user = self._get_career_employee_user()
        notify_users = emp_user if (emp_user and emp_user != self.env.user) else self.env['res.users']
        body = self._build_career_notification_html(
            title=_('Discussion Actions Synced to IDP'),
            greeting_name=None,
            intro=Markup(
                _('Agreed actions from Career Discussion (<b>%s</b>) have been synced to Individual Development Plan (<b>%s</b>).')
            ) % (escape(self.name or ''), escape(idp.name or '')),
        )
        self._post_discussion_message(
            body,
            notify_users=notify_users,
            subject=_('Discussion Actions Synced to IDP (%s)') % self.name,
            toast_title=_('IDP Updated from Discussion'),
            toast_message=_('Agreed actions from Career Discussion (%(ref)s) were added to IDP (%(idp)s).') % {
                'ref': self.name, 'idp': idp.name,
            },
            toast_type='info',
        )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('IDP Synced Successfully'),
                'message': _('%d action items added to Development Plan %s.') % (created_count, idp.name),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_cancel(self):
        """Cancel/archive the discussion."""
        for rec in self:
            prev_state = rec.state
            rec.write({'active': False, 'state': 'draft'})
            rec._complete_career_activities(all_users=True)
            # Do not send notifications when cancelling a record that was only in Draft.
            if prev_state == 'draft':
                continue
            emp_user = rec._get_career_employee_user()
            mgr_users = rec._get_manager_notify_users().filtered(lambda u: u != self.env.user)
            recipients = mgr_users
            if emp_user and emp_user != self.env.user:
                recipients |= emp_user
            body = rec._build_career_notification_html(
                title=_('Career Discussion Cancelled'),
                greeting_name=None,
                intro=Markup(
                    _('Career Discussion (<b>%s</b>) has been cancelled.')
                ) % escape(rec.name or ''),
            )
            rec._post_discussion_message(
                body,
                notify_users=recipients,
                subject=_('Career Discussion Cancelled (%s)') % rec.name,
                toast_title=_('Career Discussion Cancelled'),
                toast_message=_('Career Discussion (%s) has been cancelled.') % rec.name,
                toast_type='warning',
            )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Cancelled'),
                'message': _('Career Discussion has been cancelled.'),
                'type': 'warning',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    @api.model
    def action_export_excel(self, domain=None, include_summary=None):
        """Export filtered career discussions to a styled Bunna Bank Excel report."""
        from .hr_career_excel_export import export_discussion_excel_file
        return export_discussion_excel_file(self.env, domain=domain, include_summary=include_summary)


class HrCareerDiscussionAction(models.Model):
    """
    Agreed Action Line for Career Discussion (FR-MHT-003).
    """
    _name = 'hr.career.discussion.action'
    _description = 'Agreed Career Discussion Action'
    _order = 'target_date, id'

    discussion_id = fields.Many2one(
        'hr.career.discussion', string='Career Discussion',
        required=True, ondelete='cascade', index=True)
    name = fields.Char(string='Agreed Action Item / Milestone', required=True)
    action_type = fields.Selection([
        ('training_program', 'Formal Training Program'),
        ('mentoring', 'Mentoring / Coaching'),
        ('job_rotation', 'Job Rotation / Shadowing'),
        ('stretch_assignment', 'Special Project / Stretch Assignment'),
        ('certification', 'Professional Certification'),
        ('learning_activity', 'General Learning Activity'),
    ], string='Development Method', required=True, default='training_program')
    responsible_party = fields.Selection([
        ('employee', 'Employee'),
        ('manager', 'Manager'),
        ('hr', 'HR / Learning Directorate'),
    ], string='Responsible', required=True, default='employee')
    target_date = fields.Date(string='Target Completion Date')
    status = fields.Selection([
        ('pending', 'Pending'),
        ('in_progress', 'In Progress'),
        ('completed', 'Completed'),
        ('deferred', 'Deferred'),
    ], string='Status', default='pending', required=True)
    notes = fields.Char(string='Remarks / Outcome')
