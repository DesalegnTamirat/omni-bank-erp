# -*- coding: utf-8 -*-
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
    _inherit = ['mail.thread', 'mail.activity.mixin']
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
        string='Employee Acknowledged', default=False, tracking=True,
        required=True,
        help='Indicates that the employee has reviewed and acknowledged the career discussion.')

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
        ('confirmed', 'Confirmed & Signed Off'),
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
    employee_feedback = fields.Text(
        string='Employee Feedback / Comments',
        help='Optional feedback or notes added by the employee upon confirming this discussion.')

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

    @api.constrains('employee_acknowledged')
    def _check_employee_acknowledged(self):
        for rec in self:
            if not rec.employee_acknowledged:
                raise ValidationError(_(
                    "The field 'Employee Acknowledged' is mandatory. "
                    "Please ensure the employee has reviewed and acknowledged the career discussion before saving."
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
            if vals.get('name', 'New') == 'New':
                vals['name'] = self.env['ir.sequence'].next_by_code('hr.career.discussion') or 'CDIS'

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
            rec.message_post(body=_("Career Discussion '%s' created in Draft.") % rec.name)
        return records

    def write(self, vals):
        return super(HrCareerDiscussion, self).write(vals)

    # ---------------------------------------------------------
    # WORKFLOW ACTIONS
    # ---------------------------------------------------------

    def action_confirm_and_sign_off(self):
        """Coach / Manager fills the form and confirms & signs off."""
        for rec in self:
            if not rec.is_manager:
                raise UserError(_("Only the conducting Coach/Manager or HR Administrator can confirm and sign off."))
            # Mandatory field validation before sign-off
            missing = []
            if not rec.strengths_discussed:
                missing.append(_("Key Strengths Discussed"))
            if not rec.development_areas:
                missing.append(_("Development Areas & Gaps Identified"))
            if not rec.manager_guidance:
                missing.append(_("Coach Guidance & Recommendations"))
            if not rec.employee_acknowledged:
                missing.append(_("Employee Acknowledged"))
            if missing:
                raise ValidationError(_(
                    "The following required fields must be completed before confirming the career discussion:\n• %s"
                ) % "\n• ".join(missing))

            rec.write({
                'manager_signed_off': True,
                'manager_sign_date': fields.Date.today(),
                'manager_sign_user_id': self.env.user.id,
                'state': 'confirmed',
            })
            rec_sudo = rec.sudo()
            emp = rec_sudo.employee_id
            mgr = rec_sudo.manager_id
            rec.with_context(mail_notify_force_send=False, mail_create_nosubscribe=True).message_post(
                body=_(
                    "<b>Career Discussion Confirmed &amp; Signed Off by Coach/Manager:</b> %(mgr)s on %(date)s.<br/>"
                    "Discussion for employee: <b>%(emp)s</b>"
                ) % {
                    'mgr': (mgr.name if mgr else False) or self.env.user.name,
                    'date': fields.Date.today(),
                    'emp': emp.name if emp else '',
                },
                subtype_xmlid='mail.mt_note',
            )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Discussion Confirmed'),
                'message': _('Career Discussion has been successfully confirmed and signed off.'),
                'type': 'success',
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
            rec.write({
                'manager_signed_off': False,
                'state': 'draft',
            })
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
        """Employee confirms and signs off on the agreed career discussion."""
        for rec in self:
            rec_sudo = rec.sudo()
            emp = rec_sudo.employee_id
            mgr = rec_sudo.manager_id
            if not rec.is_employee:
                raise UserError(_("Only the employee (%s) can confirm and sign off on this career discussion record.") % (emp.name if emp else ''))

            rec.write({
                'employee_signed_off': True,
                'employee_sign_date': fields.Date.today(),
                'state': 'confirmed',
            })
            rec.with_context(mail_notify_force_send=False, mail_create_nosubscribe=True).message_post(
                body=_(
                    "<b>Career Discussion Confirmed by Employee:</b> %(emp)s on %(date)s.<br/>"
                    "Agreed actions and commitments are now officially confirmed."
                ) % {
                    'emp': emp.name if emp else '',
                    'date': fields.Date.today(),
                },
                subtype_xmlid='mail.mt_note',
            )

            # Mark existing employee activity as completed
            activities = rec.activity_ids.filtered(lambda a: a.user_id == self.env.user)
            activities.action_done()

            # Schedule follow-up activity for the manager via sudo() because employees cannot read manager's hr.employee record
            if rec.follow_up_date and mgr and mgr.user_id:
                try:
                    rec_sudo.activity_schedule(
                        'mail.mail_activity_data_todo',
                        date_deadline=rec.follow_up_date,
                        user_id=mgr.user_id.id,
                        summary=_('Career Discussion Follow-Up Review with %s') % (emp.name if emp else ''),
                        note=_(
                            'Follow-up review session scheduled for Career Discussion %s with %s. '
                            'Review progress on agreed development actions.'
                        ) % (rec.name, emp.name if emp else ''),
                    )
                except Exception:
                    pass
        if len(self) == 1:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Confirmed Successfully'),
                    'message': _('Career Discussion has been confirmed and acknowledged.'),
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

    def action_request_revision(self):
        """Employee requests adjustments to the discussion record before signing off."""
        for rec in self:
            emp = rec.sudo().employee_id
            if not rec.is_employee:
                raise UserError(_("Only the employee (%s) can request revisions.") % (emp.name if emp else ''))

            rec.write({
                'manager_signed_off': False,
                'state': 'draft',
            })
            feedback_note = f"<br/><b>Employee Feedback:</b> {rec.employee_feedback}" if rec.employee_feedback else ""
            rec.with_context(mail_notify_force_send=False, mail_create_nosubscribe=True).message_post(
                body=_(
                    "<b>Revision Requested by Employee:</b> %(emp)s returned the discussion to Draft for adjustment.%(feedback)s"
                ) % {
                    'emp': emp.name if emp else '',
                    'feedback': feedback_note,
                },
                subtype_xmlid='mail.mt_note',
            )
        if len(self) == 1:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Revision Requested'),
                    'message': _('Career Discussion has been returned to draft for revision.'),
                    'type': 'warning',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

    def action_mark_followup_completed(self):
        """Manager closes the discussion record after holding the follow-up meeting."""
        for rec in self:
            if not rec.is_manager:
                raise UserError(_("Only the manager or HR administrator can mark follow-up as completed."))
            rec.write({'state': 'completed'})
            rec.with_context(mail_notify_force_send=False, mail_create_nosubscribe=True).message_post(
                body=_("Follow-up review completed. Career Discussion %s is now closed.") % rec.name,
                subtype_xmlid='mail.mt_note',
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
        for act in self.action_line_ids:
            existing = idp.line_ids.filtered(lambda l: l.name == act.name)
            if not existing:
                self.env['hr.career.idp.line'].sudo().create({
                    'idp_id': idp.id,
                    'name': act.name,
                    'activity_type': act.action_type or 'training_program',
                    'target_completion_date': act.target_date,
                    'status': 'pending',
                })
                created_count += 1

        self.with_context(mail_notify_force_send=False, mail_create_nosubscribe=True).message_post(
            body=_("Synced %d agreed development action(s) to Development Plan %s.") % (created_count, idp.name),
            subtype_xmlid='mail.mt_note',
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
        """Cancel the discussion."""
        for rec in self:
            rec.write({'state': 'cancelled'})
            rec.with_context(mail_notify_force_send=False, mail_create_nosubscribe=True).message_post(
                body=_("Career Discussion %s cancelled.") % rec.name,
                subtype_xmlid='mail.mt_note',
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
    def action_export_excel(self, domain=None):
        """Export filtered career discussions to a styled Bunna Bank Excel report."""
        from .hr_career_excel_export import export_discussion_excel_file
        return export_discussion_excel_file(self.env, domain=domain)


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
