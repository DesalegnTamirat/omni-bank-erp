# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError

from .eds_employee_projection import safe_employee_web_read


class EdsAssessmentCenterBatch(models.Model):
    """Assessment Center exercise batch and candidate evaluation."""
    _name = 'eds.assessment.center.batch'
    _description = 'Assessment Center Batch'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'date_start desc, id desc'
    _rec_name = 'name'

    name = fields.Char(string='Reference', required=True, readonly=True, copy=False,
                       default=lambda self: _('New'))
    title = fields.Char(string='Assessment Center Name', required=True, tracking=True)
    purpose = fields.Selection([
        ('recruitment', 'Recruitment'),
        ('promotion', 'Promotion'),
        ('succession', 'Succession Planning'),
        ('development', 'Leadership / Talent Development'),
    ], string='Assessment Purpose', default='promotion', required=True, tracking=True)
    target_role_level = fields.Selection([
        ('leadership', 'Leadership / Executive Level'),
        ('management', 'Branch & Department Managerial Level'),
        ('professional', 'Senior Professional / Specialist Level'),
        ('graduate', 'Management Trainee / Graduate Level'),
    ], string='Target Role Level', default='management', required=True, tracking=True)
    venue = fields.Char(string='Venue / Location', tracking=True)
    max_capacity = fields.Integer(
        string='Max Batch Capacity', default=0,
        help='Maximum confirmed candidates allowed (0 = unlimited). Excess nominations are waitlisted.')
    pass_mark = fields.Float(string='Pass Mark (%)', default=60.0)
    date_start = fields.Date(string='Start Date', required=True, tracking=True)
    date_end = fields.Date(string='End Date', required=True, tracking=True)
    lead_assessor_id = fields.Many2one('hr.employee', string='Lead Assessor / Facilitator', tracking=True)
    assessor_ids = fields.Many2many(
        'hr.employee', 'eds_ac_batch_assessor_rel', 'batch_id', 'employee_id',
        string='Assigned Assessors')
    candidate_line_ids = fields.One2many(
        'eds.assessment.center.candidate', 'batch_id', string='Assessed Candidates')
    independent_score_ids = fields.One2many(
        'eds.assessment.center.score', 'batch_id', string='Independent Assessor Scores')
    candidate_count = fields.Integer(string='Confirmed Candidates', compute='_compute_counts')
    waitlist_count = fields.Integer(string='Waitlisted', compute='_compute_counts')
    state = fields.Selection([
        ('draft', 'Draft'),
        ('scheduled', 'Scheduled'),
        ('ongoing', 'In Session'),
        ('evaluated', 'Evaluations Finalized'),
        ('closed', 'Closed (Locked)'),
        ('cancelled', 'Cancelled'),
    ], string='Status', default='draft', required=True, tracking=True)
    notes = fields.Text(string='Assessment Methodologies & Simulation Exercises')
    company_id = fields.Many2one('res.company', string='Company', default=lambda self: self.env.company)

    def web_read(self, specification):
        return safe_employee_web_read(
            self, specification, super().web_read, ('lead_assessor_id',))

    @api.constrains('date_start', 'date_end')
    def _check_date_range(self):
        for rec in self:
            if rec.date_start and rec.date_end and rec.date_end < rec.date_start:
                raise ValidationError(_('Assessment center end date cannot precede its start date.'))

    @api.depends('candidate_line_ids', 'candidate_line_ids.nomination_status')
    def _compute_counts(self):
        for rec in self:
            rec.candidate_count = len(rec.candidate_line_ids.filtered(
                lambda c: c.nomination_status != 'waitlisted' and c.nomination_status != 'withdrawn'))
            rec.waitlist_count = len(rec.candidate_line_ids.filtered(
                lambda c: c.nomination_status == 'waitlisted'))

    @api.constrains('assessor_ids', 'lead_assessor_id', 'candidate_line_ids')
    def _check_assessor_conflict_of_interest(self):
        for rec in self:
            assessors = rec.assessor_ids | rec.lead_assessor_id
            if not assessors:
                continue
            for line in rec.candidate_line_ids.filtered(lambda c: c.nomination_status != 'withdrawn'):
                mgr = line.employee_id.sudo().parent_id
                if mgr and mgr in assessors:
                    raise ValidationError(_(
                        'Conflict of interest: %s is the direct manager of candidate %s and cannot be an assessor in this batch.')
                        % (mgr.name, line.employee_id.sudo().name))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].sudo().next_by_code(
                    'eds.assessment.center.batch') or _('New')
        return super().create(vals_list)

    def _require_group(self, group_xml_id):
        if not (self.env.su or self.env.user.has_group('employee_development_system.' + group_xml_id)
                or self.env.user.has_group('employee_development_system.group_eds_admin')):
            raise UserError(_('You do not have the required authority for this step.'))

    def action_schedule(self):
        for rec in self:
            rec._require_group('group_eds_officer')
            if rec.state != 'draft':
                raise UserError(_('Only draft assessment batches can be scheduled.'))
            rec.state = 'scheduled'

    def action_start(self):
        for rec in self:
            rec._require_group('group_eds_officer')
            if rec.state != 'scheduled':
                raise UserError(_('Only scheduled assessment batches can be started.'))
            rec.state = 'ongoing'

    def action_finalize(self):
        for rec in self:
            rec._require_group('group_eds_manager')
            if rec.state != 'ongoing':
                raise UserError(_('Only ongoing assessment batches can be finalized.'))
            if not rec.candidate_line_ids:
                raise UserError(_('Add at least one candidate scorecard before finalizing the batch.'))
            rec.state = 'evaluated'
            rec.message_post(body=_("Assessment center ratings finalized."))

    def action_close(self):
        """ACB-02 / 4.4: Close batch and permanently lock all assessor scores and consensus records."""
        for rec in self:
            rec._require_group('group_eds_manager')
            if rec.state != 'evaluated':
                raise UserError(_('Only finalized (evaluated) batches can be closed.'))
            rec.state = 'closed'
            rec.message_post(body=_('Assessment center batch closed and all scores locked.'))


