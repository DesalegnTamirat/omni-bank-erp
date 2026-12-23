# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError, UserError

from .eds_action_notification import clear_action_activities, notify_action
from .eds_employee_projection import safe_employee_web_read


class EdsWorkplaceAssignment(models.Model):
    """Workplace learning assignment.

    Supports straightforward assignment of a Buddy, Mentor, Coach, or OJT guide
    to an employee without heavy task micromanagement.
    """
    _name = 'eds.workplace.assignment'
    _description = 'Workplace Learning Assignment (Buddy / Mentoring / Coaching)'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'
    _rec_name = 'name'

    def web_read(self, specification):
        return safe_employee_web_read(
            self, specification, super().web_read,
            ('employee_id', 'mentor_id'))

    name = fields.Char(string='Reference', required=True, readonly=True, copy=False,
                       default=lambda self: _('New'))
    program_type = fields.Selection([
        ('buddy', 'Buddy Support'),
        ('ojt', 'On-the-Job Training (OJT)'),
        ('coaching', 'Coaching Program'),
        ('mentoring', 'Mentoring Program'),
        ('induction', 'Induction Guide'),
    ], string='Program Type', default='buddy', required=True, tracking=True)
    employee_id = fields.Many2one(
        'hr.employee', string='Participant / Protégé', required=True, tracking=True)
    mentor_id = fields.Many2one(
        'hr.employee', string='Assigned Buddy / Mentor / Coach', required=True, tracking=True)
    department_id = fields.Many2one(
        'hr.department', string='Department', related='employee_id.department_id',
        store=True, readonly=True)
    job_id = fields.Many2one(
        'hr.job', string='Job Position', related='employee_id.job_id',
        store=True, readonly=True)
    start_date = fields.Date(
        string='Start Date', default=fields.Date.context_today, required=True, tracking=True)
    end_date = fields.Date(string='Target End Date', tracking=True)
    focus_areas = fields.Char(string='Competencies / Focus Areas')
    notes = fields.Text(string='Assignment Objectives & Guidance Notes')
    decision_remark = fields.Text(string='Decision / Rejection / Cancellation Reason', tracking=True)
    supervisor_id = fields.Many2one(
        'hr.employee', string='Employee Supervisor',
        related='employee_id.parent_id', store=True, readonly=True)
    can_assignee_decide = fields.Boolean(compute='_compute_can_assignee_decide')
    can_complete = fields.Boolean(compute='_compute_can_complete')
    state = fields.Selection([
        ('draft', 'Draft'),
        ('pending_acceptance', 'Pending Assignee Acceptance'),
        ('active', 'Active'),
        ('completed', 'Completed'),
        ('rejected', 'Rejected'),
        ('cancelled', 'Cancelled'),
    ], string='Status', default='draft', required=True, tracking=True)
    company_id = fields.Many2one(
        'res.company', string='Company', default=lambda self: self.env.company)
    currency_id = fields.Many2one(
        'res.currency', related='company_id.currency_id', readonly=True)

    # WLC-02 / WLC-03: OJT Checklist & Progress
    checklist_item_ids = fields.One2many(
        'eds.workplace.checklist.item', 'assignment_id', string='OJT / Learning Checklist')
    checklist_progress = fields.Float(
        string='Checklist Progress (%)', compute='_compute_learning_metrics')

    # WLC-04 / WLC-05 / WLC-06: Coaching & Mentoring Sessions & Confidentiality
    session_ids = fields.One2many(
        'eds.workplace.session', 'assignment_id', string='Coaching / Mentoring Sessions')
    session_count = fields.Integer(string='Total Sessions', compute='_compute_learning_metrics')
    completed_session_count = fields.Integer(string='Completed Sessions', compute='_compute_learning_metrics')
    total_hours = fields.Float(string='Total Session Hours', compute='_compute_learning_metrics')
    min_required_sessions = fields.Integer(
        string='Minimum Required Sessions', default=0,
        help='If > 0, completion requires at least this many completed sessions and outcome feedback.')
    share_notes_with_manager = fields.Boolean(
        string='Participant Consented to Share Session Notes with Manager', default=False)
    outcome_feedback = fields.Text(string='Completion Outcome & Feedback')

    # WLC-08 / WLC-09: External Coach & IDP Linkage
    is_external_coach = fields.Boolean(string='External Coach / Mentor', default=False)
    external_coach_name = fields.Char(string='External Coach / Provider Name')
    external_contract_ref = fields.Char(string='External Contract Reference')
    external_cost = fields.Monetary(string='External Coaching Cost', currency_field='currency_id')
    idp_id = fields.Many2one('eds.idp', string='Linked IDP', tracking=True)
    trigger_event = fields.Selection([
        ('manual', 'Manual Assignment'),
        ('new_hire', 'New Hire'),
        ('transfer', 'Transfer'),
        ('promotion', 'Promotion'),
        ('reassignment', 'Reassignment'),
        ('idp_pms', 'IDP / PMS / Succession'),
    ], string='Trigger Source', default='manual', tracking=True)

    @api.depends('checklist_item_ids.is_completed', 'session_ids.status', 'session_ids.duration_hours')
    def _compute_learning_metrics(self):
        for rec in self:
            total_items = len(rec.checklist_item_ids)
            done_items = len(rec.checklist_item_ids.filtered('is_completed'))
            rec.checklist_progress = round((done_items / float(total_items)) * 100.0, 1) if total_items else 0.0
            rec.session_count = len(rec.session_ids)
            completed = rec.session_ids.filtered(lambda s: s.status == 'completed')
            rec.completed_session_count = len(completed)
            rec.total_hours = round(sum(completed.mapped('duration_hours')), 2)

    @api.depends('state', 'mentor_id.user_id')
    @api.depends_context('uid')
    def _compute_can_assignee_decide(self):
        for rec in self:
            assignee_user = rec.mentor_id.sudo().user_id
            rec.can_assignee_decide = bool(
                rec.state == 'pending_acceptance'
                and (self.env.su or (assignee_user and assignee_user == self.env.user))
            )

    @api.depends('state', 'supervisor_id.user_id', 'employee_id.parent_id.user_id')
    @api.depends_context('uid')
    def _compute_can_complete(self):
        for rec in self:
            sup_user = rec.supervisor_id.sudo().user_id or rec.employee_id.sudo().parent_id.user_id
            rec.can_complete = bool(
                rec.state == 'active'
                and (self.env.su or (sup_user and sup_user == self.env.user))
            )

    @api.constrains('employee_id', 'mentor_id')
    def _check_mentor_not_self(self):
        for rec in self:
            if rec.employee_id and rec.mentor_id and rec.employee_id.id == rec.mentor_id.id:
                raise ValidationError(_("An employee cannot be assigned as their own buddy/mentor!"))

    @api.constrains('start_date', 'end_date')
    def _check_dates(self):
        for rec in self:
            if rec.end_date and rec.end_date < rec.start_date:
                raise ValidationError(_('The assignment end date cannot precede its start date.'))

    def _require_assignment_actor(self):
        self.ensure_one()
        self._require_group('group_eds_officer')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not self.env.su:
                if vals.get('state', 'draft') != 'draft':
                    raise AccessError(_('Workplace assignments must start as drafts.'))
                if not self.env.user.has_group('employee_development_system.group_eds_officer'):
                    raise AccessError(_('Only Officer, Team Leader, Director, Chief, or Admin may create this assignment.'))
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].sudo().next_by_code(
                    'eds.workplace.assignment') or _('New')
        records = super().create(vals_list)
        self.env['eds.hr.compat'].ensure_line_manager_role(
            records.mapped('mentor_id') | records.mapped('employee_id.parent_id')
        )
        return records

    def write(self, vals):
        if not self.env.su:
            if 'state' in vals:
                raise AccessError(_('Use workplace assignment workflow actions to change status.'))
            fixed = {'employee_id', 'mentor_id', 'program_type', 'company_id', 'start_date'}
            if fixed & vals.keys() and any(rec.state != 'draft' for rec in self):
                raise UserError(_('Assignees and program details cannot change after submission.'))
            if any(rec.state in ('completed', 'cancelled', 'rejected') for rec in self) and (
                    fixed | {'end_date', 'focus_areas', 'notes'}) & vals.keys():
                raise UserError(_('A closed or rejected workplace assignment cannot be edited.'))
        res = super().write(vals)
        if {'mentor_id', 'employee_id'} & vals.keys():
            self.env['eds.hr.compat'].ensure_line_manager_role(
                self.mapped('mentor_id') | self.mapped('employee_id.parent_id')
            )
        return res

    def _workflow_write(self, vals):
        return super(EdsWorkplaceAssignment, self).write(vals)

    def _require_group(self, group_xml_id):
        if not (self.env.su or self.env.user.has_group('employee_development_system.' + group_xml_id)
                or self.env.user.has_group('employee_development_system.group_eds_admin')):
            raise UserError(_('You do not have the required authority for this step.'))

    def action_submit_assigned(self):
        for rec in self:
            rec._require_assignment_actor()
            if rec.state != 'draft':
                raise UserError(_("Only draft assignments can be assigned and sent for acceptance."))
            assignee = rec.mentor_id.sudo()
            if assignee:
                self.env['eds.hr.compat'].ensure_line_manager_role(assignee)
            assignee_user = assignee.user_id if assignee else self.env['res.users']
            if not assignee_user or not assignee_user.active:
                raise ValidationError(_(
                    'The assigned Buddy / Mentor / Coach (%s) needs an active Odoo user account.'
                ) % (assignee.name if assignee else _('Unknown')))
            rec._workflow_write({'state': 'pending_acceptance'})
            rec.message_post(body=_(
                "Workplace learning assignment '%s' assigned to %s and sent for acceptance."
            ) % (rec.name, assignee.name))
            notify_action(
                rec, assignee_user,
                _('Accept or reject workplace learning assignment'),
                _('You have been assigned to %s (%s) for %s. Please accept or reject.') % (
                    rec.name, rec.program_type, rec.employee_id.sudo().name))

    def action_assignee_accept(self):
        for rec in self:
            if rec.state != 'pending_acceptance':
                raise UserError(_("Only assignments pending acceptance can be accepted."))
            if not rec.can_assignee_decide:
                raise AccessError(_("Only the assigned Buddy / Mentor / Coach can accept this assignment."))
            clear_action_activities(rec)
            rec._workflow_write({'state': 'active'})
            rec.message_post(body=_(
                "%s accepted workplace learning assignment '%s'. Assignment is now active."
            ) % (self.env.user.name, rec.name))
            emp_user = rec.employee_id.sudo().user_id
            notify_action(rec, emp_user,
                          _('Workplace learning assigned'),
                          _('Your workplace learning assignment %s has been accepted and is now active.') % rec.name,
                          action_required=False)
            if rec.create_uid and rec.create_uid != self.env.user:
                notify_action(rec, rec.create_uid,
                              _('Workplace learning accepted'),
                              _('%s accepted workplace learning assignment %s.') % (self.env.user.name, rec.name),
                              action_required=False)

    def action_assignee_reject(self):
        for rec in self:
            if rec.state != 'pending_acceptance':
                raise UserError(_("Only assignments pending acceptance can be rejected."))
            if not rec.can_assignee_decide:
                raise AccessError(_("Only the assigned Buddy / Mentor / Coach can reject this assignment."))
            if not (rec.decision_remark or '').strip():
                raise ValidationError(_('Please enter a rejection reason in Decision / Rejection Reason before rejecting.'))
            clear_action_activities(rec)
            rec._workflow_write({'state': 'rejected'})
            rec.message_post(body=_(
                "%s rejected workplace learning assignment '%s'. Reason: %s"
            ) % (self.env.user.name, rec.name, rec.decision_remark))
            recipients = (rec.create_uid | rec.employee_id.sudo().user_id).filtered('active')
            notify_action(
                rec, recipients,
                _('Workplace learning rejected'),
                _('Workplace learning assignment %s was rejected by %s: %s') % (
                    rec.name, self.env.user.name, rec.decision_remark),
                action_required=False)

    def action_reset_draft(self):
        for rec in self:
            rec._require_assignment_actor()
            if rec.state != 'rejected':
                raise UserError(_("Only rejected assignments can be returned to draft."))
            rec._workflow_write({'state': 'draft'})
            rec.message_post(body=_("Workplace learning assignment '%s' returned to draft.") % rec.name)

    def action_activate(self):
        for rec in self:
            rec._require_assignment_actor()
            if rec.state != 'draft':
                raise UserError(_("Only draft assignments can be activated."))
            rec._workflow_write({'state': 'active'})
            rec.message_post(body=_("Workplace learning assignment '%s' is now active.") % rec.name)
            emp_user = rec.employee_id.sudo().user_id
            mentor_user = rec.mentor_id.sudo().user_id
            emp_name = rec.employee_id.sudo().name
            notify_action(rec, emp_user,
                          _('Workplace learning assigned'),
                          _('Your workplace learning assignment %s is now active.') % rec.name,
                          action_required=False)
            if mentor_user and mentor_user != emp_user:
                notify_action(rec, mentor_user,
                              _('Team member workplace learning assigned'),
                              _('Workplace learning assignment %s for your team member %s is now active.') % (rec.name, emp_name),
                              action_required=False)

    def action_complete(self):
        for rec in self:
            if rec.state != 'active':
                raise UserError(_("Only active assignments can be marked as completed."))
            if not rec.can_complete:
                raise AccessError(_("Only the employee's supervisor can mark this assignment as completed."))
            if rec.min_required_sessions > 0:
                if rec.completed_session_count < rec.min_required_sessions:
                    raise ValidationError(_(
                        'At least %s completed session(s) are required before completing this program (current: %s).')
                        % (rec.min_required_sessions, rec.completed_session_count))
                if not (rec.outcome_feedback or '').strip():
                    raise ValidationError(_('Enter outcome feedback before completing this program.'))
            rec._workflow_write({'state': 'completed'})
            rec.message_post(body=_("Workplace learning assignment '%s' completed successfully.") % rec.name)
            if rec.idp_id:
                rec.idp_id.message_post(body=_(
                    "Linked workplace learning assignment '%s' (%s) completed for %s (%s hrs).") % (
                        rec.name, rec.program_type, rec.employee_id.sudo().name, rec.total_hours))
            emp_user = rec.employee_id.sudo().user_id
            mentor_user = rec.mentor_id.sudo().user_id
            emp_name = rec.employee_id.sudo().name
            notify_action(rec, emp_user,
                          _('Workplace learning completed'),
                          _('Your workplace learning assignment %s is complete.') % rec.name,
                          action_required=False)
            if mentor_user and mentor_user != emp_user:
                notify_action(rec, mentor_user,
                              _('Team member workplace learning completed'),
                              _('Workplace learning assignment %s for your team member %s is complete.') % (rec.name, emp_name),
                              action_required=False)

    def action_cancel(self):
        for rec in self:
            rec._require_assignment_actor()
            if rec.state not in ('draft', 'pending_acceptance', 'active'):
                raise UserError(_("Only draft, pending, or active assignments can be cancelled."))
            if not (rec.decision_remark or '').strip():
                raise ValidationError(_('Explain why this workplace assignment is cancelled.'))
            rec._workflow_write({'state': 'cancelled'})
            rec.message_post(body=_("Workplace learning assignment '%s' cancelled.") % rec.name)
            emp_user = rec.employee_id.sudo().user_id
            mentor_user = rec.mentor_id.sudo().user_id
            emp_name = rec.employee_id.sudo().name
            notify_action(rec, emp_user,
                          _('Workplace learning cancelled'),
                          _('Your workplace learning assignment %s was cancelled: %s')
                          % (rec.name, rec.decision_remark), action_required=False)
            if mentor_user and mentor_user != emp_user:
                notify_action(rec, mentor_user,
                              _('Team member workplace learning cancelled'),
                              _('Workplace learning assignment %s for your team member %s was cancelled: %s')
                              % (rec.name, emp_name, rec.decision_remark), action_required=False)


