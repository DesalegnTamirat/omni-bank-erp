# -*- coding: utf-8 -*-
import base64
import io
import logging
from datetime import datetime, time, timedelta
from PIL import Image
from markupsafe import Markup
from odoo import models, fields, api, _, SUPERUSER_ID
from odoo.exceptions import UserError, ValidationError
from .discipline_case_report_helpers import gregorian_to_ethiopian

_logger = logging.getLogger(__name__)


class DisciplineAttendanceCase(models.Model):
    _name = 'discipline.attendance.case'
    _description = 'Attendance & Absence Disciplinary Case'
    _inherit = ['discipline.mail.sudo.mixin', 'mail.thread', 'mail.activity.mixin', 'discipline.email.mixin']
    _order = 'incident_date desc, id desc'

    PUNISHMENT_SELECTION = [
        ('dismissal', 'Dismissal / Separation'),
        ('final_warning_penalty', 'Final Warning + Penalty'),
        ('second_warning_penalty', 'Second Warning + Penalty'),
        ('first_warning_penalty', 'First Warning + Penalty'),
        ('verbal_warning', 'Recorded Verbal Warning'),
        ('exonerate', 'Exonerated / Acknowledged'),
        ('leave_adjusted', 'Adjusted by Approved Leave'),
    ]

    name = fields.Char(
        string='Case Reference',
        required=True,
        copy=False,
        readonly=True,
        default=lambda self: _('New'),
        tracking=True,
    )
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        'res.company',
        string='Company',
        required=True,
        default=lambda self: self.env.company,
    )

    # Employee & Organizational Profile
    employee_id = fields.Many2one(
        'hr.employee',
        string='Subject Employee',
        required=True,
        tracking=True,
    )
    employee_display_name = fields.Char(string='Subject Employee Name', compute='_compute_employee_display_name', compute_sudo=True)

    @api.depends('employee_id')
    def _compute_employee_display_name(self):
        for rec in self:
            emp = rec.sudo().employee_id
            rec.employee_display_name = emp.name if emp else ''
    operating_unit_id = fields.Many2one(
        'operating.unit',
        string='Operating Unit',
        compute='_compute_org_profile',
        store=True,
        readonly=True,
    )
    department_id = fields.Many2one(
        'hr.department',
        string='Department',
        related='employee_id.department_id',
        store=True,
        readonly=True,
    )
    job_id = fields.Many2one(
        'hr.job',
        string='Job Position',
        related='employee_id.job_id',
        store=True,
        readonly=True,
    )
    is_managerial = fields.Boolean(
        string='Is Managerial',
        compute='_compute_org_profile',
        store=True,
    )
    staff_category = fields.Selection([
        ('non_managerial', 'Non-Managerial'),
        ('managerial', 'Managerial'),
    ], string='Employment Category Code', compute='_compute_org_profile', store=True)
    staff_category_display = fields.Char(
        string='Employment Category',
        compute='_compute_org_profile',
        store=True,
    )
    coach_id = fields.Many2one(
        'res.users',
        string='Direct Coach / Line Manager',
        compute='_compute_org_profile',
        store=True,
        readonly=False,
        tracking=True,
    )
    director_id = fields.Many2one(
        'res.users',
        string='Directorate Director',
        compute='_compute_org_profile',
        store=True,
        readonly=False,
        tracking=True,
    )

    # Violation & Period Details
    violation_type = fields.Selection([
        ('late', 'Cumulative Late Arrival'),
        ('absence_minor', 'Unexcused Absence (1–2 Days)'),
        ('absence_prolonged', 'Prolonged Unexcused Absence (3–4 Consecutive Days)'),
        ('absence_dismissal', 'Dismissal Absence (≥ 5 Consecutive Working Days)'),
        ('force_checkout', 'Force Check-Out Violation'),
    ], string='Attendance Breach Type', required=True, default='absence_minor', tracking=True)

    # Backward compatibility alias
    attendance_violation_type = fields.Selection(
        related='violation_type',
        string='Attendance Breach Type (Alias)',
        readonly=True,
    )
    is_attendance_case = fields.Boolean(
        string='Is Attendance Case',
        default=True,
        readonly=True,
    )

    incident_date = fields.Date(
        string='Evaluation / Incident Date',
        required=True,
        default=fields.Date.context_today,
        tracking=True,
    )
    date_from = fields.Date(string='Period Start Date', required=True, default=lambda self: fields.Date.today() - timedelta(days=30))
    date_to = fields.Date(string='Period End Date', required=True, default=fields.Date.context_today)

    absent_dates_summary = fields.Char(
        string='Unexcused Absent Dates',
        help='Comma-separated list of unexcused working dates detected in the period.',
        tracking=True,
    )
    absent_dates_badge_html = fields.Html(
        string='Unexcused Absent Dates Badges',
        compute='_compute_absent_dates_badge_html',
        sanitize=False,
    )

    def _compute_absent_dates_badge_html(self):
        for rec in self:
            if not rec.absent_dates_summary:
                rec.absent_dates_badge_html = Markup('<span class="text-muted"><i class="fa fa-info-circle me-1"></i>No individual absent dates recorded</span>')
                continue
            raw_dates = [d.strip() for d in rec.absent_dates_summary.replace(',', ' ').split() if d.strip()]
            badges = []
            for d_str in raw_dates:
                try:
                    d_obj = datetime.strptime(d_str, '%Y-%m-%d').date()
                    formatted = d_obj.strftime('%a, %b %d, %Y')
                except Exception:
                    formatted = d_str
                badges.append(
                    f'<span class="badge bg-danger-subtle text-danger border border-danger-subtle px-3 py-2 me-2 mb-2 fs-6 rounded-pill">'
                    f'<i class="fa fa-calendar-times-o me-1"></i>{formatted}</span>'
                )
            rec.absent_dates_badge_html = Markup(''.join(badges))
    absent_days_count = fields.Integer(string='Total Unexcused Absent Days', default=0, tracking=True)
    max_consecutive_days = fields.Integer(string='Max Consecutive Unexcused Working Days', default=0, tracking=True)
    absence_pattern = fields.Selection([
        ('consecutive', 'Consecutive Absence'),
        ('cumulative', 'Cumulative Absence (Within Evaluation Window)'),
    ], string='Absence Pattern', default='consecutive', tracking=True)
    has_prior_warning = fields.Boolean(
        string='Has Prior Written Warning',
        default=False,
        tracking=True,
        help='Indicates whether employee had an active written warning on record prior to this cumulative breach.',
    )
    prior_warning_reference = fields.Char(
        string='Prior Warning Reference',
        tracking=True,
        help='Reference number or case ID of the prior written warning.',
    )
    prior_warning_date = fields.Date(
        string='Prior Warning Date',
        help='Date when prior written warning was issued/confirmed.',
    )
    late_minutes_total = fields.Float(string='Cumulative Late Time (Minutes)', default=0.0, tracking=True)
    late_occurrences_count = fields.Integer(string='Late Check-In Count', default=0)
    force_checkout_count = fields.Integer(string='Force Check-Out Count', default=0)

    is_shift_worker = fields.Boolean(string='Shift / Roster Worker (Sunday Eligible)', default=False)
    shift_schedule_summary = fields.Char(
        string='Applied Working Schedule',
        default='Standard Mon–Sat Working Schedule',
    )
    description = fields.Text(string='Violation Summary & Audit Details')

    # Regulatory & Sanction Details
    offense_id = fields.Many2one(
        'discipline.offense',
        string='Misconduct Clause / Offense',
        tracking=True,
    )
    article_id = fields.Many2one(
        'discipline.article',
        string='Governing Article',
        related='offense_id.article_id',
        store=True,
        readonly=True,
    )
    sub_article_code = fields.Char(
        string='Sub-Article / Clause',
        related='offense_id.sub_article_code',
        store=True,
        readonly=True,
    )
    legal_article_display = fields.Char(
        string='Statutory Legal Citation',
        compute='_compute_legal_citation',
        store=True,
    )
    legal_clause_text = fields.Text(
        string='Statutory Clause Text',
        related='offense_id.full_clause_text',
        store=True,
        readonly=True,
    )

    @api.depends('article_id', 'offense_id', 'offense_id.sub_article_code', 'offense_id.full_clause_text', 'article_id.article_number', 'article_id.name')
    def _compute_legal_citation(self):
        for rec in self:
            citations = []
            art_rec = rec.article_id or (rec.offense_id and rec.offense_id.article_id)
            art_val = (art_rec and (art_rec.article_number or art_rec.name)) or ''
            if art_val:
                art_clean = art_val.strip()
                if art_clean.lower().startswith('article'):
                    citations.append(art_clean)
                else:
                    citations.append(_('Article %s') % art_clean)
            if rec.offense_id and rec.offense_id.sub_article_code:
                sub_clean = str(rec.offense_id.sub_article_code).strip()
                if sub_clean.lower().startswith('sub') or sub_clean.lower().startswith('art') or sub_clean.lower().startswith('clause'):
                    citations.append(sub_clean)
                else:
                    citations.append(_('Sub-Article %s') % sub_clean)
            rec.legal_article_display = ' - '.join(citations) if citations else False
    severity_level_id = fields.Many2one('discipline.severity.level', string='Severity Classification', tracking=True)
    severity_level = fields.Char(related='severity_level_id.code', string='Severity Code', store=True)
    occurrence_count = fields.Integer(
        string='Breach Occurrence (Tier)',
        compute='_compute_occurrence_count',
        store=True,
        readonly=False,
        default=1,
        tracking=True,
        help='Progressive disciplinary tier for this breach based on active prior enforced history within the reset period.'
    )
    @api.model
    def _default_notice_language(self):
        return self.env['ir.config_parameter'].sudo().get_param('discipline.default_notice_language', 'amharic')

    @api.model
    def check_employee_prior_warning(self, employee_id, eval_date=None, lookback_days=180):
        """
        Checks whether the employee has an active prior written warning on record.
        Searches:
          1. discipline.case (formal cases with warning sanctions)
          2. discipline.attendance.case (confirmed/enforced warning cases)
        Returns: (has_warning: bool, warning_ref: str, warning_date: date)
        """
        if not employee_id:
            return False, False, False
        emp_id = employee_id.id if hasattr(employee_id, 'id') else employee_id
        if not eval_date:
            eval_date = fields.Date.today()
        from datetime import timedelta
        cutoff_date = eval_date - timedelta(days=lookback_days)

        # 1. Search formal discipline cases
        FormalCase = self.env.get('discipline.case')
        if FormalCase is not None:
            domain_formal = [
                ('employee_id', '=', emp_id),
                ('state', 'in', ['action_taken', 'enforced', 'closed']),
                ('incident_date', '>=', cutoff_date),
                ('incident_date', '<=', eval_date),
            ]
            formal_recs = FormalCase.sudo().search(domain_formal, order='incident_date desc, id desc', limit=1)
            if formal_recs:
                ref = formal_recs.name or 'Formal Disciplinary Case'
                dt = formal_recs.incident_date or (formal_recs.create_date and formal_recs.create_date.date()) or eval_date
                return True, ref, dt

        # 2. Search prior attendance cases
        domain_att = [
            ('employee_id', '=', emp_id),
            ('state', 'in', ['enforced', 'closed']),
            ('violation_type', 'in', ['absence_minor', 'absence_prolonged', 'late', 'absence_monthly']),
            ('incident_date', '>=', cutoff_date),
            ('incident_date', '<=', eval_date),
        ]
        prior_att = self.sudo().search(domain_att, order='incident_date desc, id desc', limit=1)
        if prior_att:
            ref = prior_att.name or 'Attendance Disciplinary Notice'
            dt = prior_att.incident_date or (prior_att.create_date and prior_att.create_date.date()) or eval_date
            return True, ref, dt

        return False, False, False

    def _get_notice_language_selection(self):
        return [
            ('amharic', 'Amharic (አማርኛ)'),
            ('english', 'English'),
        ]

    notice_language = fields.Selection(
        selection='_get_notice_language_selection',
        string='Notice Letter Language',
        default=_default_notice_language,
        required=True,
        tracking=True,
        help='Language format for the formal disciplinary notice letter. Dynamically loaded from Bank Configuration Settings.'
    )

    # Official Email Notification Tracking
    email_sent_state = fields.Char(
        string='Email Sent in Stage',
        copy=False,
        help='Tracks the stage in which the automated email was already dispatched to prevent duplicate delivery.'
    )
    last_email_sent_date = fields.Datetime(
        string='Last Email Sent On',
        readonly=True,
        copy=False,
        help='Timestamp of the most recent official email dispatch.'
    )
    email_sent_count = fields.Integer(
        string='Email Delivery Count',
        default=0,
        readonly=True,
        copy=False,
        help='Total number of times an official notice email was dispatched for this case.'
    )

    punishment_type = fields.Selection(
        PUNISHMENT_SELECTION,
        string='Prescribed Measure',
        compute='_compute_sanction_details',
        store=True,
        readonly=False,
        tracking=True,
    )
    penalty_percentage = fields.Float(
        string='Salary Deduction Rate (%)',
        compute='_compute_sanction_details',
        store=True,
        readonly=False,
        tracking=True,
    )
    fine_days = fields.Float(
        string='Salary Fine (Days)',
        compute='_compute_sanction_details',
        store=True,
        readonly=False,
        tracking=True,
    )

    # Leave Conversion / Adjustment & Justification
    leave_id = fields.Many2one(
        'hr.leave',
        string='Covering Time Off / Leave Record',
        tracking=True,
        help='Approved or submitted leave record covering the absent dates prior to enforcement.',
    )
    covered_leave_days = fields.Float(
        string='Days Covered by Leave',
        default=0.0,
        tracking=True,
    )
    remaining_unexcused_days = fields.Integer(
        string='Remaining Unexcused Days',
        compute='_compute_remaining_unexcused_days',
        store=True,
    )
    justification_reason = fields.Text(
        string='Coach / Leave Justification Notes',
        tracking=True,
    )
    has_pending_leave_approval = fields.Boolean(
        string='Has Pending Leave Approval',
        compute='_compute_pending_leave_approval',
        store=True,
        tracking=True,
        help='True when an attached leave request is awaiting approval by the Coach/Manager.',
    )
    can_coach_approve_leave = fields.Boolean(
        string='Can Coach Approve Leave Adjustment',
        compute='_compute_access_flags',
    )

    # HR Refusal & Enforcement Audit Fields
    hr_refusal_reason = fields.Text(string='HR / POMD Refusal Reason', tracking=True)
    refused_by_id = fields.Many2one('res.users', string='Refused By (HR/POMD)', readonly=True, tracking=True)
    refused_date = fields.Date(string='Refused Date', readonly=True, tracking=True)

    enforced_by_id = fields.Many2one('res.users', string='Enforced By', readonly=True, tracking=True)
    enforced_date = fields.Date(string='Enforced Date', readonly=True, tracking=True)
    active_duration_days = fields.Integer(string='Warning Active Validity (Days)', default=180, tracking=True)
    active_penalty_end_date = fields.Date(string='Warning Active End Date', compute='_compute_active_penalty_dates', store=True, tracking=True)

    signatory_id = fields.Many2one(
        'res.users',
        string='Authorized Signatory',
        compute='_compute_signatory_id',
        store=True,
        tracking=True,
        help='Authorized executive / line manager who signed and enforced this attendance decision.'
    )
    signatory_signature = fields.Binary(
        string='Signatory Signature',
        compute='_compute_signatory_signature',
        store=True,
        readonly=False,
        copy=False,
        help='Authorized digital signature image rendered on the notice letter.'
    )
    notice_letter_pdf = fields.Binary(
        string='Official Notice Letter (PDF)',
        copy=False,
        attachment=True,
        readonly=True,
        help='Base64-encoded official signed notice letter PDF.'
    )
    notice_letter_filename = fields.Char(
        string='Notice Letter Filename',
        copy=False,
        readonly=True,
    )
    bank_stamp = fields.Binary(
        string='Bank Official Stamp',
        related='company_id.discipline_bank_stamp',
        readonly=True,
        help='Official circular Bunna Bank seal stamp rendered on the notice letter.',
    )

    coach_hearing_notes = fields.Text(
        string='Coach Counseling / Hearing Remarks',
        tracking=True,
        help='Record summary of verbal counseling, hearing discussion, or operational remarks before enforcing.'
    )

    has_attendance_or_leave_cleared = fields.Boolean(
        string='Attendance / Leave Clearance Detected',
        compute='_compute_coverage_status',
        store=False,
        help='True if a valid browser check-in, manager attendance acknowledgment, or approved leave covers the absence dates.'
    )
    coverage_clearance_message = fields.Char(
        string='Clearance Notice',
        compute='_compute_coverage_status',
        store=False
    )

    exonerated_by_id = fields.Many2one('res.users', string='Exonerated / Adjusted By', readonly=True, tracking=True)
    exonerated_date = fields.Date(string='Exonerated / Adjusted Date', readonly=True, tracking=True)

    # Payroll Integration
    payroll_month = fields.Selection([
        ('1', 'January'), ('2', 'February'), ('3', 'March'), ('4', 'April'),
        ('5', 'May'), ('6', 'June'), ('7', 'July'), ('8', 'August'),
        ('9', 'September'), ('10', 'October'), ('11', 'November'), ('12', 'December')
    ], string='Payroll Deduction Month', default=lambda self: str(fields.Date.context_today(self).month))
    deduction_status = fields.Selection([
        ('not_applicable', 'No Financial Deduction'),
        ('pending_enforcement', 'Scheduled Upon Enforcement'),
        ('scheduled', 'Scheduled for Immediate Payroll'),
        ('transferred', 'Transmitted to Payroll'),
        ('deducted', 'Deducted in Payslip'),
        ('cancelled', 'Cancelled / Refused / Exonerated'),
    ], string='Payroll Deduction Status', default='not_applicable', tracking=True)
    payroll_penalty_ids = fields.One2many(
        'discipline.payroll.penalty',
        'attendance_case_id',
        string='Payroll Penalty Lines',
    )
    payroll_penalty_count = fields.Integer(
        string='Payroll Penalties',
        compute='_compute_payroll_penalty_count',
    )

    state = fields.Selection([
        ('draft', 'Draft'),
        ('coach_review', 'Pending Coach Action'),
        ('director_review', 'Pending Dismissal Review (≥5 Days)'),
        ('pomd_review', 'Pending POMD Dismissal Enforcement'),
        ('leave_adjusted', 'Adjusted by Leave'),
        ('exonerated', 'Acknowledged / Exonerated'),
        ('enforced', 'Enforced'),
        ('hr_refused', 'Refused by HR'),
    ], string='Status', default='coach_review', required=True, tracking=True)

    # Dynamic Role & Button Visibility Flags
    is_case_employee = fields.Boolean(compute='_compute_access_flags')
    is_case_coach = fields.Boolean(compute='_compute_access_flags')
    is_case_director = fields.Boolean(compute='_compute_access_flags')
    is_pomd_or_admin = fields.Boolean(compute='_compute_access_flags')
    can_adjust_by_leave = fields.Boolean(compute='_compute_access_flags')
    can_coach_act = fields.Boolean(compute='_compute_access_flags')
    can_director_act = fields.Boolean(compute='_compute_access_flags')
    can_pomd_enforce = fields.Boolean(compute='_compute_access_flags')
    can_hr_refuse = fields.Boolean(compute='_compute_access_flags')

    @api.constrains('incident_date')
    def _check_incident_date_not_future(self):
        today = fields.Date.context_today(self)
        for rec in self:
            if rec.incident_date and rec.incident_date > today:
                raise ValidationError(_(
                    'Invalid Incident Date: The Attendance Incident Date (%s) cannot be in the future. '
                    'Please select today (%s) or a prior date.'
                ) % (rec.incident_date, today))

    @api.constrains('employee_id', 'violation_type', 'date_from', 'date_to', 'state')
    def _check_no_duplicate_active_case(self):
        """Prevent double active attendance disciplinary cases for the same employee
        covering overlapping dates."""
        for rec in self:
            if rec.state in ('leave_adjusted', 'exonerated', 'hr_refused'):
                continue
            if not rec.employee_id or not rec.date_from or not rec.date_to:
                continue
            duplicates = self.search([
                ('id', '!=', rec.id),
                ('employee_id', '=', rec.employee_id.id),
                ('state', 'not in', ['leave_adjusted', 'exonerated', 'hr_refused']),
                ('date_from', '<=', rec.date_to),
                ('date_to', '>=', rec.date_from),
            ], limit=1)
            if duplicates:
                raise ValidationError(_(
                    "Duplicate Attendance Case Detected!\n"
                    "An active attendance disciplinary case (%s, Status: %s) already exists for employee '%s' "
                    "covering the period %s to %s.\n"
                    "Duplicate active disciplinary records for the same employee and period are not permitted."
                ) % (duplicates.name, duplicates.state, rec.employee_id.name, rec.date_from, rec.date_to))



    @api.onchange('incident_date')
    def _onchange_incident_date(self):
        today = fields.Date.context_today(self)
        if self.incident_date and self.incident_date > today:
            invalid_date = self.incident_date
            self.incident_date = today
            return {
                'warning': {
                    'title': _('Invalid Incident Date'),
                    'message': _(
                        'The Attendance Incident Date cannot be in the future (%s). '
                        'It has been automatically reset to today (%s).'
                    ) % (invalid_date, today),
                }
            }

    @api.depends('employee_id', 'employee_id.department_id', 'employee_id.job_id', 'employee_id.coach_id', 'employee_id.parent_id')
    def _compute_org_profile(self):
        CaseModel = self.env['discipline.case']
        for rec in self:
            emp = rec.employee_id.sudo() if rec.employee_id else False
            if not emp:
                rec.operating_unit_id = False
                rec.is_managerial = False
                rec.staff_category = False
                rec.staff_category_display = False
                rec.coach_id = False
                rec.director_id = False
                continue

            ou = getattr(emp, 'default_operating_unit_id', False) or (emp.department_id and getattr(emp.department_id, 'operating_unit_id', False))
            rec.operating_unit_id = ou.id if ou else False

            is_mgr = CaseModel._is_employee_managerial(emp)
            rec.is_managerial = is_mgr
            rec.staff_category = 'managerial' if is_mgr else 'non_managerial'
            rec.staff_category_display = _('Managerial') if is_mgr else _('Non-Managerial')

            # Resolve Direct Coach (prioritize parent_id over coach_id)
            coach_emp = emp.parent_id or emp.coach_id or (emp.department_id and emp.department_id.manager_id)
            rec.coach_id = coach_emp.user_id.id if (coach_emp and coach_emp.user_id) else False

            # Resolve Directorate / Executive Authority (Director, Deputy Chief, Chief, or CEO in supervisor chain, never self)
            director_user = False
            for sup in emp.get_supervisor_chain():
                if sup.id != emp.id and sup.executive_level in ('director', 'deputy_chief', 'chief', 'ceo') and sup.user_id:
                    director_user = sup.user_id
                    break
            if not director_user and coach_emp and coach_emp.id != emp.id:
                if coach_emp.executive_level in ('director', 'deputy_chief', 'chief', 'ceo') and coach_emp.user_id:
                    director_user = coach_emp.user_id
                else:
                    upper_sup = coach_emp.parent_id or coach_emp.coach_id
                    if upper_sup and upper_sup.id != emp.id and upper_sup.user_id:
                        director_user = upper_sup.user_id
            if not director_user and emp.department_id and emp.department_id.manager_id and emp.department_id.manager_id.id != emp.id and emp.department_id.manager_id.user_id:
                director_user = emp.department_id.manager_id.user_id
            rec.director_id = director_user.id if director_user else rec.coach_id.id

    @api.depends('absent_days_count', 'covered_leave_days')
    def _compute_remaining_unexcused_days(self):
        for rec in self:
            rem = max(0, int(round((rec.absent_days_count or 0) - (rec.covered_leave_days or 0.0))))
            rec.remaining_unexcused_days = rem

    @api.depends('payroll_penalty_ids')
    def _compute_payroll_penalty_count(self):
        for rec in self:
            rec.payroll_penalty_count = len(rec.payroll_penalty_ids)

    @api.depends('employee_id', 'violation_type', 'incident_date', 'date_from')
    def _compute_occurrence_count(self):
        for rec in self:
            emp = rec.employee_id
            if not emp:
                rec.occurrence_count = 1
                continue
            inc_date = rec.incident_date or rec.date_from or fields.Date.context_today(rec)
            prior_cases = self.search([
                ('id', '!=', rec._origin.id if rec._origin else (rec.id or 0)),
                ('employee_id', '=', emp.id),
                ('state', '=', 'enforced'),
                ('enforced_date', '!=', False),
            ])
            active_priors = prior_cases.filtered(
                lambda c: (c.active_penalty_end_date and c.active_penalty_end_date >= inc_date) or
                          (c.enforced_date and (c.enforced_date + timedelta(days=c.active_duration_days or 180)) >= inc_date)
            )
            if rec.violation_type in ('absence_minor', 'absence_prolonged'):
                same_type = active_priors.filtered(lambda c: c.violation_type in ('absence_minor', 'absence_prolonged'))
            else:
                same_type = active_priors.filtered(lambda c: c.violation_type == rec.violation_type)
            rec.occurrence_count = len(same_type) + 1

    @api.depends('enforced_date', 'active_duration_days', 'punishment_type', 'state')
    def _compute_active_penalty_dates(self):
        for rec in self:
            if rec.state == 'enforced' and rec.enforced_date and rec.punishment_type != 'dismissal':
                duration = rec.active_duration_days or 180
                rec.active_penalty_end_date = rec.enforced_date + timedelta(days=duration)
            else:
                rec.active_penalty_end_date = False

    @api.depends('enforced_by_id', 'coach_id', 'director_id', 'state')
    def _compute_signatory_id(self):
        for rec in self:
            if rec.enforced_by_id:
                rec.signatory_id = rec.enforced_by_id
            elif rec.state == 'pomd_review':
                sec_user = self.env['hr.employee'].sudo().get_secretary_user()
                rec.signatory_id = sec_user or self.env.user
            elif rec.state == 'director_review':
                rec.signatory_id = rec.director_id or self.env.user
            else:
                rec.signatory_id = rec.coach_id or self.env.user

    @api.depends('signatory_id')
    def _compute_signatory_signature(self):
        for rec in self:
            if not rec.signatory_signature and rec.signatory_id:
                rec.signatory_signature = rec.signatory_id.get_effective_digital_signature()
            elif not rec.signatory_signature:
                rec.signatory_signature = False

    def _compute_coverage_status(self):
        AttModel = self.env['hr.attendance'].sudo()
        Leave = self.env['hr.leave'].sudo()
        for rec in self:
            if rec.state in ('enforced', 'leave_adjusted', 'exonerated', 'hr_refused') or not rec.employee_id or not rec.date_from or not rec.date_to:
                rec.has_attendance_or_leave_cleared = False
                rec.coverage_clearance_message = False
                continue

            dt_from_min = datetime.combine(rec.date_from, time.min)
            dt_to_max = datetime.combine(rec.date_to, time.max)

            atts = AttModel.search([
                ('employee_id', '=', rec.employee_id.id),
                '|',
                '&', ('check_in', '>=', dt_from_min), ('check_in', '<=', dt_to_max),
                '&', ('work_date', '>=', rec.date_from), ('work_date', '<=', rec.date_to),
            ])
            has_checkin = any(bool(a.check_in and getattr(a, 'in_mode', '') != 'absent') for a in atts)
            has_ack = any(bool(getattr(a, 'is_acknowledged', False) or getattr(a, 'in_mode', '') == 'acknowledged') for a in atts)

            leaves = Leave.search([
                ('employee_id', '=', rec.employee_id.id),
                ('state', 'in', ['validate', 'validate1']),
                ('date_from', '<=', rec.date_to + timedelta(days=1)),
                ('date_to', '>=', rec.date_from),
            ])

            if has_ack:
                rec.has_attendance_or_leave_cleared = True
                rec.coverage_clearance_message = _('Manager manual attendance acknowledgment detected for this date.')
            elif has_checkin:
                rec.has_attendance_or_leave_cleared = True
                rec.coverage_clearance_message = _('Browser attendance check-in detected for this period.')
            elif leaves:
                rec.has_attendance_or_leave_cleared = True
                rec.coverage_clearance_message = _('Approved Time Off leave (%s) detected covering absent dates.') % leaves[0].holiday_status_id.name
            else:
                rec.has_attendance_or_leave_cleared = False
                rec.coverage_clearance_message = False

    @api.depends('violation_type', 'severity_level_id', 'is_managerial', 'occurrence_count', 'absent_days_count')
    def _compute_sanction_details(self):
        for rec in self:
            v_type = rec.violation_type
            is_mgr = rec.is_managerial
            occ = max(1, rec.occurrence_count or 1)

            if v_type == 'absence_dismissal':
                rec.punishment_type = 'dismissal'
                rec.penalty_percentage = 0.0
                rec.fine_days = 0.0
            elif v_type == 'absence_prolonged':
                if occ >= 2:
                    # Repeated prolonged unexcused absence within active window escalates to dismissal
                    rec.punishment_type = 'dismissal'
                    rec.penalty_percentage = 0.0
                    rec.fine_days = 0.0
                else:
                    rec.punishment_type = 'final_warning_penalty'
                    rec.penalty_percentage = 0.0 if is_mgr else 20.0
                    rec.fine_days = 3.0 if is_mgr else 0.0
            elif v_type == 'absence_minor':
                # Progressive ladder: 1 day -> 1st Written Warning; 2 days -> 2nd Written Warning
                effective_tier = max(occ, 2 if rec.absent_days_count >= 2 else 1)
                if effective_tier == 1:
                    rec.punishment_type = 'first_warning_penalty'
                    rec.penalty_percentage = 0.0 if is_mgr else 5.0
                    rec.fine_days = 1.0 if is_mgr else 0.0
                elif effective_tier == 2:
                    rec.punishment_type = 'second_warning_penalty'
                    rec.penalty_percentage = 0.0 if is_mgr else 10.0
                    rec.fine_days = 2.0 if is_mgr else 0.0
                else:
                    rec.punishment_type = 'final_warning_penalty'
                    rec.penalty_percentage = 0.0 if is_mgr else 20.0
                    rec.fine_days = 3.0 if is_mgr else 0.0
            else:
                # late or force_checkout
                if occ == 1:
                    rec.punishment_type = 'verbal_warning'
                    rec.penalty_percentage = 0.0
                    rec.fine_days = 0.0
                elif occ == 2:
                    rec.punishment_type = 'first_warning_penalty'
                    rec.penalty_percentage = 0.0 if is_mgr else 5.0
                    rec.fine_days = 1.0 if is_mgr else 0.0
                elif occ == 3:
                    rec.punishment_type = 'second_warning_penalty'
                    rec.penalty_percentage = 0.0 if is_mgr else 10.0
                    rec.fine_days = 2.0 if is_mgr else 0.0
                else:
                    rec.punishment_type = 'final_warning_penalty'
                    rec.penalty_percentage = 0.0 if is_mgr else 20.0
                    rec.fine_days = 3.0 if is_mgr else 0.0

            if rec.state in ('draft', 'coach_review', 'director_review', 'pomd_review') and rec.deduction_status in ('not_applicable', 'pending_enforcement', False):
                has_financial = (not is_mgr and rec.penalty_percentage > 0.0) or (is_mgr and rec.fine_days > 0.0)
                rec.deduction_status = 'pending_enforcement' if has_financial else 'not_applicable'

    @api.depends('leave_id', 'leave_id.state', 'state')
    def _compute_pending_leave_approval(self):
        for rec in self:
            if not rec.leave_id or rec.state in ('leave_adjusted', 'exonerated', 'enforced', 'hr_refused'):
                rec.has_pending_leave_approval = False
            else:
                lv = rec.leave_id
                lv_status = getattr(lv, 'leave_request_status', False)
                is_pending = lv.state in ('draft', 'confirm') or lv_status in ('draft', 'fetch', 'notify')
                rec.has_pending_leave_approval = is_pending

    def _compute_access_flags(self):
        user = self.env.user
        is_pomd_admin = (
            user.has_group('discipline_management.group_discipline_pomd') or
            user.has_group('discipline_management.group_discipline_pomd_director') or
            user.has_group('discipline_management.group_discipline_cpco') or
            user.has_group('discipline_management.group_discipline_ceo') or
            user.has_group('discipline_management.group_discipline_admin') or
            user.has_group('base.group_system')
        )
        for rec in self:
            emp = rec.employee_id.sudo() if rec.employee_id else False
            is_emp = bool(emp and emp.user_id and emp.user_id.id == user.id)
            sup_chain_user_ids = [s.user_id.id for s in emp.get_supervisor_chain() if s.user_id] if emp else []

            is_coach = bool(
                (rec.coach_id and rec.coach_id.id == user.id) or
                (emp and emp.coach_id and emp.coach_id.user_id and emp.coach_id.user_id.id == user.id) or
                (emp and emp.parent_id and emp.parent_id.user_id and emp.parent_id.user_id.id == user.id) or
                user.id in sup_chain_user_ids
            )
            is_dir = bool(
                (rec.director_id and rec.director_id.id == user.id) or
                (emp and emp.department_id and emp.department_id.manager_id and emp.department_id.manager_id.user_id and emp.department_id.manager_id.user_id.id == user.id) or
                user.id in sup_chain_user_ids
            )

            rec.is_case_employee = is_emp
            rec.is_case_coach = is_coach
            rec.is_case_director = is_dir
            rec.is_pomd_or_admin = is_pomd_admin

            # Employee, Coach, Director, or POMD can convert/adjust absent days to leave BEFORE enforcement
            rec.can_adjust_by_leave = bool(
                rec.state in ('coach_review', 'director_review', 'pomd_review') and
                (is_emp or is_coach or is_dir or is_pomd_admin)
            )
            rec.can_coach_act = bool(
                rec.state == 'coach_review' and (is_coach or is_dir or is_pomd_admin) and not is_emp
            )
            rec.can_director_act = bool(
                rec.state == 'director_review' and (is_dir or is_pomd_admin) and not is_emp
            )
            rec.can_pomd_enforce = bool(
                rec.state == 'pomd_review' and is_pomd_admin and not is_emp
            )
            rec.can_hr_refuse = bool(
                rec.state in ('coach_review', 'director_review', 'pomd_review', 'enforced') and
                is_pomd_admin and
                rec.deduction_status not in ('deducted',)
            )
            rec.can_coach_approve_leave = bool(
                rec.has_pending_leave_approval and
                (is_coach or is_dir or is_pomd_admin) and
                not is_emp
            )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].sudo().next_by_code('discipline.attendance.case') or _('New')
            if 'violation_type' in vals and vals['violation_type'] == 'absence_dismissal' and 'state' not in vals:
                vals['state'] = 'director_review'
            if vals.get('deduction_status') in (False, 'not_applicable'):
                pct = vals.get('penalty_percentage', 0.0)
                fine = vals.get('fine_days', 0.0)
                if pct > 0 or fine > 0:
                    vals['deduction_status'] = 'pending_enforcement'
        records = super().create(vals_list)
        for rec, vals in zip(records, vals_list):
            if 'occurrence_count' not in vals:
                rec._compute_occurrence_count()
            if rec.state == 'coach_review' and (rec.violation_type == 'absence_dismissal' or rec.punishment_type == 'dismissal'):
                rec.with_context(force_write=True).write({'state': 'director_review'})
            rec._notify_initial_routing()
        return records

    def write(self, vals):
        force_write = self.env.context.get('force_write')
        user = self.env.user
        is_admin = user.has_group('discipline_management.group_discipline_admin') or user.has_group('base.group_system')
        if not self.env.su and not force_write and not is_admin:
            chatter_only = {'message_follower_ids', 'message_ids', 'activity_ids'}
            non_chatter = set(vals.keys()) - chatter_only
            if non_chatter:
                if 'state' in vals or 'deduction_status' in vals or 'active' in vals:
                    raise UserError(_('Workflow Protection: Attendance case state, deduction status, and archival can only be changed through authorized workflow actions.'))
                for rec in self:
                    if rec.is_case_employee:
                        raise UserError(_('Access Restriction: You cannot modify your own attendance disciplinary case record.'))
                    if rec.state in ('enforced', 'dismissed', 'exonerated', 'leave_adjusted', 'hr_refused'):
                        raise UserError(_('Immutable Record: Attendance case %s is finalized and cannot be edited.') % rec.name)
        return super().write(vals)

    def unlink(self):
        user = self.env.user
        is_admin = user.has_group('discipline_management.group_discipline_admin') or user.has_group('base.group_system')
        for rec in self:
            if rec.state in ('enforced', 'dismissed', 'exonerated', 'leave_adjusted', 'hr_refused'):
                raise UserError(_('Preservation Policy Violation: Finalized attendance case %s cannot be deleted.') % rec.name)
            is_creator = bool(rec.create_uid and rec.create_uid.id == user.id)
            if not (self.env.su or is_admin or is_creator):
                raise UserError(_('Permission Denied: You are not authorized to delete attendance case %s.') % rec.name)
        return super().unlink()

    def _post_discuss_dm_to_user(self, recipient_user, html_body, include_action_link=True):
        """Send an instant Odoo Discuss DM and subscribe the recipient to the attendance case."""
        self.ensure_one()
        if not recipient_user or not recipient_user.partner_id:
            return
        try:
            self.sudo().message_subscribe(partner_ids=[recipient_user.partner_id.id])
            sender_partner = self.env.user.partner_id
            target_partner = recipient_user.partner_id
            DiscussChannel = self.env['discuss.channel'].sudo()
            channel = False
            if hasattr(DiscussChannel, '_get_or_create_chat'):
                channel = DiscussChannel.with_user(self.env.user)._get_or_create_chat(
                    partners_to=[target_partner.id]
                )
            elif hasattr(DiscussChannel, 'channel_get'):
                ch_info = DiscussChannel.channel_get(partners_to=[sender_partner.id, target_partner.id])
                ch_id = ch_info.get('id') if isinstance(ch_info, dict) else getattr(ch_info, 'id', False)
                if ch_id:
                    channel = DiscussChannel.browse(ch_id)
            if channel:
                member = self.env['discuss.channel.member'].sudo().search([
                    ('channel_id', '=', channel.id),
                    ('partner_id', '=', target_partner.id),
                ], limit=1)
                if member:
                    m_vals = {'is_pinned': True, 'unpin_dt': False}
                    if 'fold_state' in member._fields and member.fold_state in ('closed', False):
                        m_vals['fold_state'] = 'folded'
                    member.write(m_vals)
                post_body = Markup(html_body) if not isinstance(html_body, Markup) else html_body
                if include_action_link and len(self) == 1 and self.id and 'href=' not in str(post_body):
                    rec_name = getattr(self, 'name', False) or _('Attendance Case')
                    action_url = f"/web#id={self.id}&model={self._name}&view_type=form"
                    post_body = post_body + Markup(
                        f"<p style='margin-top:8px;margin-bottom:2px;'>"
                        f"<a href='{action_url}' style='display:inline-block;background-color:#795548;color:#ffffff;padding:5px 12px;border-radius:4px;text-decoration:none;font-weight:600;font-size:12px;'>"
                        f"👉 Open {rec_name} &amp; Take Action</a></p>"
                    )
                channel.sudo().with_user(self.env.user).message_post(
                    body=post_body,
                    message_type='comment',
                    subtype_xmlid='mail.mt_comment',
                    author_id=sender_partner.id,
                )
            if target_partner.id != sender_partner.id:
                self.env['bus.bus'].sudo()._sendone(target_partner, 'simple_notification', {
                    'title': _('Attendance Discipline Alert (%s)') % (self.name or _('Case')),
                    'message': _('New attendance disciplinary notice requiring attention.'),
                    'type': 'warning',
                    'sticky': False,
                })
        except Exception as e:
            _logger.warning("Failed to dispatch Discuss DM for attendance case: %s", str(e))

    def _notify_initial_routing(self):
        """Send Discuss and Chatter notifications upon attendance case creation."""
        for rec in self:
            emp = rec.sudo().employee_id
            emp_user = emp.user_id if emp else False
            if rec.violation_type == 'absence_dismissal' or rec.punishment_type == 'dismissal' or rec.state == 'director_review':
                partners = [u.partner_id.id for u in (rec.director_id, rec.coach_id, emp_user) if u and u.partner_id]
                is_consecutive_5 = rec.violation_type == 'absence_dismissal'
                header_text = (
                    _('🚨 Dismissal Absence Detected (≥ 5 Consecutive Working Days) — Director Review Required:')
                    if is_consecutive_5 else
                    _('🚨 Repeated Attendance Violation Escalating to Dismissal — Director Review Required:')
                )
                detail_line = (
                    _('• <strong>Unexcused Consecutive Working Days:</strong> %d days (%s)<br/>') % (rec.max_consecutive_days, rec.absent_dates_summary or _('See period'))
                    if is_consecutive_5 else
                    _('• <strong>Occurrence Tier:</strong> #%d (Escalated to Dismissal)<br/>') % (rec.occurrence_count or 1)
                )
                msg = Markup(
                    '<strong>%s</strong><br/>'
                    '• <strong>Case Ref:</strong> %s<br/>'
                    '• <strong>Employee:</strong> %s<br/>'
                    '%s'
                    '• <strong>Applied Schedule:</strong> %s<br/>'
                    '• <strong>Next Step:</strong> %s shall review and forward to POMD for enforcement. '
                    '<em>Note: Prior to POMD enforcement, the employee may convert/cover these absent dates with approved leave.</em>'
                ) % (
                    header_text,
                    rec.name,
                    emp.name if emp else _('Staff'),
                    detail_line,
                    rec.shift_schedule_summary or _('Standard'),
                    rec.director_id.name if rec.director_id else _('Director / Executive Authority'),
                )
                rec.message_post(body=msg, partner_ids=list(set(partners)) if partners else False)
                if rec.director_id:
                    rec._post_discuss_dm_to_user(rec.director_id, msg)
                if emp_user:
                    rec._post_discuss_dm_to_user(emp_user, msg, include_action_link=False)
            else:
                partners = [u.partner_id.id for u in (rec.coach_id, emp_user) if u and u.partner_id]
                v_label = dict(self._fields['violation_type'].selection).get(rec.violation_type, rec.violation_type)
                msg = Markup(_(
                    '<strong>📋 Attendance Breach Initiated — Direct Coach Review Required:</strong><br/>'
                    '• <strong>Case Ref:</strong> %s<br/>'
                    '• <strong>Employee:</strong> %s<br/>'
                    '• <strong>Violation Type:</strong> %s<br/>'
                    '• <strong>Period:</strong> %s to %s<br/>'
                    '• <strong>Action Required:</strong> Direct Coach (%s) may <strong>Enforce Penalty</strong>, '
                    '<strong>Adjust by Leave</strong>, or <strong>Acknowledge / Exonerate</strong> with valid justification.'
                ) % (
                    rec.name,
                    emp.name if emp else _('Staff'),
                    v_label,
                    rec.date_from,
                    rec.date_to,
                    rec.coach_id.name if rec.coach_id else _('Direct Coach'),
                ))
                rec.message_post(body=msg, partner_ids=list(set(partners)) if partners else False)
                if rec.coach_id:
                    rec._post_discuss_dm_to_user(rec.coach_id, msg)
                if emp_user:
                    rec._post_discuss_dm_to_user(emp_user, msg, include_action_link=False)

    # =========================================================================
    # WORKFLOW ACTIONS: >= 5 CONSECUTIVE DAYS DISMISSAL TRACK (Director -> POMD)
    # =========================================================================

    def action_director_send_to_pomd(self):
        """Director reviews >=5 consecutive days unexcused absence and sends it to POMD for dismissal enforcement."""
        for rec in self:
            if not self.env.su and (rec.is_case_employee or not (rec.is_case_director or rec.is_pomd_or_admin)):
                raise UserError(_('Authority Restriction: Only the Directorate Director or POMD/Admin can forward this case to POMD.'))
            if rec.state != 'director_review':
                raise UserError(_('Only cases in Pending Director Review can be forwarded to POMD.'))
            # Re-verify leave coverage before sending to POMD
            rec.action_recheck_leave_coverage(silent=True)
            if rec.state == 'leave_adjusted':
                return

            rec.with_context(force_write=True).write({'state': 'pomd_review'})
            sec_user = self.env['hr.employee'].sudo().get_secretary_user()
            partners = []
            if sec_user and sec_user.partner_id:
                partners.append(sec_user.partner_id.id)
            emp = rec.sudo().employee_id
            if emp and emp.user_id and emp.user_id.partner_id:
                partners.append(emp.user_id.partner_id.id)

            msg = Markup(_(
                '<strong>📤 Forwarded by Director to POMD for Dismissal Enforcement:</strong><br/>'
                '• <strong>Case Ref:</strong> %s<br/>'
                '• <strong>Employee:</strong> %s<br/>'
                '• <strong>Unexcused Consecutive Working Days:</strong> %d days (%s)<br/>'
                '• <strong>Forwarded By:</strong> %s (Directorate Director)<br/>'
                '• <strong>Action Required:</strong> POMD (%s) to verify leave status and execute dismissal enforcement.'
            ) % (
                rec.name,
                emp.name if emp else _('Staff'),
                rec.max_consecutive_days,
                rec.absent_dates_summary or 'N/A',
                self.env.user.name,
                sec_user.name if sec_user else _('POMD Director'),
            ))
            rec.message_post(body=msg, partner_ids=list(set(partners)) if partners else False)
            if sec_user:
                rec._post_discuss_dm_to_user(sec_user, msg)

    def action_open_dismissal_signoff_wizard(self):
        """Open the digital sign-off and enforcement modal popup for attendance dismissal."""
        self.ensure_one()
        if not self.env.su and (self.is_case_employee or not self.is_pomd_or_admin):
            raise UserError(_('Authority Restriction: Only POMD or HR Administration can execute attendance dismissal sign-off.'))
        if self.state != 'pomd_review':
            raise UserError(_('Dismissal sign-off can only be executed when the case is in Pending POMD Review.'))
        return {
            'name': _('Official Dismissal Digital Sign-Off & Separation'),
            'type': 'ir.actions.act_window',
            'res_model': 'discipline.signoff.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_attendance_case_id': self.id,
                'default_action_type': 'attendance_dismissal',
                'default_notice_language': self.notice_language or 'amharic',
            }
        }

    def action_pomd_enforce_dismissal(self):
        """POMD enforces dismissal for >= 5 consecutive working days unexcused absence after verifying no leave covers the absence."""
        for rec in self:
            if rec.state not in ('pomd_review', 'director_review'):
                raise UserError(_('Case must be in Pending POMD Enforcement to enforce dismissal.'))
            if not rec.is_pomd_or_admin:
                raise UserError(_('Authority Restriction: Only POMD or HR Administrator can enforce attendance dismissal.'))

            # Check if employee covered the absence with leave before enforcement
            rec.action_recheck_leave_coverage(silent=True)
            if rec.state != 'pomd_review' and rec.max_consecutive_days < 5:
                raise UserError(_(
                    'Leave Coverage Detected: The employee has covered absent days with leave, reducing consecutive unexcused days below the 5-day dismissal threshold.'
                ))

            today = fields.Date.context_today(self)
            rec.with_context(force_write=True).write({
                'state': 'enforced',
                'punishment_type': 'dismissal',
                'enforced_by_id': self.env.user.id,
                'enforced_date': today,
                'deduction_status': 'not_applicable',
            })

            # Execute employee dismissal & separation
            emp = rec.employee_id.sudo()
            if emp:
                write_vals = {
                    'active': False,
                    'active_disciplinary_action': True,
                    'is_ineligible_for_promotion_transfer': True,
                    'last_disciplinary_date': today,
                }
                departure_reason = self.env.ref('hr.departure_fired', raise_if_not_found=False)
                if departure_reason and 'departure_reason_id' in emp._fields:
                    write_vals['departure_reason_id'] = departure_reason.id
                if 'departure_date' in emp._fields:
                    write_vals['departure_date'] = today
                if 'departure_description' in emp._fields:
                    write_vals['departure_description'] = _(
                        'Dismissed under Attendance Disciplinary Case %s (≥5 consecutive unexcused working days) on %s.'
                    ) % (rec.name, today)
                emp.with_context(no_leave_resource_calendar_update=True).write(write_vals)
                if emp.user_id:
                    emp.user_id.sudo().write({'active': False})

                # Archive employment version/contract (hr_version) for dismissed employee
                if self.env['discipline.case'].sudo()._archive_employee_hr_versions(emp):
                    rec.message_post(body=_('Employment version/contract (hr_version) archived following attendance dismissal for %s.') % emp.name)

                Separation = self.env.get('hr.separation') or self.env.get('employee.separation')
                if Separation:
                    Separation.sudo().create({
                        'employee_id': emp.id,
                        'separation_type': 'dismissal',
                        'reason': _('Attendance Dismissal (≥5 consecutive unexcused working days) under Case %s.') % rec.name,
                    })

            msg = Markup(_(
                '<strong>⚖️ Attendance Dismissal Enforced by POMD:</strong><br/>'
                '• <strong>Case Ref:</strong> %s<br/>'
                '• <strong>Employee:</strong> %s<br/>'
                '• <strong>Enforced By:</strong> %s (POMD)<br/>'
                '• <strong>Decision:</strong> Summary Dismissal for ≥ 5 consecutive working days unexcused absence. Employee profile archived and system access deactivated.'
            ) % (rec.name, rec.sudo().employee_id.name if rec.sudo().employee_id else _('Staff'), self.env.user.name))
            rec.message_post(body=msg)

            # Dispatch official dismissal email notice with signed PDF
            try:
                pdf_report = 'discipline_management.action_report_attendance_warning_letter'
                rec._send_discipline_official_email(
                    event_type='dismissal',
                    recipient_employee=rec.employee_id,
                    cc_employees=[rec.coach_id, rec.director_id.employee_id if rec.director_id else False],
                    pdf_report_xmlid=pdf_report,
                )
            except Exception as e:
                _logger.warning("Could not dispatch attendance dismissal email (%s)", type(e).__name__)

    def action_resend_official_email(self):
        """Manually re-dispatch the official branded email notice and PDF attachment."""
        self.ensure_one()
        pdf_report = 'discipline_management.action_report_attendance_warning_letter'
        success = self._send_discipline_official_email(
            event_type='dismissal' if self.punishment_type == 'dismissal' else 'enforce',
            recipient_employee=self.employee_id,
            cc_employees=[self.coach_id],
            pdf_report_xmlid=pdf_report,
            force=True,
        )
        if success:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Notice Resent'),
                    'message': _('Official attendance email notice and signed PDF successfully resent.'),
                    'type': 'success',
                    'sticky': False,
                }
            }

    # =========================================================================
    # LEAVE CONVERSION / ADJUSTMENT (Employee / Coach / Director / POMD)
    # =========================================================================

    def action_open_leave_adjustment_wizard(self):
        """Open wizard to convert absent days to leave or link an approved/submitted hr.leave record prior to enforcement."""
        self.ensure_one()
        if self.state in ('enforced', 'leave_adjusted', 'exonerated', 'hr_refused'):
            raise UserError(_('Leave adjustment is only available before the case is enforced or closed.'))
        return {
            'name': _('Convert / Adjust Absent Days by Leave — %s') % self.name,
            'type': 'ir.actions.act_window',
            'res_model': 'discipline.attendance.action.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_action_type': 'adjust_leave',
                'default_attendance_case_ids': [(6, 0, self.ids)],
                'default_employee_id': self.employee_id.id,
                'default_leave_date_from': self.date_from,
                'default_leave_date_to': self.date_to,
                'default_leave_id': self.leave_id.id if self.leave_id else False,
            },
        }

    def action_recheck_leave_coverage(self, silent=False):
        """Cross-check Attendance Management for manager acknowledgments and Time Off for approved leaves.
        Automatically exonerates or converts the case if the absent dates are verified as cleared.
        """
        Leave = self.env['hr.leave'].sudo()
        AttModel = self.env['hr.attendance'].sudo()
        notification = None

        for rec in self:
            rec = rec.with_context(force_write=True)
            if rec.state in ('enforced', 'leave_adjusted', 'exonerated', 'hr_refused'):
                continue
            emp = rec.employee_id.sudo()
            if not emp:
                continue

            # Check if linked leave is still pending approval
            if rec.leave_id:
                lv = rec.leave_id
                lv_status = getattr(lv, 'leave_request_status', False)
                if lv.state not in ('validate', 'validate1') and lv_status != 'approved':
                    if not silent:
                        raise UserError(_(
                            'Linked Leave Request "%s" is pending Coach/Manager approval. '
                            'The attendance case will close automatically once the Coach approves it.'
                        ) % lv.display_name)
                    continue

            # Find validated or linked leaves overlapping the period
            domain = [
                ('employee_id', '=', emp.id),
                ('date_from', '<=', rec.date_to + timedelta(days=1)),
                ('date_to', '>=', rec.date_from),
            ]
            if rec.leave_id:
                domain = [('id', '=', rec.leave_id.id)]
            else:
                domain.append(('state', 'in', ['validate', 'validate1']))

            leaves = Leave.search(domain)
            leave_dates = set()
            for lv in leaves:
                l_start = max(rec.date_from, lv.date_from.date() if hasattr(lv.date_from, 'date') else lv.date_from)
                l_end = min(rec.date_to, lv.date_to.date() if hasattr(lv.date_to, 'date') else lv.date_to)
                cur_d = l_start
                while cur_d <= l_end:
                    leave_dates.add(cur_d)
                    cur_d += timedelta(days=1)

            # Recompute unexcused dates using shift-aware schedule
            work_days, _is_shift, _sched_label = AttModel._get_employee_scheduled_work_days(emp, rec.date_from, rec.date_to)
            
            # Query attendance records in the window
            dt_from_min = datetime.combine(rec.date_from, time.min)
            dt_to_max = datetime.combine(rec.date_to, time.max)
            atts = AttModel.search([
                ('employee_id', '=', emp.id),
                '|',
                '&', ('check_in', '>=', dt_from_min), ('check_in', '<=', dt_to_max),
                '&', ('work_date', '>=', rec.date_from), ('work_date', '<=', rec.date_to),
            ])

            checkin_dates = set()
            ack_dates = set()
            for a in atts:
                d = a.check_in.date() if a.check_in else getattr(a, 'work_date', False)
                if d:
                    is_ack = bool(
                        getattr(a, 'is_acknowledged', False) or
                        getattr(a, 'in_mode', '') == 'acknowledged' or
                        getattr(a, 'out_mode', '') == 'acknowledged' or
                        getattr(a, 'acknowledged_by', False) or
                        getattr(a, 'check_in_status', '') == 'Acknowledged Lateness'
                    )
                    has_real_checkin = bool(a.check_in and getattr(a, 'in_mode', '') != 'absent')
                    if is_ack:
                        ack_dates.add(d)
                    if has_real_checkin:
                        checkin_dates.add(d)

            # Cleared dates include valid punches, manager-acknowledged dates, and approved leaves
            cleared_dates = checkin_dates | ack_dates | leave_dates
            remaining_absent = [d for d in work_days if d not in cleared_dates]
            max_consec = AttModel._compute_max_consecutive_work_days(remaining_absent, work_days)

            covered_count = max(0, (rec.absent_days_count or len(work_days)) - len(remaining_absent))
            if leaves:
                rec.write({
                    'leave_id': leaves[0].id,
                    'covered_leave_days': covered_count,
                })

            today = fields.Date.context_today(rec)

            if not remaining_absent or (rec.violation_type == 'late' and (rec.leave_id or ack_dates)):
                # Distinguish between Manager Attendance Acknowledgment vs Leave Adjustment
                if ack_dates and not leave_dates and not rec.leave_id:
                    # 100% Cleared via Manager Attendance Acknowledgment
                    rec.write({
                        'state': 'exonerated',
                        'punishment_type': 'exonerate',
                        'penalty_percentage': 0.0,
                        'fine_days': 0.0,
                        'absent_days_count': 0,
                        'max_consecutive_days': 0,
                        'covered_leave_days': 0,
                        'deduction_status': 'cancelled',
                        'exonerated_by_id': self.env.user.id,
                        'exonerated_date': today,
                        'justification_reason': _(
                            'Automated Exoneration: All absent dates (%s to %s) verified as officially acknowledged by Manager in Attendance Management.'
                        ) % (rec.date_from.strftime('%b %d, %Y') if rec.date_from else '', rec.date_to.strftime('%b %d, %Y') if rec.date_to else ''),
                    })
                    rec.message_post(body=Markup(_(
                        '<strong>🛡️ Case Automatically Exonerated by Manager Attendance Acknowledgment:</strong><br/>'
                        '• <strong>Verified Acknowledged Dates:</strong> %s<br/>'
                        '• <strong>Acknowledged By:</strong> %s<br/>'
                        '• <strong>Outcome:</strong> Closed with zero disciplinary penalty.'
                    ) % (
                        ', '.join(d.strftime('%b %d, %Y') for d in sorted(ack_dates or work_days)),
                        self.env.user.name,
                    )))
                    notification = {
                        'type': 'ir.actions.client',
                        'tag': 'display_notification',
                        'params': {
                            'title': _('Case Automatically Exonerated'),
                            'message': _('Manager attendance acknowledgment verified for all dates. Case exonerated with 0 penalty.'),
                            'type': 'success',
                            'sticky': False,
                        }
                    }
                elif leaves or leave_dates:
                    # Cleared via Approved Leave
                    rec.write({
                        'state': 'leave_adjusted',
                        'punishment_type': 'leave_adjusted',
                        'penalty_percentage': 0.0,
                        'fine_days': 0.0,
                        'covered_leave_days': covered_count or rec.absent_days_count,
                        'deduction_status': 'cancelled',
                        'exonerated_by_id': self.env.user.id,
                        'exonerated_date': today,
                    })
                    rec.message_post(body=Markup(_(
                        '<strong>✅ Case Adjusted by Leave &amp; Closed:</strong><br/>'
                        'Absent dates are fully covered by Leave record <strong>%s</strong>. Zero disciplinary penalty applied.'
                    ) % (leaves[0].display_name if leaves else 'Approved Time Off',)))
                    notification = {
                        'type': 'ir.actions.client',
                        'tag': 'display_notification',
                        'params': {
                            'title': _('Converted to Leave'),
                            'message': _('Approved leave verified for all dates. Case converted to leave with 0 penalty.'),
                            'type': 'success',
                            'sticky': False,
                        }
                    }
                else:
                    # Cleared via existing punches / attendance
                    rec.write({
                        'state': 'exonerated',
                        'punishment_type': 'exonerate',
                        'penalty_percentage': 0.0,
                        'fine_days': 0.0,
                        'absent_days_count': 0,
                        'max_consecutive_days': 0,
                        'covered_leave_days': 0,
                        'deduction_status': 'cancelled',
                        'exonerated_by_id': self.env.user.id,
                        'exonerated_date': today,
                        'justification_reason': _('Absence dates regularized by verified Attendance records.'),
                    })
                    rec.message_post(body=Markup(_(
                        '<strong>🛡️ Case Regularized by Attendance Records &amp; Closed:</strong><br/>'
                        'Attendance verified for all previously flagged dates. Zero disciplinary penalty applied.'
                    )))
                    notification = {
                        'type': 'ir.actions.client',
                        'tag': 'display_notification',
                        'params': {
                            'title': _('Case Regularized & Closed'),
                            'message': _('Attendance verified for all dates. Case regularized with 0 penalty.'),
                            'type': 'success',
                            'sticky': False,
                        }
                    }
                # Cancel pending payroll penalty lines
                pending_pens = rec.payroll_penalty_ids.sudo().filtered(lambda p: p.state == 'pending')
                if pending_pens:
                    pending_pens.write({'state': 'cancelled'})

            elif rec.violation_type == 'absence_dismissal' and max_consec < 5:
                new_vtype = 'absence_prolonged' if max_consec >= 3 else 'absence_minor'
                sev_l2 = self.env.ref('discipline_management.severity_level_2', raise_if_not_found=False)
                sev_l4 = self.env.ref('discipline_management.severity_level_4', raise_if_not_found=False)
                new_sev = sev_l2 if max_consec >= 3 else sev_l4
                off_prolonged = self.env['discipline.offense'].search([('name', '=ilike', '%Prolonged%')], limit=1)
                off_unexcused = self.env['discipline.offense'].search([('name', '=ilike', '%Unexcused Absence from Duty%')], limit=1)
                new_off = off_prolonged if max_consec >= 3 else off_unexcused
                rec.write({
                    'violation_type': new_vtype,
                    'severity_level_id': new_sev.id if new_sev else False,
                    'offense_id': new_off.id if new_off else False,
                    'max_consecutive_days': max_consec,
                    'absent_days_count': len(remaining_absent),
                    'absent_dates_summary': ', '.join(d.strftime('%Y-%m-%d') for d in remaining_absent),
                    'state': 'coach_review',
                })
                rec._compute_occurrence_count()
                rec._compute_sanction_details()
                clear_src = _('Leave record %s') % leaves[0].display_name if leaves else _('Manager Attendance Acknowledgment')
                msg = _(
                    '<strong>🔄 Partial Coverage Applied — Downgraded to Coach Review:</strong><br/>'
                    '%s reduced consecutive unexcused days to <strong>%d day(s)</strong> (below the 5-day dismissal threshold). '
                    'Routed to Direct Coach (%s) for review.'
                ) % (clear_src, max_consec, rec.coach_id.name if rec.coach_id else _('Coach'))
                rec.message_post(body=Markup(msg))
                notification = {
                    'type': 'ir.actions.client',
                    'tag': 'display_notification',
                    'params': {
                        'title': _('Partial Coverage — Downgraded'),
                        'message': _('Consecutive unexcused days reduced to %d. Downgraded to Coach Review.') % max_consec,
                        'type': 'info',
                        'sticky': False,
                    }
                }

            elif rec.violation_type == 'absence_dismissal' and max_consec >= 5:
                rec.write({
                    'max_consecutive_days': max_consec,
                    'absent_days_count': len(remaining_absent),
                    'absent_dates_summary': ', '.join(d.strftime('%Y-%m-%d') for d in remaining_absent),
                })
                target_stage = 'Directorate Director' if rec.state == 'director_review' else 'POMD'
                clear_src = _('Leave record %s') % leaves[0].display_name if leaves else _('Attendance Regularization')
                msg = _(
                    '<strong>⚠️ Partial Coverage Applied — Dismissal Threshold Still Exceeded:</strong><br/>'
                    '%s was applied, but <strong>%d consecutive unexcused working day(s)</strong> remain '
                    '(still meeting or exceeding the 5-day dismissal threshold). Case remains in %s review.'
                ) % (clear_src, max_consec, target_stage)
                rec.message_post(body=Markup(msg))
                notification = {
                    'type': 'ir.actions.client',
                    'tag': 'display_notification',
                    'params': {
                        'title': _('Dismissal Threshold Still Exceeded'),
                        'message': _('%d consecutive unexcused days remain. Case remains in %s review.') % (max_consec, target_stage),
                        'type': 'warning',
                        'sticky': True,
                    }
                }

            else:
                initial_count = rec.absent_days_count or len(work_days)
                write_vals = {
                    'max_consecutive_days': max_consec,
                    'absent_days_count': len(remaining_absent),
                    'absent_dates_summary': ', '.join(d.strftime('%Y-%m-%d') for d in remaining_absent),
                }

                # Dynamic de-escalation: If prolonged absence is reduced to 1-2 days
                if rec.violation_type == 'absence_prolonged' and max_consec < 3 and len(remaining_absent) <= 2:
                    sev_l4 = self.env.ref('discipline_management.severity_level_4', raise_if_not_found=False)
                    off_unexcused = self.env['discipline.offense'].search([('name', '=ilike', '%Unexcused Absence from Duty%')], limit=1)
                    write_vals.update({
                        'violation_type': 'absence_minor',
                        'severity_level_id': sev_l4.id if sev_l4 else False,
                        'offense_id': off_unexcused.id if off_unexcused else False,
                    })

                rec.write(write_vals)
                rec._compute_occurrence_count()
                rec._compute_sanction_details()
                if len(remaining_absent) < initial_count:
                    clear_src = _('Leave record %s') % leaves[0].display_name if leaves else _('Manager Attendance Acknowledgment')
                    msg = _(
                        '<strong>ℹ️ Partial Coverage Applied:</strong><br/>'
                        '%s was applied. Remaining unexcused days: <strong>%d day(s)</strong>.'
                    ) % (clear_src, len(remaining_absent))
                    rec.message_post(body=Markup(msg))
                    notification = {
                        'type': 'ir.actions.client',
                        'tag': 'display_notification',
                        'params': {
                            'title': _('Partial Coverage Applied'),
                            'message': _('Remaining unexcused days reduced to %d.') % len(remaining_absent),
                            'type': 'info',
                            'sticky': False,
                        }
                    }
                else:
                    # 0 dates acknowledged and 0 leaves
                    notification = {
                        'type': 'ir.actions.client',
                        'tag': 'display_notification',
                        'params': {
                            'title': _('No Acknowledgment or Leave Found'),
                            'message': _(
                                'No manager attendance acknowledgment or approved leave was found for the absent dates (%s to %s). '
                                'To exonerate this case, the manager must first acknowledge the attendance record in Attendance Management or approve a leave request.'
                            ) % (
                                rec.date_from.strftime('%b %d, %Y') if rec.date_from else '',
                                rec.date_to.strftime('%b %d, %Y') if rec.date_to else ''
                            ),
                            'type': 'warning',
                            'sticky': True,
                        }
                    }

        if not silent and len(self) == 1 and notification:
            return notification

    def action_coach_approve_leave_adjustment(self):
        """Allow Direct Coach / Line Manager / Director / POMD to approve the employee's submitted leave request directly from the attendance case."""
        self.ensure_one()
        user = self.env.user
        emp = self.employee_id
        is_emp = bool(emp and (emp.user_id == user or emp.id in user.employee_ids.ids))
        if is_emp and not (user.has_group('discipline_management.group_discipline_admin') or user._is_admin()):
            raise UserError(_("You cannot approve your own leave adjustment. Your Direct Coach or Line Manager must approve it."))
        if not self.env.su and not (self.is_case_coach or self.is_case_director or self.is_pomd_or_admin):
            raise UserError(_("Authority Restriction: Only the Direct Coach, Director, or POMD/Admin can approve this leave adjustment."))
        if self.state not in ('coach_review', 'director_review', 'pomd_review'):
            raise UserError(_("Leave adjustment can only be approved on pending attendance cases."))

        if not self.leave_id:
            raise UserError(_("No linked leave request found to approve."))

        leave = self.leave_id.sudo().with_user(SUPERUSER_ID).with_context(
            leave_fast_create=True,
            leave_skip_state_check=True,
            leave_skip_date_check=True,
            mail_create_nolog=True,
            tracking_disable=True,
        )
        try:
            if hasattr(leave, 'action_approve') and leave.state not in ('validate', 'validate1'):
                leave.action_approve()
            if leave.state not in ('validate', 'validate1') or getattr(leave, 'leave_request_status', False) != 'approved':
                leave.write({
                    'leave_request_status': 'approved',
                    'state': 'validate',
                })
        except Exception:
            leave.write({
                'leave_request_status': 'approved',
                'state': 'validate',
            })

        # Mark any pending approval activities on this case as done
        activity_type = self.env.ref('mail.mail_activity_data_todo', raise_if_not_found=False)
        case_activities = getattr(self, 'activity_ids', self.env['mail.activity'])
        if case_activities:
            pending = case_activities.filtered(lambda a: (activity_type and a.activity_type_id == activity_type) or (a.summary and 'Leave Adjustment' in a.summary))
            if pending:
                try:
                    pending.action_feedback(feedback=_("Leave adjustment approved by %s.") % user.name)
                except Exception:
                    pass

        # Close the case with zero penalty
        self.with_context(force_write=True).write({
            'state': 'leave_adjusted',
            'punishment_type': 'leave_adjusted',
            'penalty_percentage': 0.0,
            'fine_days': 0.0,
            'covered_leave_days': self.absent_days_count,
            'deduction_status': 'cancelled',
            'exonerated_by_id': user.id,
            'exonerated_date': fields.Date.context_today(self),
        })
        pending_pens = self.payroll_penalty_ids.sudo().filtered(lambda p: p.state == 'pending')
        if pending_pens:
            pending_pens.write({'state': 'cancelled'})

        self.message_post(body=Markup(_(
            '<strong>✅ Leave Adjustment Approved by Coach (%s):</strong><br/>'
            '• Leave Request <strong>%s</strong> approved.<br/>'
            '• %.1f absent days covered and deducted from leave balance.<br/>'
            '• Attendance case closed with zero penalty.'
        ) % (user.name, leave.display_name or f"LR-{leave.id}", self.absent_days_count)))

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Leave Adjustment Approved'),
                'message': _('Leave Request %s approved successfully. Case closed with zero penalty.') % (leave.display_name or f"LR-{leave.id}"),
                'type': 'success',
                'sticky': False,
            }
        }

    # =========================================================================
    # DIRECT COACH ACTIONS (Minor / Prolonged Attendance Cases)
    # =========================================================================

    def action_open_exonerate_wizard(self):
        """Open wizard for Direct Coach to acknowledge/exonerate one or more attendance cases with justification."""
        for rec in self:
            if not self.env.su and (rec.is_case_employee or not (rec.can_coach_act or rec.is_case_director or rec.is_pomd_or_admin)):
                raise UserError(_('Authority Restriction: You are not authorized to exonerate attendance case %s.') % rec.name)
            if rec.state not in ('coach_review', 'director_review'):
                raise UserError(_('Only pending attendance cases can be exonerated.'))
        return {
            'name': _('Acknowledge / Exonerate Attendance Case(s)'),
            'type': 'ir.actions.act_window',
            'res_model': 'discipline.attendance.action.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_action_type': 'coach_exonerate',
                'default_attendance_case_ids': [(6, 0, self.ids)],
            },
        }

    def _regularize_attendance_records(self):
        """When an attendance case is acknowledged/exonerated by Coach/Manager,
        regularize the underlying attendance records in hr.attendance so they reflect
        Manager Acknowledged (is_acknowledged = True).
        """
        AttModel = self.env['hr.attendance'].sudo()
        ReasonModel = self.env['hr.attendance.reason'].sudo() if 'hr.attendance.reason' in self.env else None

        reason_rec = False
        if ReasonModel is not None:
            reason_rec = ReasonModel.search([('code', '=', 'DISCIPLINE_EXONERATION')], limit=1)
            if not reason_rec:
                try:
                    reason_rec = ReasonModel.create({
                        'name': 'Discipline Case Acknowledgment / Exoneration',
                        'code': 'DISCIPLINE_EXONERATION',
                        'action_type': 'both',
                    })
                except Exception:
                    reason_rec = ReasonModel.search([], limit=1)

        for rec in self:
            emp = rec.employee_id
            if not emp:
                continue

            writer_id = self.env.user.id

            if rec.violation_type in ('absence_minor', 'absence_prolonged', 'absence_dismissal'):
                dates_to_regularize = set()
                if rec.absent_dates_summary:
                    for part in rec.absent_dates_summary.replace(',', ' ').split():
                        try:
                            dates_to_regularize.add(datetime.strptime(part.strip(), '%Y-%m-%d').date())
                        except Exception:
                            pass
                if not dates_to_regularize and rec.date_from and rec.date_to:
                    cur = rec.date_from
                    while cur <= rec.date_to:
                        dates_to_regularize.add(cur)
                        cur += timedelta(days=1)

                for d in dates_to_regularize:
                    dt_min = datetime.combine(d, time.min)
                    dt_max = datetime.combine(d, time.max)
                    existing_atts = AttModel.search([
                        ('employee_id', '=', emp.id),
                        '|',
                        '&', ('check_in', '>=', dt_min), ('check_in', '<=', dt_max),
                        ('work_date', '=', d),
                    ])
                    ack_vals = {
                        'is_acknowledged': True,
                        'acknowledged_by': writer_id,
                        'acknowledged_date': fields.Datetime.now(),
                        'in_mode': 'acknowledged',
                        'out_mode': 'acknowledged',
                        'check_in_status': 'Acknowledged Check-In',
                        'check_out_status': 'Acknowledged Check-Out',
                        'regularization': True,
                    }
                    if reason_rec:
                        ack_vals['attendance_reason_ids'] = [(4, reason_rec.id)]

                    if existing_atts:
                        for a in existing_atts:
                            upd_vals = dict(ack_vals)
                            if not a.check_in:
                                upd_vals['check_in'] = datetime.combine(d, time(5, 0, 0))
                            if not a.check_out:
                                upd_vals['check_out'] = datetime.combine(d, time(14, 0, 0))
                            a.with_context(skip_sync_discipline=True, skip_ack_hierarchy_check=True).write(upd_vals)
                    else:
                        create_vals = dict(ack_vals)
                        create_vals.update({
                            'employee_id': emp.id,
                            'check_in': datetime.combine(d, time(5, 0, 0)),
                            'check_out': datetime.combine(d, time(14, 0, 0)),
                            'work_date': d,
                        })
                        AttModel.with_context(skip_sync_discipline=True, skip_ack_hierarchy_check=True, skip_duplicate_check=True).create(create_vals)

            elif rec.violation_type in ('late', 'tardiness_minor', 'tardiness_excessive'):
                date_start = rec.date_from or rec.incident_date
                date_stop = rec.date_to or rec.incident_date
                dt_min = datetime.combine(date_start, time.min)
                dt_max = datetime.combine(date_stop, time.max)
                late_atts = AttModel.search([
                    ('employee_id', '=', emp.id),
                    '|',
                    '&', ('check_in', '>=', dt_min), ('check_in', '<=', dt_max),
                    '&', ('work_date', '>=', date_start), ('work_date', '<=', date_stop),
                ])
                if late_atts:
                    vals = {
                        'is_acknowledged': True,
                        'acknowledged_by': writer_id,
                        'acknowledged_date': fields.Datetime.now(),
                        'acknowledged_late': 0.0,
                        'late_time_hour': 0.0,
                        'check_in_status': 'Acknowledged Lateness',
                    }
                    if reason_rec:
                        vals['attendance_reason_ids'] = [(4, reason_rec.id)]
                    late_atts.with_context(skip_sync_discipline=True, skip_ack_hierarchy_check=True).write(vals)

            elif rec.violation_type == 'force_checkout':
                date_start = rec.date_from or rec.incident_date
                date_stop = rec.date_to or rec.incident_date
                dt_min = datetime.combine(date_start, time.min)
                dt_max = datetime.combine(date_stop, time.max)
                force_atts = AttModel.search([
                    ('employee_id', '=', emp.id),
                    '|',
                    '&', ('check_in', '>=', dt_min), ('check_in', '<=', dt_max),
                    '&', ('work_date', '>=', date_start), ('work_date', '<=', date_stop),
                ])
                if force_atts:
                    vals = {
                        'is_acknowledged': True,
                        'acknowledged_by': writer_id,
                        'acknowledged_date': fields.Datetime.now(),
                        'out_mode': 'acknowledged',
                        'check_out_status': 'Acknowledged Check-Out',
                    }
                    if reason_rec:
                        vals['attendance_reason_ids'] = [(4, reason_rec.id)]
                    force_atts.with_context(skip_sync_discipline=True, skip_ack_hierarchy_check=True).write(vals)

    def action_coach_exonerate(self, justification=None):
        """Direct Coach acknowledges/exonerates the attendance breach with valid justification."""
        today = fields.Date.context_today(self)
        for rec in self:
            if not self.env.su and (rec.is_case_employee or not (rec.can_coach_act or rec.is_case_director or rec.is_pomd_or_admin)):
                raise UserError(_('Authority Restriction: You are not authorized to exonerate attendance case %s.') % rec.name)
            if rec.state not in ('coach_review', 'director_review'):
                raise UserError(_('Only pending attendance cases can be exonerated.'))
            reason = justification or rec.justification_reason
            if not reason:
                raise UserError(_('Please provide a valid justification reason before exonerating the attendance case.'))
            rec.with_context(force_write=True).write({
                'state': 'exonerated',
                'punishment_type': 'exonerate',
                'penalty_percentage': 0.0,
                'fine_days': 0.0,
                'justification_reason': reason,
                'deduction_status': 'cancelled',
                'exonerated_by_id': self.env.user.id,
                'exonerated_date': today,
            })
            # Cancel any pending payroll penalty lines
            pending_pens = rec.payroll_penalty_ids.sudo().filtered(lambda p: p.state == 'pending')
            if pending_pens:
                pending_pens.write({'state': 'cancelled'})
            # Regularize the corresponding attendance records
            rec._regularize_attendance_records()
            rec.message_post(body=Markup(_(
                '<strong>✅ Attendance Case Acknowledged / Exonerated by Direct Coach (%s):</strong><br/>'
                '• <strong>Justification:</strong> %s<br/>'
                '• <strong>Outcome:</strong> Closed with zero penalty and attendance records regularized.'
            ) % (self.env.user.name, reason)))

    def action_load_saved_signature(self):
        """Load the user's previously saved master digital signature onto this case."""
        self.ensure_one()
        user = self.env.user
        sig = user.get_effective_digital_signature()
        if not sig:
            # Fall back to user's latest signed case
            prev_case = self.env['discipline.case'].sudo().search([
                ('signatory_signature', '!=', False),
                '|', ('initiator_id', '=', user.id), ('create_uid', '=', user.id)
            ], order='id desc', limit=1)
            if prev_case and prev_case.signatory_signature:
                sig = prev_case.signatory_signature
                try:
                    user.save_effective_digital_signature(sig)
                except Exception:
                    pass
        if not sig:
            raise UserError(_("No saved signature found for %s. Please draw your signature on the canvas and click Save.") % user.name)
        self.sudo().write({'signatory_signature': sig})
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Master Signature Loaded'),
                'message': _('Your master digital signature has been loaded onto this case.'),
                'type': 'success',
                'sticky': False,
            }
        }

    def action_save_as_default_signature(self):
        """Save the signature currently on the case into employee master & user profile."""
        self.ensure_one()
        if not self.signatory_signature:
            raise UserError(_("Please draw or upload a signature on the canvas first."))
        self.env.user.save_effective_digital_signature(self.signatory_signature)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Master Signature Saved'),
                'message': _('Your digital signature has been saved to your Employee Master profile and will be available across the system.'),
                'type': 'success',
                'sticky': False,
            }
        }

    def action_coach_enforce(self):
        """Open the digital signature & enforcement modal popup when manager clicks Enforce Penalty."""
        if not self:
            return
        for rec in self:
            if not self.env.su and (rec.is_case_employee or not (rec.can_coach_act or rec.is_case_director or rec.is_pomd_or_admin)):
                raise UserError(_('Authority Restriction: You are not authorized to enforce attendance case %s.') % rec.name)
        dismissal_cases = self.filtered(lambda c: c.violation_type == 'absence_dismissal' or c.punishment_type == 'dismissal')
        if dismissal_cases:
            raise UserError(_(
                'Dismissal-level attendance cases cannot be enforced by the Direct Coach. '
                'They must be reviewed by the Director / Executive Authority and enforced by POMD.'
            ))
        invalid_cases = self.filtered(lambda c: c.state not in ('coach_review', 'director_review'))
        if invalid_cases:
            raise UserError(_('Only pending attendance cases can be enforced.'))

        first_case = self[0]

        return {
            'name': _('Enforce Sanction & Sign Official Notice'),
            'type': 'ir.actions.act_window',
            'res_model': 'discipline.attendance.enforce.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_case_id': first_case.id,
                'default_case_ids': [(6, 0, self.ids)],
                'default_coach_hearing_notes': first_case.coach_hearing_notes or '',
            }
        }

    def _execute_coach_enforce(self, signature=None, hearing_notes=None):
        """Direct Coach enforces the attendance disciplinary sanction and schedules immediate payroll deduction if applicable."""
        today = fields.Date.context_today(self)
        target_month = str(today.month)
        for rec in self:
            if not self.env.su and (rec.is_case_employee or not (rec.can_coach_act or rec.is_case_director or rec.is_pomd_or_admin)):
                raise UserError(_('Authority Restriction: You are not authorized to enforce attendance case %s.') % rec.name)
            if rec.violation_type == 'absence_dismissal' or rec.punishment_type == 'dismissal':
                raise UserError(_(
                    'Dismissal-level attendance cases cannot be enforced by the Direct Coach. '
                    'They must be reviewed by the Director / Executive Authority and enforced by POMD.'
                ))
            if rec.state not in ('coach_review', 'director_review'):
                raise UserError(_('Only pending attendance cases can be enforced.'))

            effective_sig = signature or rec.signatory_signature or self.env.user.get_effective_digital_signature()
            if not effective_sig or len(effective_sig) < 50:
                raise UserError(_(
                    "Mandatory Digital Signature Required:\n\n"
                    "Enforcing an attendance disciplinary decision without a digital signature is prevented.\n"
                    "Please draw your digital signature before confirming."
                ))

            write_vals = {'signatory_signature': effective_sig}
            if hearing_notes is not None:
                write_vals['coach_hearing_notes'] = hearing_notes
            rec.write(write_vals)

            # Auto-persist signature to employee master & user profile
            try:
                self.env.user.save_effective_digital_signature(effective_sig)
            except Exception:
                pass

            has_financial = (not rec.is_managerial and rec.penalty_percentage > 0.0) or (rec.is_managerial and rec.fine_days > 0.0)
            validity_map = {
                'verbal_warning': 30,
                'first_warning_penalty': 90,
                'second_warning_penalty': 180,
                'final_warning_penalty': 365,
            }
            v_duration = validity_map.get(rec.punishment_type, 180)
            rec.with_context(force_write=True).write({
                'state': 'enforced',
                'enforced_by_id': self.env.user.id,
                'enforced_date': today,
                'payroll_month': target_month,
                'active_duration_days': v_duration,
                'deduction_status': 'scheduled' if has_financial else 'not_applicable',
            })

            emp = rec.sudo().employee_id
            if emp:
                emp.with_context(no_leave_resource_calendar_update=True).write({
                    'active_disciplinary_action': True,
                    'disciplinary_warning_count': emp.disciplinary_warning_count + 1,
                    'last_disciplinary_date': today,
                })

            if has_financial:
                rec._schedule_attendance_payroll_penalty()

            # 1. Render and store Official Signed PDF Notice Letter on the case in base64
            pdf_data = False
            filename = f"Attendance_Notice_{(rec.name or 'Notice').replace('/', '_')}.pdf"
            try:
                pdf_data, _report_format = self.env['ir.actions.report'].sudo()._render_qweb_pdf(
                    'discipline_management.action_report_attendance_warning_letter',
                    res_ids=rec.ids
                )
            except Exception as e:
                _logger.warning("Could not auto-render attendance notice letter PDF: %s", e)

            if pdf_data:
                rec.with_context(force_write=True).write({
                    'notice_letter_pdf': base64.b64encode(pdf_data),
                    'notice_letter_filename': filename,
                })

            emp_user = emp.user_id if emp else False
            eff_lang = rec.notice_language or self.env['ir.config_parameter'].sudo().get_param('discipline.default_notice_language', 'amharic')
            p_label = rec.get_punishment_display_text_amharic() if eff_lang != 'english' else dict(self._fields['punishment_type'].selection).get(rec.punishment_type, rec.punishment_type)
            msg = Markup(_(
                '<strong>⚠️ Attendance Disciplinary Sanction Enforced by Direct Coach:</strong><br/>'
                '• <strong>Case Ref:</strong> %s<br/>'
                '• <strong>Employee:</strong> %s<br/>'
                '• <strong>Enforced Measure:</strong> %s<br/>'
                '• <strong>Enforced By:</strong> %s'
            ) % (rec.name, emp.name if emp else _('Staff'), p_label, self.env.user.name))
            if rec.coach_hearing_notes:
                msg += Markup(_('<br/>• <strong>Coach Counseling / Hearing Remarks:</strong> %s') % rec.coach_hearing_notes)

            # 2. CC: Office Copy (ለቢሮ ቅጂ) — Case Chatter & Permanent Audit Trail
            rec.message_post(
                body=msg,
                partner_ids=[emp_user.partner_id.id] if (emp_user and emp_user.partner_id) else False,
            )

            # 3. Subject Employee Direct Notification (In-App Systray Popover & Unread Badge, without PDF attachment)
            if emp_user:
                rec._post_discuss_dm_to_user(emp_user, msg, include_action_link=False)
                try:
                    rec.activity_schedule(
                        'mail.mail_activity_data_todo',
                        user_id=emp_user.id,
                        summary=_('Disciplinary Warning Enforced: %s') % rec.name,
                        note=msg,
                    )
                except Exception:
                    pass

            # 4. CC: Personal File (ለግል ማህደር) — Notification on hr.employee Master Profile
            if emp:
                personal_file_msg = Markup(_(
                    '<strong>📋 Disciplinary Decision Notice Filed into Personal File (ለግል ማህደር):</strong><br/>'
                    '• <strong>Case Ref:</strong> %s<br/>'
                    '• <strong>Sanction / Measure:</strong> %s<br/>'
                    '• <strong>Signatory Coach:</strong> %s<br/>'
                    '• <strong>Date Enforced:</strong> %s'
                ) % (rec.name, p_label, self.env.user.name, str(today)))
                emp.sudo().message_post(
                    body=personal_file_msg,
                )

            # 5. CC: POMD / HR Directorate (ለሰው ኃይል እና ድርጅታዊ አስተዳደር ዳይሬክቶሬት)
            try:
                pomd_group = self.env.ref('discipline_management.group_discipline_pomd', raise_if_not_found=False)
                pomd_users = getattr(pomd_group, 'user_ids', getattr(pomd_group, 'users', self.env['res.users'])) if pomd_group else self.env['res.users']
                if pomd_users:
                    pomd_partners = pomd_users.mapped('partner_id').filtered(
                        lambda p: p.id not in (self.env.user.partner_id.id, emp_user.partner_id.id if emp_user else -1)
                    )
                    if pomd_partners:
                        pomd_msg = Markup(_(
                            '<strong>📢 POMD CC Notification — Disciplinary Sanction Enforced:</strong><br/>'
                            '• <strong>Case Ref:</strong> %s<br/>'
                            '• <strong>Employee:</strong> %s (%s)<br/>'
                            '• <strong>Sanction / Measure:</strong> %s<br/>'
                            '• <strong>Payroll Deduction:</strong> %s<br/>'
                            '• <strong>Enforced By Coach:</strong> %s'
                        ) % (
                            rec.name,
                            emp.name if emp else _('Staff'),
                            emp.department_id.name if (emp and emp.department_id) else '',
                            p_label,
                            f"{rec.penalty_percentage}% scheduled" if (rec.penalty_percentage > 0 and not rec.is_managerial) else (f"{int(rec.fine_days)} days scheduled" if (rec.fine_days > 0 and rec.is_managerial) else "None"),
                            self.env.user.name,
                        ))
                        rec.sudo().message_subscribe(partner_ids=pomd_partners.ids)
                        rec.sudo().message_post(
                            body=pomd_msg,
                            partner_ids=pomd_partners.ids,
                        )
            except Exception as e:
                _logger.warning("Could not send POMD CC notification: %s", e)

            # 6. Dispatch Official Branded Email Notice with digitally signed PDF
            try:
                pdf_report = 'discipline_management.action_report_attendance_warning_letter'
                rec._send_discipline_official_email(
                    event_type='enforce',
                    recipient_employee=rec.employee_id,
                    cc_employees=[rec.coach_id],
                    pdf_report_xmlid=pdf_report,
                )
            except Exception as e:
                _logger.warning("Could not dispatch official attendance email for %s: %s", rec.name, e)

    def _schedule_attendance_payroll_penalty(self):
        """Create or update discipline.payroll.penalty line for an enforced attendance case."""
        PenaltyModel = self.env['discipline.payroll.penalty'].sudo()
        today = fields.Date.context_today(self)
        for rec in self:
            existing = rec.payroll_penalty_ids.sudo().filtered(lambda p: p.state == 'pending')
            month_str = rec.payroll_month or str(today.month)
            vals = {
                'attendance_case_id': rec.id,
                'employee_id': rec.employee_id.id,
                'transaction_type': 'deduction',
                'effective_date': rec.enforced_date or today,
                'payroll_month': month_str,
                'state': 'pending',
            }
            if not rec.is_managerial and rec.penalty_percentage > 0.0:
                vals.update({
                    'penalty_type': 'percentage',
                    'penalty_percentage': rec.penalty_percentage,
                    'managerial_days': 0,
                    'notes': _('Attendance breach penalty (%s%%) for %s.') % (rec.penalty_percentage, rec.name),
                })
            elif rec.is_managerial and rec.fine_days > 0.0:
                vals.update({
                    'penalty_type': 'managerial',
                    'penalty_percentage': 0.0,
                    'managerial_days': int(rec.fine_days),
                    'notes': _('Managerial attendance fine (%d days) for %s.') % (int(rec.fine_days), rec.name),
                })
            else:
                continue

            if existing:
                existing[0].write(vals)
            else:
                PenaltyModel.create(vals)

    # =========================================================================
    # HR / POMD INDIVIDUAL & BATCH REFUSAL
    # =========================================================================

    def action_open_hr_refuse_wizard(self):
        """Open wizard for HR / POMD to refuse attendance case(s) individually or in batch."""
        if not (
            self.env.user.has_group('discipline_management.group_discipline_pomd') or
            self.env.user.has_group('discipline_management.group_discipline_cpco') or
            self.env.user.has_group('discipline_management.group_discipline_ceo') or
            self.env.user.has_group('discipline_management.group_discipline_admin') or
            self.env.user.has_group('base.group_system')
        ):
            raise UserError(_('Authority Restriction: Only HR (POMD / CPCO / Admin) can refuse attendance disciplinary cases.'))
        return {
            'name': _('HR Refuse Attendance Case(s) — %d Selected') % len(self),
            'type': 'ir.actions.act_window',
            'res_model': 'discipline.attendance.action.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_action_type': 'hr_refuse',
                'default_attendance_case_ids': [(6, 0, self.ids)],
            },
        }

    def action_hr_refuse(self, refusal_reason=None):
        """Refuse attendance case(s) individually or in batch, cancelling any pending payroll deduction."""
        if not (
            self.env.user.has_group('discipline_management.group_discipline_pomd') or
            self.env.user.has_group('discipline_management.group_discipline_cpco') or
            self.env.user.has_group('discipline_management.group_discipline_ceo') or
            self.env.user.has_group('discipline_management.group_discipline_admin') or
            self.env.user.has_group('base.group_system')
        ):
            raise UserError(_('Authority Restriction: Only HR (POMD / CPCO / Admin) can refuse attendance disciplinary cases.'))
        today = fields.Date.context_today(self)
        for rec in self:
            reason = refusal_reason or rec.hr_refusal_reason
            if not reason:
                raise UserError(_('Please provide an HR Refusal Reason.'))
            if rec.deduction_status == 'deducted':
                raise UserError(_('Cannot refuse Case %s because its payroll penalty has already been deducted in a payslip.') % rec.name)

            # Cancel pending/transferred payroll penalties
            active_pens = rec.payroll_penalty_ids.sudo().filtered(lambda p: p.state in ('pending', 'transferred'))
            if active_pens:
                active_pens.write({'state': 'cancelled'})

            rec.with_context(force_write=True).write({
                'state': 'hr_refused',
                'hr_refusal_reason': reason,
                'refused_by_id': self.env.user.id,
                'refused_date': today,
                'deduction_status': 'cancelled',
            })
            emp = rec.sudo().employee_id
            emp_user = emp.user_id if emp else False
            partners = [u.partner_id.id for u in (rec.coach_id, rec.director_id, emp_user) if u and u.partner_id]
            msg = Markup(_(
                '<strong>🚫 Attendance Case Refused by HR / POMD (%s):</strong><br/>'
                '• <strong>Refusal Reason:</strong> %s<br/>'
                '• <strong>Effect:</strong> Case refused and any scheduled payroll penalty cancelled.'
            ) % (self.env.user.name, reason))
            rec.message_post(body=msg, partner_ids=list(set(partners)) if partners else False)

    def action_view_payroll_penalties(self):
        self.ensure_one()
        return {
            'name': _('Payroll Penalties — %s') % self.name,
            'type': 'ir.actions.act_window',
            'res_model': 'discipline.payroll.penalty',
            'view_mode': 'list,form',
            'domain': [('attendance_case_id', '=', self.id)],
            'context': {'default_attendance_case_id': self.id, 'default_employee_id': self.employee_id.id},
        }

    @api.model
    def action_run_attendance_scan(self):
        """Action invoked from UI button to trigger violation scan."""
        user = self.env.user
        is_authorized = (
            self.env.su or
            user.has_group('discipline_management.group_discipline_pomd') or
            user.has_group('discipline_management.group_discipline_pomd_director') or
            user.has_group('discipline_management.group_discipline_cpco') or
            user.has_group('discipline_management.group_discipline_ceo') or
            user.has_group('discipline_management.group_discipline_admin') or
            user.has_group('base.group_system')
        )
        if not is_authorized:
            raise UserError(_('Authority Restriction: Only POMD or HR Administration can manually trigger an attendance violation scan.'))
        cases = self.env['hr.attendance'].sudo().scan_and_initiate_attendance_cases()
        new_count = len(cases) if cases else 0
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Attendance Scan Executed'),
                'message': _('Attendance scan finished successfully. %d new disciplinary case(s) evaluated/generated.') % new_count,
                'sticky': False,
                'type': 'success',
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    # =========================================================================
    # OFFICIAL NOTICE LETTER & REPORT HELPERS
    # =========================================================================

    def action_print_notice_letter(self):
        """Download and print the official Bunna Bank Disciplinary Notice / Warning Letter PDF."""
        self.ensure_one()
        if self.state in ('draft', 'leave_adjusted', 'exonerated', 'hr_refused'):
            raise UserError(_("Notice letters cannot be printed for draft, exonerated, or refused cases."))
        return self.env.ref('discipline_management.action_report_attendance_warning_letter').report_action(self)

    def get_ethiopic_sadiss_font_css(self):
        """Loads and base64-embeds Ethiopic Sadiss font family for wkhtmltopdf."""
        return self.env['discipline.case'].get_ethiopic_sadiss_font_css()

    def get_official_bunna_logo_base64(self):
        """Returns base64 string of official Bunna Bank logo for PDF rendering."""
        return self.env['discipline.case'].get_official_bunna_logo_base64()

    def get_ethiopian_date_short(self, g_date=None):
        """Returns short Ethiopian calendar date string e.g. '28/02/2019 ዓ.ም.'."""
        self.ensure_one()
        d = g_date or self.enforced_date or self.incident_date or fields.Date.today()
        short_d, _, _ = gregorian_to_ethiopian(d)
        return short_d

    def get_ethiopian_date_long(self, g_date=None):
        """Returns full long Ethiopian calendar date string e.g. 'ጥቅምት 28 ቀን 2019 ዓ.ም.'."""
        self.ensure_one()
        d = g_date or self.enforced_date or self.incident_date or fields.Date.today()
        _, long_d, _ = gregorian_to_ethiopian(d)
        return long_d

    def get_salutation_label(self):
        """Returns formal Ethiopian salutation based on gender (Ato / W/ro / W/t)."""
        self.ensure_one()
        lang = self.notice_language or self.env['ir.config_parameter'].sudo().get_param('discipline.default_notice_language', 'amharic')
        emp = self.sudo().employee_id
        gender = getattr(emp, 'gender', False)
        if gender == 'male':
            return 'አቶ' if lang != 'english' else 'Ato'
        elif gender == 'female':
            marital = getattr(emp, 'marital', False)
            if lang != 'english':
                return 'ወ/ሪት' if marital == 'single' else 'ወ/ሮ'
            return 'W/t' if marital == 'single' else 'W/ro'
        return 'አቶ/ወ/ሮ' if lang != 'english' else 'Ato/W/ro'

    def get_formatted_employee_name(self):
        """Returns formatted full recipient employee name with formal salutation."""
        self.ensure_one()
        sal = self.get_salutation_label()
        emp = self.sudo().employee_id
        lang = self.notice_language or self.env['ir.config_parameter'].sudo().get_param('discipline.default_notice_language', 'amharic')
        if lang == 'amharic' and emp and getattr(emp, 'name_amharic', False) and emp.name_amharic.strip():
            emp_name = emp.name_amharic.strip()
        else:
            emp_name = emp.name.strip() if emp and emp.name else _('Staff')
        if emp_name.startswith(('አቶ ', 'ወ/ሮ ', 'ወ/ሪት ', 'ዶ/ር ', 'Ato ', 'W/ro ', 'W/rt ', 'Dr. ')):
            return emp_name
        return f"{sal} {emp_name}"

    def get_punishment_display_text_amharic(self):
        """Returns clean Amharic description of the enforced sanction and financial penalty."""
        self.ensure_one()
        labels = {
            'verbal_warning': 'የቃል ማስጠንቀቂያ',
            'first_warning_penalty': 'የመጀመሪያ የጽሁፍ ማስጠንቀቂያ',
            'second_warning_penalty': 'የሁለተኛ የጽሁፍ ማስጠንቀቂያ',
            'final_warning_penalty': 'የመጨረሻ የጽሁፍ ማስጠንቀቂያ',
            'dismissal': 'ከስራ ማሰናበት (የስራ ውል መቋረጥ)',
        }
        base = labels.get(self.punishment_type, dict(self._fields['punishment_type'].selection).get(self.punishment_type, ''))
        pen_parts = []
        if self.penalty_percentage > 0.0:
            pen_parts.append(f"{self.penalty_percentage}% የአንድ ወር ደመወዝ ቅጣት")
        if self.fine_days > 0.0:
            pen_parts.append(f"{int(self.fine_days)} ቀናት የደመወዝ ቅጣት")
        if pen_parts:
            return f"{base} እና {' እና '.join(pen_parts)}"
        return base

    def get_notice_subject_amharic(self):
        """Returns subject line in Amharic."""
        self.ensure_one()
        if self.violation_type == 'absence_dismissal' or self.punishment_type == 'dismissal':
            return "ጉዳዩ፡- ያለፈቃድ የስራ ገበታን በመተው የስራ ውል መቋረጥ (ስንብት) ውሳኔ ማሳወቂያ"
        elif self.violation_type == 'absence_prolonged':
            return "ጉዳዩ፡- በተከታታይ የስራ ቀናት ያለፈቃድ በመቅረት የተሰጠ የዲሲፕሊን ማስጠንቀቂያ እና የደመወዝ ቅጣት ውሳኔ ማሳወቂያ"
        elif self.violation_type == 'absence_minor':
            return "ጉዳዩ፡- ያለፈቃድ ከስራ ገበታ መቅረት የተሰጠ የዲሲፕሊን ማስጠንቀቂያ ማሳወቂያ"
        elif self.violation_type == 'late':
            return "ጉዳዩ፡- በተደጋጋሚ የስራ ሰዓት አለማክበር (ማርፈድ) የተሰጠ የዲሲፕሊን ማስጠንቀቂያ ማሳወቂያ"
        return "ጉዳዩ፡- የስራ ሰዓትና መገኘት የዲሲፕሊን ውሳኔ ማሳወቂያ"

    def get_notice_subject_english(self):
        """Returns subject line in English."""
        self.ensure_one()
        if self.violation_type == 'absence_dismissal' or self.punishment_type == 'dismissal':
            return "Subject: Disciplinary Decision Notice — Contract Termination / Dismissal for Job Abandonment"
        elif self.violation_type == 'absence_prolonged':
            return "Subject: Disciplinary Decision Notice — Final Written Warning & Salary Deduction for Prolonged Absence"
        elif self.violation_type == 'absence_minor':
            return "Subject: Disciplinary Decision Notice — Written Warning for Unexcused Absence"
        elif self.violation_type == 'late':
            return "Subject: Disciplinary Decision Notice — Warning for Repeated Lateness Violation"
        return "Subject: Attendance Disciplinary Decision Notice"

    def get_signatory_title(self):
        """Returns formal reviewer/signatory title."""
        self.ensure_one()
        if self.state in ('pomd_review', 'enforced') and (self.violation_type == 'absence_dismissal' or self.punishment_type == 'dismissal'):
            return "የሰው ኃይል እና ድርጅታዊ አስተዳደር ዳይሬክቶሬት (POMD) / People & Organization Management"
        elif self.state == 'director_review' or (self.signatory_id and self.signatory_id == self.director_id):
            return "የተመለከተው ዳይሬክቶሬት ዳይሬክተር / Directorate Director"
        return "የቅርብ ኃላፊ (Direct Coach / Line Manager)"

    def get_signatory_signature_image(self):
        """Returns base64 string of the authorized signatory digital signature."""
        self.ensure_one()
        sig = self.signatory_signature
        if not sig and self.signatory_id:
            user = self.signatory_id
            emp = self.env['hr.employee'].search([('user_id', '=', user.id)], limit=1)
            if emp and getattr(emp, 'digital_signature', False):
                sig = emp.digital_signature
        if sig:
            return sig.decode('utf-8') if isinstance(sig, bytes) else sig
        return False

    def get_official_bank_stamp_image(self):
        """Returns base64 string of the official Bunna Bank circular seal stamp from company configuration."""
        self.ensure_one()
        company = self.company_id or self.env.company
        stamp = False
        if company and hasattr(company, 'discipline_bank_stamp') and company.discipline_bank_stamp:
            stamp = company.discipline_bank_stamp
        elif hasattr(self, 'bank_stamp') and self.bank_stamp:
            stamp = self.bank_stamp

        if stamp:
            b64_str = stamp.decode('utf-8') if isinstance(stamp, bytes) else stamp
            return self.env['discipline.case']._clean_stamp_image_data(b64_str)

        stamp_path = os.path.abspath(
            os.path.join(os.path.dirname(__file__), '..', 'static', 'src', 'img', 'bunna_signature_stamp_clean.png')
        )
        if os.path.exists(stamp_path):
            with open(stamp_path, 'rb') as f:
                return base64.b64encode(f.read()).decode('utf-8')
        return False

    def get_official_bank_stamp_watermark(self, opacity=0.28):
        """Returns base64 PNG string of the official Bunna Bank circular seal stamp with semi-transparency applied.
        This enables the stamp to sit at the center of the document/table as a watermark allowing the text underneath to be clearly readable."""
        self.ensure_one()
        raw_b64 = self.get_official_bank_stamp_image()
        if not raw_b64:
            return False
        try:
            im_data = base64.b64decode(raw_b64)
            im = Image.open(io.BytesIO(im_data)).convert('RGBA')
            r, g, b, alpha = im.split()
            alpha = alpha.point(lambda p: int(p * opacity))
            im.putalpha(alpha)
            buf = io.BytesIO()
            im.save(buf, format='PNG')
            return base64.b64encode(buf.getvalue()).decode('utf-8')
        except Exception:
            return raw_b64