class EdsAssessmentCenterCandidate(models.Model):
    """Candidate scorecard within an Assessment Center batch."""
    _name = 'eds.assessment.center.candidate'
    _description = 'Assessment Center Candidate Scorecard'
    _order = 'create_date desc, id desc'

    batch_id = fields.Many2one(
        'eds.assessment.center.batch', string='Assessment Center Batch', required=True, ondelete='cascade')
    employee_id = fields.Many2one('hr.employee', string='Candidate Employee', required=True)
    department_id = fields.Many2one('hr.department', related='employee_id.department_id', readonly=True)
    job_id = fields.Many2one('hr.job', related='employee_id.job_id', readonly=True)
    nomination_status = fields.Selection([
        ('confirmed', 'Confirmed'),
        ('waitlisted', 'Waitlisted'),
        ('withdrawn', 'Withdrawn'),
    ], string='Nomination Status', default='confirmed', required=True)
    attendance_status = fields.Selection([
        ('invited', 'Invited'),
        ('confirmed', 'Confirmed Attendance'),
        ('attended', 'Attended'),
        ('absent', 'Absent'),
    ], string='Attendance', default='invited')
    overall_score = fields.Float(string='Overall Score (%)', default=0.0)
    consensus_score = fields.Float(string='Consensus Score (%)', default=0.0)
    consensus_reason = fields.Text(string='Consensus Adjustment Reason')
    readiness_rating = fields.Selection([
        ('ready_now', 'Ready Now (High Potential)'),
        ('ready_1yr', 'Ready in 1 Year with Development'),
        ('ready_2yr', 'Ready in 2-3 Years'),
        ('not_ready', 'Significant Gap / Not Ready'),
    ], string='Readiness Assessment', default='ready_1yr', required=True)
    strengths = fields.Text(string='Demonstrated Strengths')
    development_needs = fields.Text(string='Recommended Development Interventions')
    assessor_notes = fields.Text(string='Assessor Observations & Simulation Feedback')
    management_approved = fields.Boolean(string='Management Approved for Release', default=False)
    released_to_candidate = fields.Boolean(string='Feedback Released to Candidate', default=False)

    def web_read(self, specification):
        return safe_employee_web_read(
            self, specification, super().web_read, ('employee_id',))

    @api.constrains('overall_score', 'consensus_score')
    def _check_overall_score(self):
        for rec in self:
            if not 0.0 <= rec.overall_score <= 100.0:
                raise ValidationError(_('Candidate score must be between 0 and 100 percent.'))
            if not 0.0 <= rec.consensus_score <= 100.0:
                raise ValidationError(_('Consensus score must be between 0 and 100 percent.'))

    @api.constrains('batch_id', 'employee_id', 'nomination_status')
    def _check_batch_capacity_and_overlap(self):
        for rec in self:
            if not rec.batch_id or not rec.employee_id or rec.nomination_status == 'withdrawn':
                continue
            if rec.nomination_status == 'confirmed' and rec.batch_id.max_capacity > 0:
                confirmed_count = self.search_count([
                    ('batch_id', '=', rec.batch_id.id),
                    ('nomination_status', '=', 'confirmed'),
                ])
                if confirmed_count > rec.batch_id.max_capacity:
                    raise ValidationError(_(
                        'Batch "%s" has reached its maximum capacity of %s confirmed candidates. '
                        'Set Nomination Status to Waitlisted instead.')
                        % (rec.batch_id.title, rec.batch_id.max_capacity))
            if rec.batch_id.date_start and rec.batch_id.date_end:
                overlapping = self.search([
                    ('id', '!=', rec.id),
                    ('employee_id', '=', rec.employee_id.id),
                    ('nomination_status', '=', 'confirmed'),
                    ('batch_id.state', 'not in', ('cancelled', 'closed')),
                    ('batch_id.date_start', '<=', rec.batch_id.date_end),
                    ('batch_id.date_end', '>=', rec.batch_id.date_start),
                ], limit=1)
                if overlapping:
                    raise ValidationError(_(
                        'Candidate %s is already confirmed in overlapping Assessment Center batch "%s".')
                        % (rec.employee_id.sudo().name, overlapping.batch_id.title))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            batch_id = vals.get('batch_id')
            if batch_id and vals.get('nomination_status', 'confirmed') == 'confirmed':
                batch = self.env['eds.assessment.center.batch'].browse(batch_id)
                if batch.max_capacity > 0:
                    current = self.search_count([
                        ('batch_id', '=', batch.id),
                        ('nomination_status', '=', 'confirmed'),
                    ])
                    if current >= batch.max_capacity:
                        vals['nomination_status'] = 'waitlisted'
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su and any(rec.batch_id.state == 'closed' for rec in self):
            raise UserError(_('Closed assessment center batch records are locked and cannot be edited.'))
        return super().write(vals)