class EdsWorkplaceChecklistItem(models.Model):
    _name = 'eds.workplace.checklist.item'
    _description = 'Workplace OJT / Learning Checklist Item'
    _order = 'sequence, id'

    assignment_id = fields.Many2one(
        'eds.workplace.assignment', string='Assignment', required=True, ondelete='cascade')
    sequence = fields.Integer(string='Sequence', default=10)
    title = fields.Char(string='Checklist Item / Competency Task', required=True)
    is_completed = fields.Boolean(string='Completed', default=False)
    completed_date = fields.Date(string='Completed Date')
    completed_by_id = fields.Many2one('res.users', string='Verified By', readonly=True)
    remarks = fields.Char(string='Buddy / Supervisor Feedback')

    @api.onchange('is_completed')
    def _onchange_is_completed(self):
        if self.is_completed and not self.completed_date:
            self.completed_date = fields.Date.context_today(self)


class EdsWorkplaceSession(models.Model):
    _name = 'eds.workplace.session'
    _description = 'Coaching & Mentoring Session Log'
    _order = 'session_date desc, id desc'

    assignment_id = fields.Many2one(
        'eds.workplace.assignment', string='Assignment', required=True, ondelete='cascade')
    session_date = fields.Datetime(
        string='Session Date & Time', required=True, default=fields.Datetime.now)
    topic = fields.Char(string='Session Topic / Goal', required=True)
    duration_hours = fields.Float(string='Duration (Hours)', default=1.0)
    status = fields.Selection([
        ('scheduled', 'Scheduled'),
        ('completed', 'Completed'),
        ('missed', 'Missed'),
        ('cancelled', 'Cancelled'),
    ], string='Status', default='scheduled', required=True)
    notes = fields.Text(string='Confidential Session Notes (Coach & Coachee)')
    action_items = fields.Text(string='Action Items')
    reminder_sent = fields.Boolean(string='24h Reminder Sent', default=False, copy=False)