class EdsAssessmentCenterScore(models.Model):
    """Independent assessor score per candidate & competency (ACB-07)."""
    _name = 'eds.assessment.center.score'
    _description = 'Assessment Center Independent Assessor Score'
    _order = 'id desc'

    batch_id = fields.Many2one(
        'eds.assessment.center.batch', string='Batch', required=True, ondelete='cascade')
    candidate_line_id = fields.Many2one(
        'eds.assessment.center.candidate', string='Candidate', required=True, ondelete='cascade')
    assessor_id = fields.Many2one('hr.employee', string='Assessor', required=True)
    competency_name = fields.Char(string='Competency / Exercise', required=True)
    score = fields.Float(string='Score (%)', default=0.0)
    comments = fields.Text(string='Assessor Observations')
    is_submitted = fields.Boolean(string='Submitted (Locked)', default=False)
    submitted_date = fields.Datetime(string='Submitted At', readonly=True)

    @api.constrains('score')
    def _check_score_range(self):
        for rec in self:
            if not 0.0 <= rec.score <= 100.0:
                raise ValidationError(_('Independent score must be between 0 and 100 percent.'))

    def action_submit_score(self):
        for rec in self:
            rec.write({
                'is_submitted': True,
                'submitted_date': fields.Datetime.now(),
            })

    def write(self, vals):
        if not self.env.su:
            for rec in self:
                if rec.batch_id.state == 'closed':
                    raise UserError(_('Scores cannot be modified after the batch is closed.'))
                if rec.is_submitted:
                    raise UserError(_('Submitted individual assessor scores are locked.'))
        return super().write(vals)
