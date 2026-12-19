# -*- coding: utf-8 -*-
import base64
import logging
import math
import re
from dateutil.relativedelta import relativedelta
from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Spacer, Table, TableStyle
from odoo import api, fields, models, _, SUPERUSER_ID
from odoo.exceptions import ValidationError, UserError, AccessError

from . import succession_pdf_utils as pdfu

_logger = logging.getLogger(__name__)


class SuccessionCandidate(models.Model):
    """
    Successor Candidate (FR-SEL-001, FR-SEL-002, FR-TAR-006).
    Maps an employee to a critical position with:
    - Readiness level classification (Ready Now / 1-2 Yrs / 3-5 Yrs)
    - Full competency gap analysis vs. the critical position requirements
    - PMS score evaluation
    - Manager justification and PPDD/SPMC approval
    Employees have ZERO visibility into this model.
    """
    _name = 'succession.candidate'
    _description = 'Succession: Candidate'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'succession.notify.mixin']
    _order = 'create_date desc, id desc'
    _rec_name = 'display_name'

    # Sudo Access Layer for Employee Relations (Preserves Bank-wide Privacy)
    def read(self, fields=None, load='_classic_read'):
        self.check_access('read')
        return super(SuccessionCandidate, self.sudo()).read(fields=fields, load=load)

    def web_read(self, specification: dict[str, dict]) -> list[dict]:
        self.check_access('read')
        return super(SuccessionCandidate, self.sudo()).web_read(specification)

    @api.model
    def web_search_read(self, domain=None, specification=None, offset=0, limit=None, order=None, count_limit=None):
        if not self.env.context.get('skip_pool_sync'):
            try:
                self.with_context(skip_pool_sync=True).sudo()._sync_talent_pool_status_changes()
            except Exception:
                pass
        records = self.search_fetch(domain or [], (specification or {}).keys(), offset=offset, limit=limit, order=order)
        values_records = records.sudo().web_read(specification or {})
        return self._format_web_search_read_results(domain or [], values_records, offset, limit, count_limit)

    @api.model
    def web_read_group(self, domain=None, *args, **kwargs):
        self.check_access('read')
        user_domain = self.env['ir.rule']._compute_domain(self._name, 'read')
        combined_domain = domain or []
        if user_domain:
            from odoo.fields import Domain
            combined_domain = Domain.AND([combined_domain, user_domain])
        return super(SuccessionCandidate, self.sudo()).web_read_group(combined_domain, *args, **kwargs)


    display_name = fields.Char(
        string='Candidate', compute='_compute_display_name', store=True)
    active = fields.Boolean(string='Active', default=True, tracking=True, index=True)

    # --- Core Identification ---
    employee_id = fields.Many2one(
        'hr.employee', string='Employee', required=True,
        tracking=True, ondelete='restrict', index=True)
    department_id = fields.Many2one(
        'hr.department', string='Department',
        related='employee_id.department_id', store=True, readonly=True, index=True)
    job_id = fields.Many2one(
        'hr.job', string='Job Position',
        related='employee_id.job_id', store=True, readonly=True, index=True)
    critical_position_id = fields.Many2one(
        'succession.critical.position', string='Critical Position',
        required=True, tracking=True, ondelete='cascade',
        index=True,
        domain="[('state', '=', 'approved')]")

    # --- Nomination Info (FR-SEL-001) ---
    nominated_by_id = fields.Many2one(
        'res.users', string='Nominated By', tracking=True, index=True)
    nomination_date = fields.Date(
        string='Nomination Date', index=True)
    manager_justification = fields.Text(
        string='Manager Justification',
        help='Explain why this employee is a strong successor for this critical position.')

    # --- Readiness Classification (FR-TAR-006) ---
    readiness_level_id = fields.Many2one('succession.readiness.level', string='Readiness Level', tracking=True, index=True, domain="[('active', '=', True)]",
       help='Official candidate readiness level determined and assigned by PPDD following assessment review.')
    system_readiness_suggestion_id = fields.Many2one('succession.readiness.level', string='System Readiness Suggestion', domain="[('active', '=', True)]",
       compute='_compute_system_readiness_suggestion', store=True, readonly=True, index=True,
       help='Auto-computed multi-factor readiness based on Final Assessment Score, PMS, and 9-Box.')
    manager_override = fields.Boolean(
        string='Manager Override Applied', default=False,
        help='True when manager has manually overridden the system readiness suggestion.')

    # --- Exact Target Readiness & Career Proximity ---
    target_readiness_date = fields.Date(
        string='Target Readiness Date', compute='_compute_target_readiness_date',
        store=True, tracking=True, index=True,
        help='Estimated or planned date when the candidate is expected to reach deployment readiness.')
    target_readiness_year = fields.Integer(
        string='Target Readiness Year', compute='_compute_target_readiness_date',
        store=True, help='Calendar year of the candidate target readiness date (e.g. 2026, 2028).')
    target_readiness_display = fields.Char(
        string='Target Readiness Timeframe', compute='_compute_target_readiness_date',
        store=True, help='Formatted month and year (e.g., June 2028) or Ready Now.')
    grade_gap = fields.Integer(
        string='Job Grade Gap', compute='_compute_grade_gap', store=True,
        help='Difference between target critical position job grade and candidate current job grade.')
    grade_gap_display = fields.Char(
        string='Grade Proximity', compute='_compute_grade_gap', store=True)
    current_grade_display = fields.Char(
        string='Current Grade', compute='_compute_grade_gap', store=True)
    target_grade_display = fields.Char(
        string='Target Grade', compute='_compute_grade_gap', store=True)
    active_idp_id = fields.Many2one(
        'succession.development.plan', string='Active Development Plan',
        compute='_compute_active_idp_info', store=True, index=True)
    active_idp_progress = fields.Integer(
        string='Active Development Plan Progress (%)',
        compute='_compute_active_idp_info', store=True)

    # --- Position Succession Coverage Metrics (Inherited from Critical Position for Talent Pool) ---
    position_min_successors = fields.Integer(
        string='Required Successors for Role',
        related='critical_position_id.min_successor_count',
        store=True,
        readonly=True,
        help='Minimum successor count required for the target critical position.'
    )
    position_bench_strength = fields.Char(
        string='Nominated / Required',
        related='critical_position_id.bench_strength',
        store=True,
        readonly=True,
        help='Nominated vs Required successor count (e.g. 2 / 3).'
    )
    position_ready_now_count = fields.Integer(
        string='Ready Now for Role',
        related='critical_position_id.ready_now_count',
        store=True,
        readonly=True,
        help='Number of Ready Now successors for this position.'
    )
    position_ready_soon_count = fields.Integer(
        string='Ready in 1-2 Yrs for Role',
        related='critical_position_id.ready_soon_count',
        store=True,
        readonly=True,
        help='Number of Ready in 1-2 Years successors for this position.'
    )
    position_bench_deficit = fields.Integer(
        string='Successors Needed',
        related='critical_position_id.bench_deficit',
        store=True,
        readonly=True,
        help='Number of additional successors needed to reach the required count.'
    )
    position_bench_health = fields.Selection(
        related='critical_position_id.bench_health',
        string='Successor Pipeline Status',
        store=True,
        readonly=True
    )
    position_readiness_summary = fields.Char(
        string='Role Successor Breakdown',
        related='critical_position_id.bench_readiness_summary',
        store=True,
        readonly=True
    )

    # --- 9-Box Grid Integration (FR-TAL-005) ---
    # Performance sourced from employee's latest PMS score (PBMS/Competency module)
    # Potential sourced from employee's latest competency overall score
    # Both are READ from existing modules — NOT self-calculated here.
    performance_rating = fields.Selection([
        ('low', 'Low Performance'),
        ('medium', 'Medium Performance'),
        ('high', 'High Performance'),
    ], string='Performance Rating', compute='_compute_9box_ratings', store=True, readonly=False, tracking=True, index=True,
       help="Auto-sourced from employee's latest PMS score via matrix configuration. Can be adjusted during calibration.")
    potential_rating = fields.Selection([
        ('low', 'Low Potential'),
        ('medium', 'Medium Potential'),
        ('high', 'High Potential'),
    ], string='Potential Rating', compute='_compute_9box_ratings', store=True, readonly=False, tracking=True, index=True,
       help="Auto-calculated from Target Position Competency Match % vs configured thresholds. Can be manually adjusted during calibration.")
    nine_box_label = fields.Char(
        string='9-Box Position', compute='_compute_9box_label', store=True)
    is_high_potential = fields.Boolean(
        string='High Potential', compute='_compute_9box_label', store=True,
        help='True when employee is Star Performer (High Performance + High Potential).')

    # --- Approval Workflow ---
    state = fields.Selection([
        ('draft', 'Draft / Identified'),
        ('nominated', 'Nominated'),
        ('assessed', 'Assessed'),
        ('approved', 'SPMC Approved'),
        ('placed', 'Deployed / Promoted'),
        ('promoted_other', 'Promoted (Other Role)'),
        ('resigned', 'Employee Resigned'),
        ('demoted', 'Employee Demoted'),
        ('rejected', 'Rejected'),
        ('waitlisted', 'Waitlisted'),
    ], string='Status', default='draft', tracking=True, index=True)
    ppdd_notes = fields.Text(string='PPDD Assessment Notes')
    spmc_decision_notes = fields.Text(string='SPMC Decision Notes')
    approved_by_id = fields.Many2one('res.users', string='Approved By', readonly=True, index=True)
    approval_date = fields.Datetime(string='Approval Date', readonly=True, index=True)

    # --- Critical Position Governance & Audit (Approval Tab) ---
    position_created_by_id = fields.Many2one(
        'res.users', string='Position Created By',
        related='critical_position_id.create_uid', readonly=True,
        help='User who created the Critical Position.'
    )
    position_create_date = fields.Datetime(
        string='Position Creation Date & Time',
        related='critical_position_id.create_date', readonly=True,
        help='Date and time when the Critical Position was created.'
    )
    position_approved_by_id = fields.Many2one(
        'res.users', string='Position Approved By',
        related='critical_position_id.spmc_approved_by_id', readonly=True,
        help='SPMC Member who approved the Critical Position.'
    )
    position_approval_date = fields.Datetime(
        string='Position Approval Date & Time',
        related='critical_position_id.spmc_approval_date', readonly=True,
        help='Date and time when the Critical Position was approved by SPMC.'
    )
    deployed_by_id = fields.Many2one('res.users', string='Deployed By', readonly=True, index=True)
    deployment_date = fields.Datetime(string='Deployment Date', readonly=True, index=True)
    resignation_detected_date = fields.Datetime(string='Resignation Recorded On', readonly=True, index=True)
    demotion_detected_date = fields.Datetime(string='Demotion Recorded On', readonly=True, index=True)
    nominated_job_id = fields.Many2one(
        'hr.job', string='Job Position at Nomination', readonly=True, index=True, copy=False)
    nominated_grade_id = fields.Many2one(
        'employee.grade', string='Job Grade at Nomination', readonly=True, index=True, copy=False)
    promoted_to_job_id = fields.Many2one(
        'hr.job', string='Promoted To Position', readonly=True, index=True, copy=False)
    promotion_detected_date = fields.Datetime(
        string='Promotion Recorded On', readonly=True, index=True, copy=False)
    can_deploy_from_pool = fields.Boolean(
        string='Can Deploy from Pool',
        compute='_compute_can_deploy_from_pool',
    )

    # ==========================================================================
    # COMPETENCY GAP ANALYSIS (FR-SEL-002)
    # ==========================================================================
    competency_gap_ids = fields.One2many(
        'succession.candidate.competency.gap', 'candidate_id',
        string='Competency Gap Analysis')
    competency_gap_count = fields.Integer(
        string='Competency Gaps', compute='_compute_competency_summary', store=True)
    competency_match_percent = fields.Float(
        string='Competency Match (%)', compute='_compute_competency_summary', store=True,
        aggregator='avg')
    competency_eligible = fields.Boolean(
        string='Competency Eligible', compute='_compute_competency_summary', store=True)

    # --- Development Plans Linkage ---
    dev_plan_ids = fields.One2many(
        'succession.development.plan', 'candidate_id',
        string='Development Plans')
    dev_plan_count = fields.Integer(
        string='Development Plans Count',
        compute='_compute_dev_plan_count')

    def _compute_dev_plan_count(self):
        for rec in self:
            rec.dev_plan_count = len(rec.sudo().dev_plan_ids)

    # --- PMS Score ---
    latest_pms_score = fields.Float(
        string='Latest PMS Score', compute='_compute_pms_score', inverse='_inverse_pms_score', store=True, readonly=True, tracking=True,
        aggregator='avg',
        help="Employee's PMS score. Auto-sourced from employee appraisal records.")

    def _inverse_pms_score(self):
        for rec in self:
            rec._compute_9box_ratings()
            rec._compute_9box_label()

    # --- Succession Competency Evaluation (Evaluated specifically for this Critical Position) ---
    eval_line_ids = fields.One2many(
        'succession.candidate.eval.line', 'candidate_id',
        string='Succession Competency Evaluation Lines',
        help='Manager/Evaluator ratings on target critical position competencies.')
    competency_eval_score = fields.Float(
        string='Competency Evaluation Score (%)',
        compute='_compute_competency_eval_score', store=True, digits=(16, 2),
        aggregator='avg',
        help='Average percentage score from manager ratings on required critical position competencies.')

    # --- Employee Coach and SPMC Assigned Assessor ---
    coach_id = fields.Many2one(
        'hr.employee', string='Employee Coach / Mentor',
        compute='_compute_supervisors', store=True, readonly=False,
        help="Employee's assigned Coach or Mentor from HR profile.")
    parent_id = fields.Many2one(
        'hr.employee', string='Line Manager',
        compute='_compute_supervisors', store=True, readonly=False,
        help="Employee's direct Line Manager from HR profile.")
    def _domain_spmc_users(self):
        group = self.env.ref('bunna_succession_management.group_succession_spmc', raise_if_not_found=False)
        return [('group_ids', 'in', [group.id])] if group else []

    spmc_assigned_user_id = fields.Many2one(
        'res.users', string='Assigned SPMC Assessor',
        readonly=True,
        tracking=True,
        index=True,
        help='Designated SPMC Committee Member who assessed this candidate.')
    spmc_assessor_ids = fields.Many2many(
        'res.users',
        'succession_candidate_spmc_user_rel',
        'candidate_id',
        'user_id',
        string='Assigned SPMC Assessors',
        domain=lambda self: self._domain_spmc_users(),
        tracking=True,
        help='Designated SPMC Committee Members who will evaluate this candidate.')
    spmc_eval_ids = fields.One2many(
        'succession.candidate.spmc.eval', 'candidate_id',
        string='SPMC Assessor Evaluations')
    spmc_assessor_summary_html = fields.Html(
        'SPMC Assessors Breakdown', compute='_compute_spmc_summary_html')

    @api.depends('employee_id', 'employee_id.parent_id')
    def _compute_supervisors(self):
        for rec in self:
            emp = rec.sudo().employee_id
            rec.parent_id = emp.parent_id if emp else False
            rec.coach_id = False

    # --- Candidate Self-Assessment ---
    self_assessment_score = fields.Float(
        string='Self-Assessment Score (0–100)', tracking=True,
        compute='_compute_self_assessment_score', store=True, readonly=False,
        help='Candidate self-assessment rating or average competency score.')
    self_assessment_notes = fields.Text(
        string='Self-Assessment Notes / Reflections',
        help='Candidate self-reflection on strengths, readiness, and development areas.')

    # --- SPMC Committee Assessment ---
    spmc_score = fields.Float(
        string='SPMC Assessment Score (0–100)', tracking=True,
        compute='_compute_spmc_score', store=True, readonly=False,
        aggregator='avg',
        help='Executive committee assessment score determined during SPMC review.')
    spmc_recommendation = fields.Selection([
        ('strongly_recommend', 'Strongly Recommend'),
        ('recommend', 'Recommend'),
        ('develop', 'Recommend with Development'),
        ('not_recommend', 'Not Recommended at this Time'),
    ], string='SPMC Recommendation', tracking=True)
    spmc_deliberation_notes = fields.Text(
        string='SPMC Assessment Notes & Observations',
        tracking=True,
        help='Key discussion points, rationale, and committee recommendations.')
    MAX_SPMC_DOCUMENT_SIZE_BYTES = 2 * 1024 * 1024  # 2 MB

    spmc_assessment_document = fields.Binary(
        string='Committee Assessment Document (PDF)',
        attachment=True,
        copy=False,
        help='Optional committee signed evaluation sheet or minutes (PDF, max 2 MB) as supporting documentation. '
             'Evaluating all competencies remains mandatory before submission.')
    spmc_assessment_document_filename = fields.Char(
        string='SPMC Document Filename',
        copy=False,
        tracking=True)
    spmc_document_evaluator_note = fields.Char(
        string='Committee Evaluation Note',
        compute='_compute_spmc_document_evaluator_note',
    )

    @api.depends('spmc_assessment_document', 'spmc_evaluation_submitted',
                 'spmc_assigned_user_id', 'spmc_eval_ids.submitted', 'spmc_eval_ids.status_display')
    def _compute_spmc_document_evaluator_note(self):
        for rec in self:
            if rec.spmc_assessment_document and rec.spmc_evaluation_submitted:
                submitter = rec.spmc_assigned_user_id
                if not submitter:
                    sub_eval = rec.spmc_eval_ids.filtered(lambda e: 'Submitted with Document' in (e.status_display or ''))
                    submitter = sub_eval[0].user_id if sub_eval else False
                name = submitter.name if submitter else _("the evaluating member")
                rec.spmc_document_evaluator_note = _(
                    "The evaluation of all committee members was set by %s, who uploaded the committee document and evaluated the competencies."
                ) % name
            else:
                rec.spmc_document_evaluator_note = False

    @api.constrains('spmc_assessment_document', 'spmc_assessment_document_filename')
    def _check_spmc_assessment_document_format(self):
        """Ensure uploaded committee document is a valid PDF file not exceeding 2 MB."""
        for rec in self:
            doc_data = rec.with_context(bin_size=False).spmc_assessment_document
            if not doc_data:
                continue
            try:
                raw_bytes = base64.b64decode(doc_data)
            except Exception:
                raise ValidationError(_("The uploaded document is not a valid base64-encoded file."))
            if len(raw_bytes) > self.MAX_SPMC_DOCUMENT_SIZE_BYTES:
                size_mb = math.ceil((len(raw_bytes) / (1024 * 1024)) * 100) / 100
                raise ValidationError(_(
                    "File size limit exceeded: '%(filename)s' is %(size).2f MB. "
                    "The maximum allowed upload size is 2 MB."
                ) % {
                    'filename': rec.spmc_assessment_document_filename or 'document',
                    'size': size_mb,
                })
            fname = (rec.spmc_assessment_document_filename or '').strip().lower()
            if fname and not fname.endswith('.pdf'):
                raise ValidationError(_(
                    "Invalid file format: '%s'. Only PDF documents (.pdf) are allowed for committee assessment uploads."
                ) % (rec.spmc_assessment_document_filename or 'document'))
            if not raw_bytes.startswith(b'%PDF-'):
                raise ValidationError(_(
                    "The file '%s' is not a valid PDF document (missing PDF file header). Please upload a genuine PDF file."
                ) % (rec.spmc_assessment_document_filename or 'document'))

    @api.depends('eval_line_ids.manager_score', 'eval_line_ids.required_proficiency',
                 'eval_line_ids.weight', 'plan_include_manager')
    def _compute_competency_eval_score(self):
        for rec in self:
            lines = rec.eval_line_ids
            if not lines or not rec.plan_include_manager:
                rec.competency_eval_score = 0.0
                continue
            scored_lines = lines.filtered(lambda l: l.manager_score)
            if not scored_lines:
                rec.competency_eval_score = 0.0
                continue
            total_weight = sum(l.weight or 1.0 for l in lines)
            if not total_weight:
                rec.competency_eval_score = 0.0
                continue
            # Competency score is computed proportionally based on proficiency level achieved against required proficiency
            earned_weight = 0.0
            for l in scored_lines:
                score_str = l.manager_score
                if not score_str:
                    continue
                try:
                    score_val = float(score_str)
                    req_val = float(l.required_proficiency) if l.required_proficiency and float(l.required_proficiency) > 0 else 4.0
                    earned_weight += (l.weight or 1.0) * min(1.0, max(0.0, score_val / req_val))
                except (ValueError, TypeError):
                    pass
            rec.competency_eval_score = round((earned_weight / total_weight) * 100.0, 2)

    @api.depends('eval_line_ids.self_score', 'eval_line_ids.required_proficiency',
                 'eval_line_ids.weight', 'plan_include_self')
    def _compute_self_assessment_score(self):
        for rec in self:
            if not rec.plan_include_self:
                rec.self_assessment_score = 0.0
                continue
            lines = rec.eval_line_ids
            scored_lines = lines.filtered(lambda l: l.self_score)
            if not scored_lines:
                rec.self_assessment_score = rec.self_assessment_score or 0.0
                continue
            total_weight = sum(l.weight or 1.0 for l in lines)
            if not total_weight:
                rec.self_assessment_score = 0.0
                continue
            earned_weight = 0.0
            for l in scored_lines:
                if not l.self_score:
                    continue
                try:
                    score_val = float(l.self_score)
                    req_val = float(l.required_proficiency) if l.required_proficiency and float(l.required_proficiency) > 0 else 4.0
                    earned_weight += (l.weight or 1.0) * min(1.0, max(0.0, score_val / req_val))
                except (ValueError, TypeError):
                    pass
            rec.self_assessment_score = round((earned_weight / total_weight) * 100.0, 2)

    @api.depends('spmc_eval_ids.score', 'spmc_eval_ids.submitted',
                 'eval_line_ids.spmc_score', 'eval_line_ids.required_proficiency',
                 'eval_line_ids.weight', 'plan_include_spmc')
    def _compute_spmc_score(self):
        for rec in self:
            if not rec.plan_include_spmc:
                rec.spmc_score = 0.0
                continue
            if rec.spmc_eval_ids:
                scores = [e.score for e in rec.spmc_eval_ids if e.score > 0 or e.submitted]
                if scores:
                    rec.spmc_score = round(sum(scores) / len(scores), 2)
                    continue
                elif len(rec.spmc_eval_ids) > 0:
                    rec.spmc_score = 0.0
                    continue
            lines = rec.eval_line_ids
            scored_lines = lines.filtered(lambda l: l.spmc_score)
            if not scored_lines:
                rec.spmc_score = rec.spmc_score or 0.0
                continue
            total_weight = sum(l.weight or 1.0 for l in lines)
            if not total_weight:
                rec.spmc_score = 0.0
                continue
            earned_weight = 0.0
            for l in scored_lines:
                if not l.spmc_score:
                    continue
                try:
                    score_val = float(l.spmc_score)
                    req_val = float(l.required_proficiency) if l.required_proficiency and float(l.required_proficiency) > 0 else 4.0
                    earned_weight += (l.weight or 1.0) * min(1.0, max(0.0, score_val / req_val))
                except (ValueError, TypeError):
                    pass
            rec.spmc_score = round((earned_weight / total_weight) * 100.0, 2)

    @api.depends('spmc_eval_ids.user_id.name', 'spmc_eval_ids.score', 'spmc_eval_ids.submitted', 'spmc_score', 'spmc_assessor_ids')
    def _compute_spmc_summary_html(self):
        for rec in self:
            if not rec.plan_include_spmc or not rec.spmc_eval_ids:
                rec.spmc_assessor_summary_html = False
                continue
            items = []
            for se in rec.spmc_eval_ids:
                name = se.user_id.name or "Assessor"
                if se.submitted:
                    badge = '<span class="badge bg-success ms-1"><i class="fa fa-check me-1"></i>Submitted</span>'
                else:
                    scored_lines = len(se.line_ids.filtered(lambda l: l.score))
                    total_lines = len(se.line_ids)
                    status_text = f"{scored_lines}/{total_lines}" if total_lines else "Pending"
                    badge = f'<span class="badge bg-warning text-dark ms-1"><i class="fa fa-clock-o me-1"></i>{status_text}</span>'
                score_badge = f'<strong class="text-primary">{se.score:.1f}%</strong>'
                items.append(f"""
                    <div class="col-12 col-sm-6 mb-1">
                        <div class="p-2 bg-light rounded border d-flex justify-content-between align-items-center">
                            <span class="small text-truncate" title="{name}">
                                <i class="fa fa-user-circle text-primary me-1"></i><strong>{name}</strong>
                            </span>
                            <div class="d-flex align-items-center gap-1">
                                {score_badge}
                                {badge}
                            </div>
                        </div>
                    </div>
                """)
            rec.spmc_assessor_summary_html = f'<div class="row g-1 mt-1">{"".join(items)}</div>'

    def _sync_spmc_eval_records(self):
        SpmcEval = self.env['succession.candidate.spmc.eval'].sudo()
        SpmcEvalLine = self.env['succession.candidate.spmc.eval.line'].sudo()
        for rec in self:
            if not rec.plan_include_spmc:
                if not rec.assessment_done:
                    obsolete_evals = rec.spmc_eval_ids.filtered(lambda e: not e.submitted)
                    if obsolete_evals:
                        obsolete_evals.unlink()
                continue
            assessors = rec.spmc_assessor_ids
            if not assessors and rec.spmc_assigned_user_id:
                assessors = self.env['res.users'].sudo().browse([rec.spmc_assigned_user_id.id])
            if not rec.assessment_done:
                expected_ids = set(assessors.ids)
                obsolete_evals = rec.spmc_eval_ids.filtered(
                    lambda e: e.user_id.id not in expected_ids and not e.submitted
                )
                if obsolete_evals:
                    obsolete_evals.unlink()
            for assessor in assessors:
                eval_rec = SpmcEval.search([
                    ('candidate_id', '=', rec.id),
                    ('user_id', '=', assessor.id),
                ], limit=1)
                if not eval_rec:
                    eval_rec = SpmcEval.create({
                        'candidate_id': rec.id,
                        'user_id': assessor.id,
                    })
                existing_eval_line_ids = set(eval_rec.line_ids.mapped('eval_line_id.id'))
                new_spmc_lines = []
                for el in rec.eval_line_ids:
                    if el.id not in existing_eval_line_ids:
                        new_spmc_lines.append({
                            'spmc_eval_id': eval_rec.id,
                            'eval_line_id': el.id,
                        })
                if new_spmc_lines:
                    SpmcEvalLine.create(new_spmc_lines)

            # If a consensus document is attached and at least one assessor has submitted with it,
            # sync all other assigned assessors so the full committee is marked submitted and covered
            if rec.spmc_assessment_document and rec.spmc_eval_ids:
                submitted_eval = rec.spmc_eval_ids.filtered(lambda e: e.submitted)
                if submitted_eval:
                    ref_eval = submitted_eval[0]
                    ref_line_scores = {l.eval_line_id.id: l.score for l in ref_eval.line_ids if l.score}
                    other_evals = rec.spmc_eval_ids.filtered(lambda e: e.id != ref_eval.id)
                    if other_evals:
                        other_evals.write({
                            'submitted': True,
                            'submitted_date': ref_eval.submitted_date or fields.Datetime.now(),
                            'score': ref_eval.score,
                        })
                        for oe in other_evals:
                            for l in oe.line_ids:
                                score_to_set = ref_line_scores.get(l.eval_line_id.id) or l.eval_line_id.spmc_score
                                if score_to_set and l.score != score_to_set:
                                    l.write({'score': score_to_set})
                    if not rec.spmc_evaluation_submitted:
                        rec.sudo().write({
                            'spmc_evaluation_submitted': True,
                            'spmc_evaluation_date': ref_eval.submitted_date or fields.Datetime.now(),
                            'spmc_assigned_user_id': rec.spmc_assigned_user_id.id or ref_eval.user_id.id,
                        })

            # If any assigned assessor has not yet submitted, overall SPMC is NOT submitted (unless covered by document)
            if rec.spmc_eval_ids and not (rec.spmc_assessment_document and any(e.submitted for e in rec.spmc_eval_ids)):
                all_sub = all(e.submitted for e in rec.spmc_eval_ids)
                if not all_sub and rec.spmc_evaluation_submitted:
                    rec.sudo().write({
                        'spmc_evaluation_submitted': False,
                        'spmc_evaluation_date': False,
                    })

    has_competency_mapping = fields.Boolean(
        string='Has Competency Mapping',
        compute='_compute_has_competency_mapping',
        compute_sudo=True,
        help='True if the critical position has approved competency mappings.')

    @api.depends('critical_position_id', 'critical_position_id.required_role_mapping_line_ids')
    def _compute_has_competency_mapping(self):
        for rec in self.sudo():
            rec.has_competency_mapping = bool(
                rec.critical_position_id and rec.critical_position_id.sudo().required_role_mapping_line_ids
            )

    @api.model
    def _notify_and_reload(self, title, message, notif_type='success', sticky=False):
        """Show a toast notification and soft-reload the active form view."""
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': title,
                'message': message,
                'type': notif_type,
                'sticky': sticky,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            }
        }

    def action_populate_competency_eval_lines(self):
        """Populate evaluation lines for the target critical position's required competencies."""
        for rec in self:
            if not rec.critical_position_id:
                continue
            if not rec.assessment_criteria_synced or not rec.has_competency_assessment:
                if len(self) == 1:
                    if not rec.assessment_criteria_synced:
                        raise UserError(_(
                            "Assessment Plan has not been synchronized with this employee. "
                            "Please synchronize the Assessment Plan first."
                        ))
                    if not rec.has_competency_assessment:
                        raise UserError(_(
                            "Competency Assessment is not included in the synchronized Assessment Plan for this candidate."
                        ))
                continue

            # 1. Purge any corrupt/orphan lines without a competency
            invalid_lines = rec.eval_line_ids.filtered(lambda l: not l.competency_id)
            if invalid_lines:
                invalid_lines.unlink()

            req_lines = rec.critical_position_id.sudo().required_role_mapping_line_ids
            if not req_lines:
                if len(self) == 1:
                    raise UserError(_(
                        "No approved Competency Role Mapping found for position '%s'. "
                        "Please configure and approve competencies under 'Talent & Competency > Competency Role Mapping' first."
                    ) % rec.critical_position_id.display_name)
                continue

            existing_comp_ids = set(rec.eval_line_ids.mapped('competency_id.id'))
            new_lines = []
            seq = 10
            for req in req_lines:
                if req.competency_id and req.competency_id.id not in existing_comp_ids:
                    new_lines.append({
                        'candidate_id': rec.id,
                        'competency_id': req.competency_id.id,
                        'required_proficiency': getattr(req, 'required_proficiency', '3') or '3',
                        'weight': getattr(req, 'weight', 1.0) or 1.0,
                        'sequence': getattr(req, 'sequence', seq) or seq,
                    })
                    seq += 10
            if new_lines:
                self.env['succession.candidate.eval.line'].sudo().create(new_lines)
            rec._sync_spmc_eval_records()
        return self._notify_and_reload(
            _('Competencies Loaded'),
            _('Role competencies successfully loaded for evaluation.'),
        )

    def action_start_competency_evaluation(self):
        """Open the behavioral evaluation modal for the first pending competency for the current user's role."""
        self.ensure_one()
        if self.assessment_done or self.state != 'nominated':
            raise UserError(_("Competency evaluation is closed for this candidate."))
        if not self.assessment_criteria_synced or not self.has_competency_assessment:
            raise UserError(_("Competency evaluation is not available or not included in the synchronized Assessment Plan for this candidate."))
        if not self.can_evaluate_competencies:
            raise UserError(_("You are not configured or authorized as an evaluator for this candidate, or your evaluation has already been submitted."))
        if not self.critical_position_id:
            raise UserError(_("No critical position specified for this candidate."))

        if not self.eval_line_ids:
            if not self.critical_position_id.sudo().required_role_mapping_line_ids:
                raise UserError(_(
                    "No approved Competency Role Mapping is configured for position '%s'. "
                    "Please configure and approve competencies under 'Talent & Competency > Competency Role Mapping' first."
                ) % self.critical_position_id.display_name)
            self.action_populate_competency_eval_lines()
        if not self.eval_line_ids:
            raise UserError(_("No competencies found for this candidate's target critical position."))

        user = self.env.user
        emp = self.sudo().employee_id
        is_self = bool(emp and emp.user_id and emp.user_id.id == user.id)
        is_coach_or_mgr = bool(emp and (
            (emp.parent_id and emp.parent_id.user_id and emp.parent_id.user_id.id == user.id) or
            (self.sudo().parent_id and self.sudo().parent_id.user_id and self.sudo().parent_id.user_id.id == user.id)
        ))
        has_assigned_spmc = bool(self.spmc_assigned_user_id or self.spmc_assessor_ids)
        if has_assigned_spmc:
            is_assigned_spmc = bool(
                user._is_admin() or user.id in (SUPERUSER_ID, 1) or
                (self.spmc_assigned_user_id and self.spmc_assigned_user_id.id == user.id) or
                (self.spmc_assessor_ids and user.id in self.spmc_assessor_ids.ids)
            )
        else:
            is_assigned_spmc = bool(
                user.has_group('bunna_succession_management.group_succession_spmc') or
                user._is_admin() or user.id in (SUPERUSER_ID, 1)
            )

        unscored = False
        if is_self and self.plan_include_self:
            unscored = self.eval_line_ids.filtered(lambda l: not l.self_score)
        elif is_assigned_spmc and self.plan_include_spmc and not (is_coach_or_mgr and self.plan_include_manager and not self.manager_evaluation_submitted):
            user_eval = self.spmc_eval_ids.filtered(lambda e: e.user_id.id == user.id)
            if user_eval:
                unrated_line_ids = set(user_eval.line_ids.filtered(lambda l: not l.score).mapped('eval_line_id.id'))
                unscored = self.eval_line_ids.filtered(lambda l: l.id in unrated_line_ids)
            else:
                unscored = self.eval_line_ids.filtered(lambda l: not l.spmc_score)
        elif self.plan_include_manager and is_coach_or_mgr:
            unscored = self.eval_line_ids.filtered(lambda l: not l.manager_score)
        else:
            unscored = self.eval_line_ids.filtered(lambda l: not l.score)

        target = unscored[0] if unscored else (self.eval_line_ids[0] if self.eval_line_ids else False)
        if target:
            return target.action_open_eval_modal()
        raise UserError(_("No competencies found for this candidate's target critical position."))

    def action_reset_competency_eval_lines(self):
        """Reset all competency evaluation lines to empty so assessors can evaluate fresh."""
        for rec in self:
            rec.eval_line_ids.sudo().write({
                'score': False, 'evidence': False,
                'manager_score': False, 'manager_evidence': False,
                'self_score': False, 'self_evidence': False,
                'spmc_score': False, 'spmc_evidence': False,
            })
            rec.sudo().write({
                'manager_evaluation_submitted': False,
                'manager_evaluation_date': False,
                'spmc_evaluation_submitted': False,
                'spmc_evaluation_date': False,
                'self_evaluation_submitted': False,
                'self_evaluation_date': False,
            })
            if rec.spmc_eval_ids:
                rec.spmc_eval_ids.sudo().unlink()
            rec._compute_competency_eval_score()
            rec._compute_self_assessment_score()
            rec._compute_spmc_score()
            rec._compute_succession_competency_score()
            rec.assessment_result_ids._compute_line()
            rec._compute_assessment_scores()
        return self._notify_and_reload(
            _('Evaluations Reset'),
            _('Competency evaluations have been reset for fresh evaluation.'),
            notif_type='warning',
        )

    # ==========================================================================
    # CONFIGURABLE ASSESSMENT (components defined in Assessment Configuration)
    # ==========================================================================
    assessment_result_ids = fields.One2many(
        'succession.candidate.assessment.result', 'candidate_id',
        string='Assessment Results')
    final_assessment_score = fields.Float(
        string='Final Assessment Score', compute='_compute_assessment_scores',
        store=True, digits=(16, 2),
        aggregator='avg',
        help='Weighted score (0-100) of all applicable assessment components.')
    assessment_pass_mark = fields.Float(
        string='Pass Mark', compute='_compute_assessment_pass_mark')
    assessment_result = fields.Selection([
        ('pass', 'Pass'),
        ('fail', 'Below Pass Mark'),
        ('waived', 'All Components Not Applicable (N/A)'),
    ], string='Assessment Result', compute='_compute_assessment_scores', store=True, index=True)
    assessment_status = fields.Selection([
        ('pending', 'Awaiting Results'),
        ('partial', 'In Progress'),
        ('ready', 'Results Complete'),
        ('finalized', 'Assessed'),
    ], string='Assessment Status', compute='_compute_assessment_scores', store=True, index=True)
    assessment_breakdown_display = fields.Char(
        string='Calculation Breakdown', compute='_compute_assessment_scores', store=True,
        help='Formula breakdown showing how each component contributed to the final score.')
    assessment_done = fields.Boolean(string='Assessment Finalized', readonly=True, copy=False)
    assessment_criteria_synced = fields.Boolean(
        string='Assessment Criteria Synced', default=False, copy=False,
        help='Set to True once assessment components have been synced from position requirements. '
             'Record Assessment is only available after this step is completed.')
    criteria_sync_status = fields.Selection(
        [('synced', 'Synced'), ('pending', 'Pending')],
        string='Criteria Synced',
        compute='_compute_criteria_sync_status',
        store=True,
        help='Indicates whether assessment criteria have been synchronized from the position plan.'
    )

    @api.depends('assessment_criteria_synced')
    def _compute_criteria_sync_status(self):
        for rec in self:
            rec.criteria_sync_status = 'synced' if rec.assessment_criteria_synced else 'pending'

    has_competency_assessment = fields.Boolean(
        string='Has Competency Assessment in Plan',
        compute='_compute_has_competency_assessment',
        store=True,
        help='True if the synchronized Assessment Plan includes an active (non-waived) Competency Assessment component.',
    )

    @api.depends(
        'assessment_criteria_synced',
        'assessment_result_ids',
        'assessment_result_ids.component_id',
        'assessment_result_ids.component_id.evaluation_type',
        'assessment_result_ids.component_id.source',
        'assessment_result_ids.component_id.name',
        'assessment_result_ids.waived',
        'assessment_result_ids.weight',
    )
    def _compute_has_competency_assessment(self):
        for rec in self:
            if not rec.assessment_criteria_synced:
                rec.has_competency_assessment = False
                continue
            has_comp = False
            for res in rec.assessment_result_ids:
                etype = res.component_id.evaluation_type or res.component_id.source or ''
                name = (res.component_id.name or '').lower()
                if (etype == 'competency_eval' or 'competency' in name) and not res.waived and res.weight > 0:
                    has_comp = True
                    break
            rec.has_competency_assessment = has_comp
    assessment_criteria_synced_date = fields.Datetime(
        string='Criteria Synced On', readonly=True, copy=False,
        help='Date and time when evaluation criteria were synchronized from position assessment plan.')
    assessment_criteria_synced_by_id = fields.Many2one(
        'res.users', string='Criteria Synced By', readonly=True, copy=False, index=True,
        help='User who synchronized evaluation criteria from the critical position plan.')
    assessment_date = fields.Datetime(string='Assessed On', readonly=True, copy=False, index=True)
    assessment_by_id = fields.Many2one('res.users', string='Assessed By', readonly=True, copy=False, index=True)
    assessment_cycle = fields.Integer(
        string='Assessment #', default=1, copy=False, tracking=True,
        help='Tracks the active evaluation number (Assessment #1, Assessment #2, etc.) across re-assessments.')
    assessment_cycle_display = fields.Char(
        string='Assessment', compute='_compute_assessment_cycle_display')
    assessment_history_ids = fields.One2many(
        'succession.candidate.assessment.history', 'candidate_id',
        string='Assessment History', readonly=True)
    assessment_history_count = fields.Integer(
        string='Past Assessments', compute='_compute_assessment_history_count')
    can_reassess_candidate = fields.Boolean(
        string='Can Re-Assess', compute='_compute_can_reassess_candidate')
    candidate_log_ids = fields.One2many(
        'succession.governance.log', 'candidate_id', string='Audit Trail', readonly=True)

    @api.depends('assessment_cycle')
    def _compute_assessment_cycle_display(self):
        for rec in self:
            rec.assessment_cycle_display = _('Assessment #%d') % (rec.assessment_cycle or 1)

    @api.depends('assessment_history_ids')
    def _compute_assessment_history_count(self):
        for rec in self:
            rec.assessment_history_count = len(rec.assessment_history_ids)

    @api.depends('state', 'critical_position_id.reassessment_assessor_ids')
    def _compute_can_reassess_candidate(self):
        current_user = self.env.user
        for rec in self:
            pos = rec.critical_position_id
            is_authorized = bool(pos and current_user in pos.reassessment_assessor_ids)
            rec.can_reassess_candidate = (
                is_authorized and rec.state in ('assessed', 'approved', 'rejected', 'waitlisted')
            )

    assessment_scope = fields.Selection([
        ('manager_only', 'Manager Evaluation Only'),
        ('manager_self', 'Manager + Candidate Self-Assessment'),
        ('manager_spmc', 'Manager + SPMC Committee Evaluation'),
        ('full_360', 'Comprehensive Multi-Rater (Manager, Self & SPMC)'),
        ('custom', 'Custom Evaluator Selection'),
    ], string='Competency Assessment Scope', default='manager_spmc', tracking=True, index=True,
       help='Defines the multi-rater competency evaluation scope.')

    # Explicit Pillar Inclusions
    plan_include_exam = fields.Boolean(
        string='Written Examination', default=True, tracking=True,
        help='Include the written domain exam in this candidate assessment.')
    exam_exemption_reason = fields.Char(
        string='Exam Exemption Justification', tracking=True,
        help='Mandatory justification if Written Examination is not applicable for this candidate.')
    plan_include_pms = fields.Boolean(
        string='Annual PMS Appraisal', default=True, tracking=True,
        help="Whether candidate's verified annual Performance Management System (PMS) score is included as an assessment pillar.")
    pms_exemption_reason = fields.Char(
        string='PMS Exemption Justification', tracking=True,
        help='Mandatory justification if Annual PMS Appraisal is not applicable for this candidate.')
    plan_include_manager = fields.Boolean(
        string='Manager Evaluation', default=True,
        help='Include manager competency rating in this candidate assessment.')
    def _default_plan_include_self(self):
        try:
            return bool(self.env['succession.assessment.config'].get_config().enable_self_assessment)
        except Exception:
            return False

    plan_include_self = fields.Boolean(
        string='Candidate Self-Assessment', default=_default_plan_include_self, tracking=True,
        help='Include candidate self-reflection evaluation in this candidate assessment.')
    plan_include_spmc = fields.Boolean(
        string='SPMC Committee Evaluation', default=True, tracking=True,
        help='Include executive committee evaluation score in this candidate assessment.')

    # --- Assessment Plan Weights & Max Scores (Configured per Plan) ---
    weight_pms = fields.Float(
        string='PMS Appraisal Weight (%)', default=20.0, tracking=True,
        help='Weight percentage allocated to Annual PMS Appraisal.')
    max_score_pms = fields.Float(
        string='PMS Max Score', default=100.0,
        help='Maximum score for Annual PMS Appraisal.')

    weight_competency = fields.Float(
        string='Competency Assessment Weight (%)',
        compute='_compute_weight_competency', store=True,
        help='Weight percentage allocated to Succession Competency Assessment.')
    max_score_competency = fields.Float(
        string='Competency Max Score', default=100.0,
        help='Maximum score for Succession Competency Assessment.')

    weight_exam = fields.Float(
        string='Written Exam Weight (%)', default=20.0, tracking=True,
        help='Weight percentage allocated to Written Examination.')
    max_score_exam = fields.Float(
        string='Written Exam Max Score', default=100.0,
        help='Maximum score for Written Examination.')

    plan_total_weight = fields.Float(
        string='Total Plan Weight (%)', compute='_compute_plan_total_weight', store=True,
        help='Sum of weights of all active assessment components (must equal 100%).')

    has_config_pms = fields.Boolean(
        string='PMS in Global Config', compute='_compute_config_pillars')
    has_config_exam = fields.Boolean(
        string='Exam in Global Config', compute='_compute_config_pillars')

    def _compute_config_pillars(self):
        cfg = self.env['succession.assessment.config'].get_config()
        active_comps = cfg.component_ids.filtered(lambda c: c.enabled and c.active)
        comp_names = [(c.name or '').lower() for c in active_comps]
        comp_sources = [c.source for c in active_comps]
        has_pm = ('pms' in comp_sources or any('pms' in n for n in comp_names))
        has_ex = any('exam' in n or 'written' in n for n in comp_names)
        for rec in self:
            rec.has_config_pms = has_pm
            rec.has_config_exam = has_ex

    @api.depends('assessment_result_ids.weight', 'assessment_result_ids.component_id.source')
    def _compute_weight_competency(self):
        for rec in self:
            comp_lines = rec.assessment_result_ids.filtered(lambda l: l.component_id.source == 'competency_eval')
            rec.weight_competency = comp_lines[0].weight if comp_lines else 40.0

    assessment_plan_components_display = fields.Char(
        string='Testing & Appraisal Plan Summary',
        compute='_compute_assessment_plan_components_display',
    )

    @api.depends('assessment_result_ids.weight', 'assessment_result_ids.waived',
                 'assessment_result_ids.component_id.name', 'assessment_result_ids.component_id.source')
    def _compute_assessment_plan_components_display(self):
        for rec in self:
            parts = []
            for line in rec.assessment_result_ids.filtered(lambda l: l.component_id.source != 'competency_eval'):
                if line.waived:
                    parts.append(f"{line.component_id.name}: N/A (Exempt)")
                else:
                    parts.append(f"{line.component_id.name}: {line.weight:.0f}%")
            rec.assessment_plan_components_display = " | ".join(parts) if parts else "No independent testing components configured"

    # Computed Competency Score (Average of active evaluators: Manager, Self, SPMC)
    succession_competency_score = fields.Float(
        string='Succession Competency Assessment Score (%)',
        compute='_compute_succession_competency_score', store=True, digits=(16, 2),
        aggregator='avg',
        help='Average percentage score across all active competency evaluators (Manager, Self, SPMC).')
    competency_eval_method_display = fields.Char(
        string='Evaluation Method', compute='_compute_succession_competency_score', store=True)
    competency_breakdown_display = fields.Char(
        string='Competency Formula Breakdown',
        compute='_compute_succession_competency_score', store=True,
        help='Formula breakdown showing how individual evaluator scores are averaged.')
    competency_rater_weight_display = fields.Char(
        string='Rater Share in Competency',
        compute='_compute_succession_competency_score', store=True,
        help='Percentage weight of each active evaluator within the Competency pillar.')
    competency_eval_status_display = fields.Char(
        string='Manager Rating Status',
        compute='_compute_competency_eval_status_display',
        help='Indicates how many required competencies have been rated by the manager.')
    manager_eval_status_display = fields.Char(
        string='Manager Status', compute='_compute_competency_eval_status_display')
    self_eval_status_display = fields.Char(
        string='Self Status', compute='_compute_competency_eval_status_display')
    spmc_eval_status_display = fields.Char(
        string='SPMC Status', compute='_compute_competency_eval_status_display')

    @api.depends('eval_line_ids.manager_score',
                 'eval_line_ids.spmc_score', 'eval_line_ids.score', 'eval_line_ids.self_score',
                 'plan_include_manager', 'plan_include_spmc', 'plan_include_self',
                 'manager_evaluation_submitted', 'competency_eval_score',
                 'self_evaluation_submitted', 'self_assessment_score',
                 'spmc_evaluation_submitted', 'spmc_score',
                 'spmc_eval_ids.submitted', 'spmc_eval_ids.score')
    def _compute_competency_eval_status_display(self):
        for rec in self:
            total_cnt = len(rec.eval_line_ids)
            if not total_cnt:
                rec.competency_eval_status_display = "No competencies mapped"
                rec.manager_eval_status_display = "No competencies mapped"
                rec.self_eval_status_display = "No competencies mapped"
                rec.spmc_eval_status_display = "No competencies mapped"
                continue

            mgr_scored = len(rec.eval_line_ids.filtered(lambda l: l.manager_score))
            self_scored = len(rec.eval_line_ids.filtered(lambda l: l.self_score))
            spmc_scored = len(rec.eval_line_ids.filtered(lambda l: l.spmc_score))

            if mgr_scored == total_cnt:
                if rec.manager_evaluation_submitted:
                    rec.manager_eval_status_display = f"Manager Rating Submitted (Score: {rec.competency_eval_score:.1f}%)"
                else:
                    rec.manager_eval_status_display = f"All {total_cnt} role competencies rated ({rec.competency_eval_score:.1f}%) - Ready to Submit"
            elif mgr_scored > 0:
                rec.manager_eval_status_display = f"In Progress: {mgr_scored} of {total_cnt} rated ({rec.competency_eval_score:.1f}%)"
            else:
                rec.manager_eval_status_display = f"Pending manager rating (0 of {total_cnt})"

            if self_scored == total_cnt:
                if rec.self_evaluation_submitted:
                    rec.self_eval_status_display = f"Self-Assessment Submitted (Score: {rec.self_assessment_score:.1f}%)"
                else:
                    rec.self_eval_status_display = f"All {total_cnt} self-assessments completed ({rec.self_assessment_score:.1f}%) - Ready to Submit"
            elif self_scored > 0:
                rec.self_eval_status_display = f"In Progress: {self_scored} of {total_cnt} rated ({rec.self_assessment_score:.1f}%)"
            else:
                rec.self_eval_status_display = f"Pending candidate self-rating (0 of {total_cnt})"

            if rec.spmc_eval_ids:
                total_assessors = len(rec.spmc_eval_ids)
                submitted_assessors = len(rec.spmc_eval_ids.filtered(lambda e: e.submitted))
                if submitted_assessors == total_assessors and total_assessors > 0:
                    rec.spmc_eval_status_display = f"All {total_assessors} Committee Submissions Complete ({rec.spmc_score:.1f}%)"
                else:
                    rec.spmc_eval_status_display = f"{submitted_assessors}/{total_assessors} Committee Members Submitted ({rec.spmc_score:.1f}%)"
            elif spmc_scored == total_cnt:
                if rec.spmc_evaluation_submitted:
                    rec.spmc_eval_status_display = f"SPMC Evaluation Submitted (Score: {rec.spmc_score:.1f}%)"
                else:
                    rec.spmc_eval_status_display = f"All {total_cnt} committee ratings completed ({rec.spmc_score:.1f}%) - Ready to Submit"
            elif spmc_scored > 0:
                rec.spmc_eval_status_display = f"In Progress: {spmc_scored} of {total_cnt} rated ({rec.spmc_score:.1f}%)"
            else:
                rec.spmc_eval_status_display = f"Pending committee review (0 of {total_cnt})"

            active_pending = []
            if rec.plan_include_manager and mgr_scored < total_cnt:
                active_pending.append(f"Manager ({mgr_scored}/{total_cnt})")
            if rec.plan_include_spmc and spmc_scored < total_cnt:
                active_pending.append(f"SPMC ({spmc_scored}/{total_cnt})")

            if not active_pending:
                rec.competency_eval_status_display = f"All {total_cnt} role competencies rated ({rec.succession_competency_score:.1f}%)"
            else:
                rec.competency_eval_status_display = f"Pending: {', '.join(active_pending)}"

    @api.depends('assessment_result_ids.weight', 'assessment_result_ids.waived')
    def _compute_plan_total_weight(self):
        for rec in self:
            active_lines = rec.assessment_result_ids.filtered(lambda l: not l.waived)
            if active_lines:
                rec.plan_total_weight = round(sum(active_lines.mapped('weight')), 2)
            else:
                cfg = self.env['succession.assessment.config'].get_config()
                rec.plan_total_weight = round(sum(cfg.component_ids.filtered(lambda c: c.enabled and c.active).mapped('weight')), 2)

    @api.depends('plan_include_manager', 'plan_include_spmc',
                 'competency_eval_score', 'spmc_score',
                 'weight_competency', 'eval_line_ids.score', 'eval_line_ids.manager_score',
                 'eval_line_ids.spmc_score')
    def _compute_succession_competency_score(self):
        for rec in self:
            evaluators = []
            scores = []
            breakdown_parts = []
            lines = rec.eval_line_ids
            total_cnt = len(lines)

            # Direct Manager
            if rec.plan_include_manager:
                mgr_scored = len(lines.filtered(lambda l: l.manager_score))
                if total_cnt and mgr_scored == total_cnt:
                    evaluators.append('Manager')
                    scores.append(rec.competency_eval_score or 0.0)
                    breakdown_parts.append(f"Manager: {rec.competency_eval_score or 0.0:.1f}%")
                elif mgr_scored > 0:
                    evaluators.append('Manager (Partial)')
                    scores.append(rec.competency_eval_score or 0.0)
                    breakdown_parts.append(f"Manager ({mgr_scored}/{total_cnt}): {rec.competency_eval_score or 0.0:.1f}%")
                else:
                    breakdown_parts.append("Manager: Pending")

            # SPMC Committee Evaluation
            if rec.plan_include_spmc:
                spmc_scored = len(lines.filtered(lambda l: l.spmc_score))
                has_submitted_spmc = bool(rec.spmc_eval_ids and any(e.submitted for e in rec.spmc_eval_ids))
                if (total_cnt and spmc_scored == total_cnt) or has_submitted_spmc:
                    evaluators.append('SPMC')
                    scores.append(rec.spmc_score or 0.0)
                    breakdown_parts.append(f"SPMC: {rec.spmc_score or 0.0:.1f}%")
                elif spmc_scored > 0:
                    evaluators.append('SPMC (Partial)')
                    scores.append(rec.spmc_score or 0.0)
                    breakdown_parts.append(f"SPMC ({spmc_scored}/{total_cnt}): {rec.spmc_score or 0.0:.1f}%")
                else:
                    breakdown_parts.append("SPMC: Pending")

            count = len(scores)
            if count > 0:
                rec.succession_competency_score = round(sum(scores) / count, 2)
                pct = round(100.0 / count, 1)
                rec.competency_rater_weight_display = f"{pct}% each" if count > 1 else "100%"
                comp_weight = rec.weight_competency or 0.0
                pts = round((rec.succession_competency_score / 100.0) * comp_weight, 2)
                if count == 1:
                    rec.competency_eval_method_display = f"{evaluators[0]} ({rec.succession_competency_score:.1f}%)"
                    rec.competency_breakdown_display = f"{' | '.join(breakdown_parts)} = {rec.succession_competency_score:.2f}% (Weighted: {pts:.2f} / {comp_weight:.1f} pts)"
                else:
                    rec.competency_eval_method_display = f"Multi-Rater Average: {', '.join(evaluators)} ({pct}% each)"
                    rec.competency_breakdown_display = f"{' | '.join(breakdown_parts)} = {rec.succession_competency_score:.2f}% (Weighted: {pts:.2f} / {comp_weight:.1f} pts)"
            else:
                rec.succession_competency_score = 0.0
                rec.competency_rater_weight_display = "Pending"
                rec.competency_eval_method_display = "Evaluations Pending"
                rec.competency_breakdown_display = "Pending Evaluator Ratings" if not breakdown_parts else ' | '.join(breakdown_parts)

    # Plan Governance & Audit Metadata
    assessment_plan_defined_by_id = fields.Many2one(
        'res.users', string='Plan Defined By', readonly=True, copy=False, index=True)
    assessment_plan_defined_date = fields.Datetime(
        string='Plan Defined On', readonly=True, copy=False)
    assessment_plan_locked = fields.Boolean(
        string='Assessment Plan Locked', compute='_compute_assessment_plan_locked', store=True)
    is_ppdd_user = fields.Boolean(
        string='Is PPDD User', compute='_compute_is_ppdd_user')

    def _compute_is_ppdd_user(self):
        user = self.env.user
        is_ppdd = (
            user.has_group('bunna_succession_management.group_succession_ppdd') or
            user.has_group('bunna_succession_management.group_succession_ppdd_manager') or
            user.has_group('bunna_succession_management.group_succession_admin') or
            user._is_admin() or user.id in (SUPERUSER_ID, 1)
        )
        for rec in self:
            rec.is_ppdd_user = is_ppdd

    # Multi-Rater Submission & Sign-off Tracking
    manager_evaluation_submitted = fields.Boolean(
        string='Manager Rating Submitted', default=False, readonly=True, copy=False, tracking=True)
    manager_evaluation_status = fields.Selection([
        ('submitted', 'Submitted'),
        ('pending', 'Pending'),
    ], string='Evaluation Submitted', compute='_compute_manager_evaluation_status', store=True)
    manager_evaluation_date = fields.Datetime(
        string='Manager Rating Submitted On', readonly=True, copy=False)
    spmc_evaluation_submitted = fields.Boolean(
        string='SPMC Evaluation Submitted', default=False, readonly=True, copy=False, tracking=True)
    spmc_evaluation_date = fields.Datetime(
        string='SPMC Evaluation Submitted On', readonly=True, copy=False)
    self_evaluation_submitted = fields.Boolean(
        string='Self Assessment Submitted', default=False, readonly=True, copy=False, tracking=True)
    self_evaluation_date = fields.Datetime(
        string='Self Assessment Submitted On', readonly=True, copy=False)

    is_direct_manager = fields.Boolean(compute='_compute_current_user_roles')
    is_spmc_user = fields.Boolean(compute='_compute_current_user_roles')
    is_self_user = fields.Boolean(compute='_compute_current_user_roles')
    is_manager_evaluator_only = fields.Boolean(
        string='Is Manager Evaluator Only',
        compute='_compute_current_user_roles',
        help='True when current viewer is a Line Manager / Coach and not PPDD, Admin, or SPMC member.'
    )
    can_submit_manager_eval = fields.Boolean(compute='_compute_current_user_roles')
    can_submit_spmc_eval = fields.Boolean(compute='_compute_current_user_roles')
    can_submit_self_eval = fields.Boolean(compute='_compute_current_user_roles')
    can_evaluate_competencies = fields.Boolean(
        string='Can Evaluate Competencies',
        compute='_compute_current_user_roles',
        help='True if the current user has an active, unsubmitted competency evaluation role for this candidate.'
    )
    is_current_user_eval_submitted = fields.Boolean(
        string='Evaluation Submitted for Current Viewer',
        compute='_compute_current_user_roles',
        help='True only when the relevant competency evaluation(s) have actually been formally submitted.'
    )
    can_set_readiness = fields.Boolean(
        string='Can Complete Readiness',
        compute='_compute_current_user_roles',
        help='True if current user is authorized to complete assessment and set readiness (PPDD / Admin, excluding SPMC and Line Managers).'
    )
    # Per-assessor SPMC tracking for the currently logged-in user
    my_spmc_eval_id = fields.Many2one(
        'succession.candidate.spmc.eval',
        string='My SPMC Evaluation',
        compute='_compute_my_spmc_eval',
        help='The SPMC evaluation record assigned to the current user.'
    )
    my_spmc_eval_progress = fields.Char(
        string='My Rating Progress',
        compute='_compute_my_spmc_eval',
        help='Number of competencies rated by the current SPMC assessor out of total.'
    )
    my_spmc_eval_submitted = fields.Boolean(
        string='My Evaluation Submitted',
        compute='_compute_my_spmc_eval',
        help='True if the current SPMC assessor has already submitted their evaluation.'
    )
    can_rate_spmc_competencies = fields.Boolean(
        string='Can Rate SPMC Competencies',
        compute='_compute_my_spmc_eval',
        help='True if the current user is an assigned SPMC assessor and has not yet submitted.'
    )
    spmc_submission_mode_summary = fields.Html(
        string='Committee Submission Mode Summary',
        compute='_compute_spmc_submission_mode_summary',
        help='Explains the current SPMC submission state (document consensus vs individual submissions).'
    )

    @api.depends('spmc_assessment_document', 'spmc_assessment_document_filename',
                 'spmc_evaluation_submitted', 'spmc_assigned_user_id',
                 'spmc_assessor_ids', 'spmc_score', 'spmc_eval_ids.submitted')
    def _compute_spmc_submission_mode_summary(self):
        for rec in self:
            assessors_count = len(rec.spmc_assessor_ids) or len(rec.spmc_eval_ids) or 1
            assessors_names = ', '.join(rec.spmc_assessor_ids.mapped('name')) or ', '.join(rec.spmc_eval_ids.mapped('user_id.name')) or _('Assigned Committee Members')
            submitted_count = len(rec.spmc_eval_ids.filtered(lambda e: e.submitted))
            submitter_name = rec.spmc_assigned_user_id.name or _('A committee member')
            doc_name = rec.spmc_assessment_document_filename or _('Committee Assessment Document (PDF)')
            has_doc = bool(rec.spmc_assessment_document)

            if rec.spmc_evaluation_submitted:
                doc_detail = f'<div class="mt-1 small text-muted"><i class="fa fa-paperclip me-1"></i>Supporting Document: <strong>{doc_name}</strong></div>' if has_doc else ''
                html = f"""
                <div class="alert alert-success border border-success p-3 rounded mb-3">
                    <div class="d-flex align-items-center mb-1">
                        <i class="fa fa-check-circle text-success fs-5 me-2"></i>
                        <strong class="text-success fs-6">Committee Competency Assessment Completed</strong>
                    </div>
                    <div class="small text-dark mt-1">
                        All assigned committee members (<strong>{assessors_names}</strong>) have completed and submitted their evaluations.
                        Overall Committee Score: <strong>{rec.spmc_score:.1f}%</strong> (average of evaluated member scores).
                        {doc_detail}
                    </div>
                </div>
                """
            else:
                doc_detail = f'<div class="mt-1 small text-primary"><i class="fa fa-paperclip me-1"></i>Supporting Document Attached: <strong>{doc_name}</strong> (Optional reference)</div>' if has_doc else ''
                html = f"""
                <div class="alert alert-warning-subtle border border-warning p-3 rounded mb-3">
                    <div class="d-flex align-items-center mb-1">
                        <i class="fa fa-users text-warning fs-5 me-2"></i>
                        <strong class="text-dark fs-6">Committee Competency Assessment in Progress</strong>
                    </div>
                    <div class="small text-muted mt-1">
                        Rating all competencies is <strong>mandatory</strong> for each assigned committee member before submitting.
                        Progress: <strong>{submitted_count} of {assessors_count}</strong> members submitted ({assessors_names}).
                        {doc_detail}
                    </div>
                </div>
                """
            rec.spmc_submission_mode_summary = html

    @api.depends_context('uid')
    @api.depends_context('uid')
    @api.depends('spmc_eval_ids', 'spmc_eval_ids.submitted', 'spmc_eval_ids.line_ids',
                 'spmc_eval_ids.line_ids.score', 'spmc_assessor_ids', 'plan_include_spmc',
                 'state', 'assessment_done')
    def _compute_my_spmc_eval(self):
        user = self.env.user
        is_spmc = user.has_group('bunna_succession_management.group_succession_spmc')
        is_admin = bool(user.has_group('bunna_succession_management.group_succession_admin') or user._is_admin() or user.id in (SUPERUSER_ID, 1))
        is_ppdd = bool(user.has_group('bunna_succession_management.group_succession_ppdd') or user.has_group('bunna_succession_management.group_succession_ppdd_manager'))
        for rec in self:
            has_assigned_spmc = bool(rec.spmc_assessor_ids or rec.spmc_assigned_user_id)
            if has_assigned_spmc:
                is_assigned = bool(
                    (rec.spmc_assessor_ids and user.id in rec.spmc_assessor_ids.ids) or
                    (rec.spmc_assigned_user_id and rec.spmc_assigned_user_id.id == user.id) or
                    is_admin
                )
            else:
                is_assigned = bool(is_spmc or is_admin)
            my_eval = rec.spmc_eval_ids.filtered(lambda e: e.user_id.id == user.id)
            if my_eval:
                rated = len(my_eval.line_ids.filtered(lambda l: l.score))
                total = len(my_eval.line_ids)
                rec.my_spmc_eval_id = my_eval[0]
                rec.my_spmc_eval_submitted = my_eval[0].submitted
                rec.my_spmc_eval_progress = _('%s / %s rated') % (rated, total) if total else _('No competencies')
                rec.can_rate_spmc_competencies = bool(
                    is_assigned and
                    rec.plan_include_spmc and
                    rec.state == 'nominated' and
                    not rec.assessment_done and
                    not my_eval[0].submitted
                )
            else:
                rec.my_spmc_eval_id = False
                rec.my_spmc_eval_submitted = False
                rec.my_spmc_eval_progress = _('0 / %s rated') % len(rec.eval_line_ids) if is_assigned and rec.eval_line_ids else _('Not assigned')
                rec.can_rate_spmc_competencies = bool(
                    is_assigned and
                    rec.plan_include_spmc and
                    rec.state == 'nominated' and
                    not rec.assessment_done
                )

    @api.depends('manager_evaluation_submitted')
    def _compute_manager_evaluation_status(self):
        for rec in self:
            rec.manager_evaluation_status = 'submitted' if rec.manager_evaluation_submitted else 'pending'

    @api.depends_context('uid')
    @api.depends('state', 'assessment_done', 'manager_evaluation_submitted', 'spmc_evaluation_submitted',
                 'plan_include_manager', 'plan_include_spmc', 'spmc_assessor_ids', 'spmc_assessment_document',
                 'spmc_eval_ids', 'spmc_eval_ids.submitted', 'spmc_eval_ids.line_ids.score',
                 'eval_line_ids', 'eval_line_ids.manager_score', 'eval_line_ids.spmc_score')
    def _compute_current_user_roles(self):
        user = self.env.user
        is_admin = bool(user.has_group('bunna_succession_management.group_succession_admin') or user._is_admin() or user.id in (SUPERUSER_ID, 1))
        is_spmc = bool(user.has_group('bunna_succession_management.group_succession_spmc'))
        is_ppdd = bool(user.has_group('bunna_succession_management.group_succession_ppdd') or user.has_group('bunna_succession_management.group_succession_ppdd_manager'))
        is_higher_role = bool(is_admin or is_spmc or is_ppdd)
        is_manager_group = bool(user.has_group('bunna_succession_management.group_succession_line_manager'))
        for rec in self:
            emp = rec.sudo().employee_id
            # Direct Line Manager
            is_coach_or_mgr = bool(emp and (
                (emp.parent_id and emp.parent_id.user_id and emp.parent_id.user_id.id == user.id) or
                (rec.sudo().parent_id and rec.sudo().parent_id.user_id and rec.sudo().parent_id.user_id.id == user.id)
            ))
            # Assigned SPMC Assessor or member of SPMC committee
            has_assigned_spmc = bool(rec.spmc_assigned_user_id or rec.spmc_assessor_ids)
            if has_assigned_spmc:
                is_authorized_spmc = bool(
                    is_admin or
                    (rec.spmc_assigned_user_id and rec.spmc_assigned_user_id.id == user.id) or
                    (rec.spmc_assessor_ids and user.id in rec.spmc_assessor_ids.ids)
                )
            else:
                is_authorized_spmc = bool(is_spmc or is_admin)
            is_assigned_spmc = is_authorized_spmc
            is_self = bool(emp and emp.user_id and emp.user_id.id == user.id)

            rec.is_direct_manager = is_coach_or_mgr
            rec.is_spmc_user = is_authorized_spmc
            rec.is_self_user = is_self
            rec.is_manager_evaluator_only = not is_higher_role

            # Readiness Authority: Strictly PPDD Officers and Managers (and Administrators).
            rec.can_set_readiness = bool(is_ppdd or is_admin)

            if not rec.assessment_criteria_synced or not rec.has_competency_assessment:
                rec.can_submit_manager_eval = False
                rec.can_submit_spmc_eval = False
                rec.can_submit_self_eval = False
                rec.can_evaluate_competencies = False
                rec.is_current_user_eval_submitted = False
                continue

            all_lines = rec.eval_line_ids
            has_lines = bool(all_lines)
            all_mgr_rated = has_lines and all(bool(l.manager_score) for l in all_lines)
            all_spmc_rated = has_lines and all(bool(l.spmc_score) for l in all_lines)
            all_self_rated = has_lines and all(bool(l.self_score) for l in all_lines)

            # Submit Manager Evaluation: strictly for candidate's coach or direct manager (or admin testing)
            rec.can_submit_manager_eval = bool(
                rec.state == 'nominated' and
                rec.plan_include_manager and
                not rec.manager_evaluation_submitted and
                (is_coach_or_mgr or is_admin) and
                all_mgr_rated
            )

            # Submit SPMC Evaluation: strictly for assigned committee members who have evaluated all competencies
            can_submit_spmc_role = bool(is_authorized_spmc)
            user_spmc_eval = rec.spmc_eval_ids.filtered(lambda e: e.user_id.id == user.id)
            if user_spmc_eval:
                user_already_submitted = bool(user_spmc_eval[0].submitted)
                user_all_rated = bool(
                    has_lines and
                    user_spmc_eval.line_ids and
                    len(user_spmc_eval.line_ids) >= len(all_lines) and
                    all(bool(l.score) for l in user_spmc_eval.line_ids)
                )
                rec.can_submit_spmc_eval = bool(
                    rec.state == 'nominated' and
                    rec.plan_include_spmc and
                    can_submit_spmc_role and
                    not rec.spmc_evaluation_submitted and
                    not user_already_submitted and
                    user_all_rated
                )
            else:
                has_assessors = bool(rec.spmc_eval_ids or rec.spmc_assessor_ids)
                rec.can_submit_spmc_eval = bool(
                    rec.state == 'nominated' and
                    rec.plan_include_spmc and
                    can_submit_spmc_role and
                    not rec.spmc_evaluation_submitted and
                    not has_assessors and
                    all_spmc_rated
                )

            rec.can_submit_self_eval = False

            # Determine whether current user can evaluate or edit competencies.
            user_can_eval = False
            if rec.state == 'nominated' and not rec.assessment_done:
                can_eval_as_mgr = bool(
                    rec.plan_include_manager and
                    (is_coach_or_mgr or is_admin) and
                    not rec.manager_evaluation_submitted
                )

                can_eval_as_spmc = False
                if rec.plan_include_spmc and is_authorized_spmc:
                    if user_spmc_eval:
                        can_eval_as_spmc = not user_spmc_eval[0].submitted
                    else:
                        can_eval_as_spmc = not rec.spmc_evaluation_submitted

                can_eval_as_self = bool(
                    rec.plan_include_self and
                    is_self and
                    not rec.self_evaluation_submitted
                )

                user_can_eval = bool(can_eval_as_mgr or can_eval_as_spmc or can_eval_as_self)

            rec.can_evaluate_competencies = user_can_eval

            # Lock banner: display only to the assigned evaluator whose evaluation is submitted
            if is_coach_or_mgr and rec.plan_include_manager:
                rec.is_current_user_eval_submitted = bool(rec.manager_evaluation_submitted)
            elif is_assigned_spmc and rec.plan_include_spmc:
                if user_spmc_eval:
                    rec.is_current_user_eval_submitted = bool(user_spmc_eval[0].submitted)
                else:
                    rec.is_current_user_eval_submitted = False
            elif is_self and rec.plan_include_self:
                rec.is_current_user_eval_submitted = bool(rec.self_evaluation_submitted)
            else:
                rec.is_current_user_eval_submitted = False

    def action_submit_manager_evaluation(self):
        """Direct Manager formally signs off and submits competency ratings."""
        self.ensure_one()
        user = self.env.user
        emp = self.sudo().employee_id
        is_admin = bool(user.has_group('bunna_succession_management.group_succession_admin') or user._is_admin() or user.id in (SUPERUSER_ID, 1))
        is_ppdd = user.has_group('bunna_succession_management.group_succession_ppdd')
        is_coach_or_mgr = bool(emp and (
            (emp.parent_id and emp.parent_id.user_id and emp.parent_id.user_id.id == user.id) or
            (self.sudo().parent_id and self.sudo().parent_id.user_id and self.sudo().parent_id.user_id.id == user.id)
        ))

        if not (is_coach_or_mgr or is_ppdd or is_admin):
            mgr_name = (emp.parent_id.name if emp and emp.parent_id else (self.sudo().parent_id.name if self.sudo().parent_id else 'Line Manager'))
            raise AccessError(_("Security Restriction: Only the candidate's Line Manager (%s), PPDD Officers, or Administrators can submit the manager evaluation.") % mgr_name)

        if not self.eval_line_ids:
            raise UserError(_("No competencies found to evaluate."))

        unrated = self.eval_line_ids.filtered(lambda l: not l.manager_score)
        if unrated:
            names = ', '.join(unrated.mapped('competency_id.name'))
            raise UserError(_("Incomplete Manager Evaluation! Please rate all competencies before submitting. Missing: %s") % names)

        self.sudo().write({
            'manager_evaluation_submitted': True,
            'manager_evaluation_date': fields.Datetime.now(),
        })
        self.sudo()._compute_competency_eval_score()
        self.sudo()._compute_succession_competency_score()
        self.sudo()._refresh_assessment_scores()

        # Mark pending manager To-Do activity as completed
        try:
            self.with_context(mail_notify_force_send=False, mail_post_autofollow=False).activity_feedback(['mail.mail_activity_data_todo'], user_id=user.id)
        except Exception:
            pass

        self.with_context(mail_notify_force_send=False, mail_post_autofollow=False).message_post(body=_(
            "<b>Direct Manager Competency Evaluation Submitted</b><br/>"
            "<ul>"
            "<li><b>Evaluated By:</b> %s</li>"
            "<li><b>Submission Date:</b> %s</li>"
            "<li><b>Manager Competency Score:</b> %.1f%%</li>"
            "</ul>"
        ) % (user.name, fields.Date.today(), self.competency_eval_score))

        ppdd_users = self._get_group_users(
            'bunna_succession_management.group_succession_ppdd',
            'bunna_succession_management.group_succession_ppdd_manager',
        )
        self._send_succession_notification(
            ppdd_users,
            summary=_('Manager Evaluation Submitted: %s') % self.employee_id.name,
            body_text=_(
                'Line Manager %(mgr)s has submitted the competency evaluation for %(emp)s '
                '(Position: %(pos)s, Manager Score: %(score).1f%%).'
            ) % {
                'mgr': user.name,
                'emp': self.employee_id.name,
                'pos': self.critical_position_id.display_name if self.critical_position_id else '',
                'score': self.competency_eval_score,
            },
            button_label=_('Open Candidate Assessment'),
            schedule_todo=False,
            send_discuss=False,
            send_inbox=True,
        )

        return self._notify_and_reload(
            _('Manager Evaluation Submitted'),
            _('Direct Manager evaluation for %s successfully submitted (Score: %.1f%%).') % (self.employee_id.name, self.competency_eval_score),
        )

    def action_submit_spmc_evaluation(self):
        """SPMC Executive Committee formally signs off and submits consensus ratings."""
        self.ensure_one()
        user = self.env.user
        is_admin = bool(user.has_group('bunna_succession_management.group_succession_admin') or user._is_admin() or user.id in (SUPERUSER_ID, 1))
        is_spmc = user.has_group('bunna_succession_management.group_succession_spmc')
        is_ppdd = user.has_group('bunna_succession_management.group_succession_ppdd') or user.has_group('bunna_succession_management.group_succession_ppdd_manager')
        has_assigned_spmc = bool(self.spmc_assigned_user_id or self.spmc_assessor_ids)
        if has_assigned_spmc:
            is_assigned_spmc = bool(
                user._is_admin() or user.id in (SUPERUSER_ID, 1) or
                (self.spmc_assigned_user_id and self.spmc_assigned_user_id.id == user.id) or
                (self.spmc_assessor_ids and user.id in self.spmc_assessor_ids.ids)
            )
        else:
            is_assigned_spmc = bool(
                user.has_group('bunna_succession_management.group_succession_spmc') or
                user._is_admin() or user.id in (SUPERUSER_ID, 1)
            )

        if not (is_assigned_spmc or is_admin or is_ppdd):
            raise AccessError(_("Security Restriction: Only assigned SPMC committee members or administrators can submit committee evaluations."))

        if not self.eval_line_ids:
            raise UserError(_("No competencies found to evaluate."))

        # Ensure every assigned SPMC assessor has an individual evaluation record before checking completion
        self._sync_spmc_eval_records()
        user_spmc_eval = self.spmc_eval_ids.filtered(lambda e: e.user_id.id == user.id)

        if user_spmc_eval:
            if user_spmc_eval[0].submitted and not is_admin:
                raise UserError(_("You have already submitted your SPMC evaluation."))
            rated_line_ids = set(user_spmc_eval[0].line_ids.filtered(lambda l: bool(l.score)).mapped('eval_line_id.id'))
            unrated = self.eval_line_ids.filtered(lambda el: el.id not in rated_line_ids)
            if unrated:
                names = ', '.join(unrated.mapped('competency_id.name'))
                raise UserError(_("Incomplete SPMC Evaluation! Please rate all competencies before submitting. Missing: %s") % names)

            now = fields.Datetime.now()
            user_spmc_eval[0].write({
                'submitted': True,
                'submitted_date': now,
            })

            has_doc = bool(self.spmc_assessment_document)
            if has_doc:
                # When committee document is uploaded, submitter's evaluation represents the full committee.
                # Auto-complete all other assigned SPMC members with the submitter's score and line ratings.
                submitter_score = user_spmc_eval[0].score
                submitter_lines_by_eval_id = {l.eval_line_id.id: l.score for l in user_spmc_eval[0].line_ids if l.score}
                other_evals = self.spmc_eval_ids.filtered(lambda e: e.id != user_spmc_eval[0].id)
                if other_evals:
                    other_evals.with_context(skip_candidate_refresh=True).write({
                        'submitted': True,
                        'submitted_date': now,
                        'score': submitter_score,
                    })
                    lines_by_score = {}
                    for l in other_evals.mapped('line_ids'):
                        score_to_set = submitter_lines_by_eval_id.get(l.eval_line_id.id) or l.eval_line_id.spmc_score
                        if score_to_set and l.score != score_to_set:
                            lines_by_score.setdefault(score_to_set, []).append(l.id)
                    LineModel = self.env['succession.candidate.spmc.eval.line'].with_context(skip_candidate_refresh=True)
                    for score_val, l_ids in lines_by_score.items():
                        LineModel.browse(l_ids).write({'score': score_val})
                all_submitted = True
            else:
                all_submitted = all(e.submitted for e in self.spmc_eval_ids)

            write_vals = {
                'spmc_evaluation_submitted': all_submitted,
                'spmc_evaluation_date': now if all_submitted else False,
            }
            if not self.spmc_assigned_user_id:
                write_vals['spmc_assigned_user_id'] = user.id
            self.sudo().with_context(force_write=True).write(write_vals)
        else:
            unrated = self.eval_line_ids.filtered(lambda l: not l.spmc_score)
            if unrated:
                names = ', '.join(unrated.mapped('competency_id.name'))
                raise UserError(_("Incomplete SPMC Evaluation! Please record committee ratings for all competencies before submitting. Missing: %s") % names)

            now = fields.Datetime.now()
            has_doc = bool(self.spmc_assessment_document)
            if has_doc and self.spmc_eval_ids:
                self.spmc_eval_ids.write({
                    'submitted': True,
                    'submitted_date': now,
                })
                all_submitted = True
            else:
                all_submitted = not self.spmc_eval_ids or all(e.submitted for e in self.spmc_eval_ids)

            write_vals = {
                'spmc_evaluation_submitted': all_submitted,
                'spmc_evaluation_date': now if all_submitted else False,
            }
            if not self.spmc_assigned_user_id:
                write_vals['spmc_assigned_user_id'] = user.id
            self.sudo().with_context(force_write=True).write(write_vals)

        self.sudo()._compute_spmc_score()
        self.sudo()._compute_succession_competency_score()
        self.sudo()._refresh_assessment_scores()

        # Mark pending SPMC To-Do activity as completed
        try:
            self.with_context(mail_notify_noemail=True, mail_notify_force_send=False, mail_post_autofollow=False).activity_feedback(['mail.mail_activity_data_todo'], user_id=user.id)
        except Exception:
            pass

        total_evals = len(self.spmc_eval_ids)
        submitted_evals = len(self.spmc_eval_ids.filtered(lambda e: e.submitted))
        has_doc = bool(self.spmc_assessment_document)
        doc_info = f"<li><b>Attached Document:</b> {self.spmc_assessment_document_filename or 'PDF Document'}</li>" if has_doc else ""

        if user_spmc_eval:
            if all_submitted:
                body_msg = _(
                    "<b>SPMC Committee Competency Evaluation — Final Submission Complete</b><br/>"
                    "All %d assigned committee members have completed and submitted their evaluations.<br/>"
                    "<ul>"
                    "<li><b>Last Submitted By:</b> %s</li>"
                    "<li><b>Submission Date:</b> %s</li>"
                    "<li><b>Assessor Score:</b> %.1f%%</li>"
                    "<li><b>Combined Committee Score:</b> %.1f%%</li>"
                    "%s"
                    "</ul>"
                ) % (total_evals, user.name, fields.Date.today(), user_spmc_eval[0].score, self.spmc_score, doc_info)
                notif_msg = _('All %d committee evaluations for %s have been submitted (Combined Score: %.1f%%).') % (total_evals, self.employee_id.name, self.spmc_score)
            else:
                body_msg = _(
                    "<b>SPMC Committee Member Evaluation Submitted</b><br/>"
                    "<ul>"
                    "<li><b>Assessor:</b> %s</li>"
                    "<li><b>Progress:</b> %d of %d committee evaluations submitted</li>"
                    "<li><b>Assessor Score:</b> %.1f%%</li>"
                    "<li><b>Current Committee Score:</b> %.1f%%</li>"
                    "%s"
                    "</ul>"
                ) % (user.name, submitted_evals, total_evals, user_spmc_eval[0].score, self.spmc_score, doc_info)
                notif_msg = _('Your individual SPMC evaluation for %s was submitted (%d of %d committee members submitted).') % (self.employee_id.name, submitted_evals, total_evals)
        else:
            body_msg = _(
                "<b>SPMC Committee Competency Evaluation Submitted</b><br/>"
                "<ul>"
                "<li><b>Submitted By:</b> %s</li>"
                "<li><b>Submission Date:</b> %s</li>"
                "<li><b>Committee Score:</b> %.1f%%</li>"
                "%s"
                "</ul>"
            ) % (user.name, fields.Date.today(), self.spmc_score, doc_info)
            notif_msg = _('SPMC committee evaluation for %s successfully submitted (Score: %.1f%%).') % (self.employee_id.name, self.spmc_score)

        self.with_context(mail_notify_noemail=True, mail_notify_force_send=False, mail_post_autofollow=False).message_post(body=body_msg)

        ppdd_users = self._get_group_users(
            'bunna_succession_management.group_succession_ppdd',
            'bunna_succession_management.group_succession_ppdd_manager',
        )
        self._send_succession_notification(
            ppdd_users,
            summary=_('SPMC Evaluation Submitted: %s') % self.employee_id.name,
            body_text=notif_msg,
            button_label=_('Open Candidate Assessment'),
            schedule_todo=False,
            send_discuss=True,
            send_inbox=True,
        )

        return self._notify_and_reload(
            _('SPMC Evaluation Submitted'),
            notif_msg,
        )

    def action_download_spmc_assessment_document(self):
        """Allow authorized SPMC and PPDD users to download the committee assessment document."""
        self.ensure_one()
        user = self.env.user
        is_spmc = user.has_group('bunna_succession_management.group_succession_spmc')
        is_ppdd = (
            user.has_group('bunna_succession_management.group_succession_ppdd') or
            user.has_group('bunna_succession_management.group_succession_ppdd_manager')
        )
        is_admin = bool(user.has_group('bunna_succession_management.group_succession_admin') or user._is_admin() or user.id in (SUPERUSER_ID, 1))
        if not (is_spmc or is_ppdd or is_admin):
            raise AccessError(_("Security Restriction: Only SPMC committee members and PPDD officers are authorized to view or download the committee assessment document."))
        if not self.spmc_assessment_document:
            raise UserError(_("No committee assessment document has been uploaded for this candidate."))
        filename = self.spmc_assessment_document_filename or 'Committee_Assessment_Document.pdf'
        return {
            'type': 'ir.actions.act_url',
            'url': f'/web/content?model=succession.candidate&id={self.id}&field=spmc_assessment_document&filename={filename}&download=true',
            'target': 'self',
        }

    def action_open_my_spmc_evaluation(self):
        """Open the competency rating modal for the current SPMC assessor's individual evaluation.

        Each assigned committee member submits their evaluation independently.
        This opens the first unrated (or first) competency in the current user's
        succession.candidate.spmc.eval.line sequence.
        """
        self.ensure_one()
        user = self.env.user
        is_admin = bool(user.has_group('bunna_succession_management.group_succession_admin') or user._is_admin() or user.id in (SUPERUSER_ID, 1))
        is_spmc = user.has_group('bunna_succession_management.group_succession_spmc')
        has_assigned_spmc = bool(self.spmc_assigned_user_id or self.spmc_assessor_ids)
        if has_assigned_spmc:
            is_assigned_spmc = bool(
                user._is_admin() or user.id in (SUPERUSER_ID, 1) or
                (self.spmc_assigned_user_id and self.spmc_assigned_user_id.id == user.id) or
                (self.spmc_assessor_ids and user.id in self.spmc_assessor_ids.ids)
            )
        else:
            is_assigned_spmc = bool(
                user.has_group('bunna_succession_management.group_succession_spmc') or
                user._is_admin() or user.id in (SUPERUSER_ID, 1)
            )

        if not (is_assigned_spmc or is_admin):
            raise AccessError(_(
                "Security Restriction: Only assigned SPMC committee members can rate competencies."
            ))

        if not self.eval_line_ids:
            raise UserError(_("No competencies found to evaluate. Please ensure role competency mapping is configured."))

        # Ensure the assessor has an spmc_eval record and competency lines
        my_eval = self.spmc_eval_ids.filtered(lambda e: e.user_id.id == user.id)
        if not my_eval:
            my_eval = self.env['succession.candidate.spmc.eval'].sudo().create({
                'candidate_id': self.id,
                'user_id': user.id,
            })
            if not has_assigned_spmc and user.id not in self.spmc_assessor_ids.ids:
                self.sudo().write({'spmc_assessor_ids': [(4, user.id)]})
        else:
            my_eval = my_eval[0]

        if my_eval.submitted and not is_admin:
            raise UserError(_(
                "You have already submitted your SPMC evaluation for this candidate. "
                "Contact an administrator to reopen if corrections are required."
            ))

        # Sync missing eval lines for this assessor
        existing_eval_line_ids = set(my_eval.line_ids.mapped('eval_line_id.id'))
        new_lines = []
        for el in self.eval_line_ids:
            if el.id not in existing_eval_line_ids:
                new_lines.append({'spmc_eval_id': my_eval.id, 'eval_line_id': el.id})
        if new_lines:
            self.env['succession.candidate.spmc.eval.line'].sudo().create(new_lines)
            my_eval.invalidate_recordset()

        # Open the first unrated competency line (or first if all rated)
        unrated = my_eval.line_ids.filtered(lambda l: not l.score)
        # We navigate via the eval_line_id (succession.candidate.eval.line) for the shared modal
        eval_line_to_open = unrated[0].eval_line_id if unrated else my_eval.line_ids[0].eval_line_id if my_eval.line_ids else False

        if not eval_line_to_open:
            raise UserError(_("No competency lines to evaluate. Please contact PPDD to load role competencies."))

        return eval_line_to_open.action_open_eval_modal()

    def action_submit_self_evaluation(self):
        """Candidate formally signs off and submits their self-assessment."""
        self.ensure_one()
        user = self.env.user
        emp = self.sudo().employee_id
        is_admin = bool(user.has_group('bunna_succession_management.group_succession_admin') or user._is_admin() or user.id in (SUPERUSER_ID, 1))
        is_self = bool(emp and emp.user_id and emp.user_id.id == user.id)

        if not (is_self or is_admin):
            raise AccessError(_("Security Restriction: Only the candidate (%s) or an Administrator can submit this self-assessment.") % (emp.name or 'Employee'))

        if not self.eval_line_ids:
            raise UserError(_("No competencies found to evaluate."))

        unrated = self.eval_line_ids.filtered(lambda l: not l.self_score)
        if unrated:
            names = ', '.join(unrated.mapped('competency_id.name'))
            raise UserError(_("Incomplete Self-Assessment! Please complete ratings for all competencies before submitting. Missing: %s") % names)

        self.sudo().write({
            'self_evaluation_submitted': True,
            'self_evaluation_date': fields.Datetime.now(),
        })
        self.sudo()._compute_self_assessment_score()
        self.sudo()._compute_succession_competency_score()
        self.sudo()._refresh_assessment_scores()

        # Mark pending self-assessment To-Do activity as completed
        try:
            self.with_context(mail_notify_force_send=False, mail_post_autofollow=False).activity_feedback(['mail.mail_activity_data_todo'], user_id=user.id)
        except Exception:
            pass

        self.with_context(mail_notify_force_send=False, mail_post_autofollow=False).message_post(body=_(
            "<b>Candidate Self-Assessment Submitted</b><br/>"
            "<ul>"
            "<li><b>Submitted By:</b> %s</li>"
            "<li><b>Submission Date:</b> %s</li>"
            "<li><b>Self Score:</b> %.1f%%</li>"
            "</ul>"
        ) % (user.name, fields.Date.today(), self.self_assessment_score))

        return self._notify_and_reload(
            _('Self-Assessment Submitted'),
            _('Your self-assessment for %s has been submitted successfully.') % (self.critical_position_id.job_id.name or 'Critical Role'),
        )


    # --- Tenure ---
    current_tenure_months = fields.Integer(
        string='Experience (Months)', compute='_compute_tenure', store=True)

    # ==========================================================================
    # COMPUTE METHODS
    # ==========================================================================

    @api.depends('employee_id', 'critical_position_id')
    def _compute_display_name(self):
        for rec in self:
            emp_sudo = rec.sudo().employee_id
            emp = emp_sudo.name if emp_sudo else '?'
            pos = rec.critical_position_id.display_name if rec.critical_position_id else '?'
            rec.display_name = '%s → %s' % (emp, pos)

    @api.depends('employee_id')
    def _compute_tenure(self):
        from dateutil.relativedelta import relativedelta
        from odoo.fields import Date
        for rec in self:
            emp = rec.employee_id
            if emp:
                # Find the earliest contract start date for this employee
                oldest_contract = self.env['hr.version'].sudo().search([
                    ('employee_id', '=', emp.id),
                    ('contract_date_start', '!=', False)
                ], order='contract_date_start asc', limit=1)
                
                if oldest_contract:
                    start_date = oldest_contract.contract_date_start
                    end_date = Date.today()
                    # Try to get termination date if it exists
                    if hasattr(emp, 'service_termination_date') and getattr(emp, 'service_termination_date'):
                        end_date = emp.service_termination_date
                    elif hasattr(emp, 'departure_date') and getattr(emp, 'departure_date'):
                        end_date = emp.departure_date
                        
                    delta = relativedelta(end_date, start_date)
                    rec.current_tenure_months = delta.years * 12 + delta.months
                else:
                    rec.current_tenure_months = 0
            else:
                rec.current_tenure_months = 0

    @api.depends('employee_id')
    def _compute_pms_score(self):
        for rec in self:
            if rec.latest_pms_score and not self.env.context.get('force_recompute_pms'):
                # Preserve existing PMS score if already set
                continue
            pms_score = 0.0
            if rec.employee_id:
                if hasattr(rec.employee_id, 'pms_score') and rec.employee_id.pms_score:
                    pms_score = float(rec.employee_id.pms_score)
                elif hasattr(rec.employee_id, 'contract_id') and rec.employee_id.contract_id and hasattr(rec.employee_id.contract_id, 'pms_score') and rec.employee_id.contract_id.pms_score:
                    pms_score = float(rec.employee_id.contract_id.pms_score)
                elif 'hr.version' in self.env:
                    ver = self.env['hr.version'].sudo().search([
                        ('employee_id', '=', rec.employee_id.id),
                    ], order='id desc', limit=1)
                    if ver and hasattr(ver, 'pms_score') and ver.pms_score:
                        pms_score = float(ver.pms_score)
                if not pms_score and 'hr.pms.result' in self.env:
                    result = self.env['hr.pms.result'].sudo().search([
                        ('employee_id', '=', rec.employee_id.id),
                    ], order='id desc', limit=1)
                    if result:
                        pms_score = getattr(result, 'final_score', 0.0) or 0.0
                if not pms_score and 'hr.appraisal' in self.env:
                    appraisal = self.env['hr.appraisal'].sudo().search([
                        ('employee_id', '=', rec.employee_id.id),
                        ('state', '=', 'done'),
                    ], order='date_close desc', limit=1)
                    if appraisal:
                        pms_score = getattr(appraisal, 'rating', 0.0) or 0.0
            rec.latest_pms_score = pms_score

    @api.depends('eval_line_ids.score', 'eval_line_ids.manager_score',
                 'eval_line_ids.required_proficiency', 'eval_line_ids.achievement_status',
                 'competency_gap_ids', 'competency_gap_ids.achievement_status')
    def _compute_competency_summary(self):
        for rec in self:
            # 1. Primary: Compute directly from Succession Competency Evaluation lines
            if rec.eval_line_ids:
                total = len(rec.eval_line_ids)
                gap_lines = rec.eval_line_ids.filtered(lambda l: l.achievement_status == 'below')
                rec.competency_gap_count = len(gap_lines)
                rec.competency_eligible = (rec.competency_gap_count == 0)
                met = total - rec.competency_gap_count
                rec.competency_match_percent = round((met / total) * 100, 1) if total else 0.0
            # 2. Fallback to competency_gap_ids if populated
            elif rec.competency_gap_ids:
                total = len(rec.competency_gap_ids)
                gap_count = len(rec.competency_gap_ids.filtered(lambda g: g.achievement_status == 'below'))
                rec.competency_gap_count = gap_count
                rec.competency_eligible = (gap_count == 0)
                met = total - gap_count
                rec.competency_match_percent = round((met / total) * 100, 1) if total else 0.0
            else:
                rec.competency_gap_count = 0
                rec.competency_match_percent = 0.0
                rec.competency_eligible = False

    @api.depends('employee_id', 'latest_pms_score', 'competency_match_percent')
    def _compute_9box_ratings(self):
        """
        Dynamically determine candidate 9-box ratings based on the
        score ranges defined directly on each 9-box cell configuration.
        """
        cells = self.env['succession.ninebox.cell'].search([])
        for rec in self:
            pms = rec.latest_pms_score or 0.0
            pot_pct = rec.competency_match_percent or 0.0

            # 1. Determine Performance Rating based on configured PMS ranges
            # Normalize PMS to cell range scale (typically 0-100)
            max_cell_pms = max(cells.mapped('max_pms_score')) if cells else 100.0
            if max_cell_pms > 5.0 and 0.0 < pms <= 5.0:
                pms_for_cell = (pms / 5.0) * 100.0
            elif max_cell_pms <= 5.0 and pms > 5.0:
                pms_for_cell = (pms / 100.0) * 5.0
            else:
                pms_for_cell = pms

            perf_rating = False
            for pr in ['high', 'medium', 'low']:
                pr_cells = cells.filtered(lambda c: c.performance_rating == pr)
                if pr_cells:
                    min_p = min(pr_cells.mapped('min_pms_score'))
                    max_p = max(pr_cells.mapped('max_pms_score'))
                    if min_p <= pms_for_cell <= max_p:
                        perf_rating = pr
                        break

            # Fallback / boundary handling for performance
            if not perf_rating and cells:
                high_cells = cells.filtered(lambda c: c.performance_rating == 'high')
                if high_cells and pms_for_cell >= min(high_cells.mapped('min_pms_score')):
                    perf_rating = 'high'
                else:
                    med_cells = cells.filtered(lambda c: c.performance_rating == 'medium')
                    if med_cells and pms_for_cell >= min(med_cells.mapped('min_pms_score')):
                        perf_rating = 'medium'
                    else:
                        perf_rating = 'low'
            elif not perf_rating:
                perf_rating = 'high' if pms_for_cell >= 85.0 else ('medium' if pms_for_cell >= 70.0 else 'low')

            # 2. Determine Potential Rating based on configured Competency Match ranges
            pot_rating = False
            for pot in ['high', 'medium', 'low']:
                pot_cells = cells.filtered(lambda c: c.potential_rating == pot)
                if pot_cells:
                    min_cm = min(pot_cells.mapped('min_potential_match'))
                    max_cm = max(pot_cells.mapped('max_potential_match'))
                    if min_cm <= pot_pct <= max_cm:
                        pot_rating = pot
                        break

            # Fallback / boundary handling for potential
            if not pot_rating and cells:
                high_pot_cells = cells.filtered(lambda c: c.potential_rating == 'high')
                if high_pot_cells and pot_pct >= min(high_pot_cells.mapped('min_potential_match')):
                    pot_rating = 'high'
                else:
                    med_pot_cells = cells.filtered(lambda c: c.potential_rating == 'medium')
                    if med_pot_cells and pot_pct >= min(med_pot_cells.mapped('min_potential_match')):
                        pot_rating = 'medium'
                    else:
                        pot_rating = 'low'
            elif not pot_rating:
                pot_rating = 'high' if pot_pct >= 80.0 else ('medium' if pot_pct >= 60.0 else 'low')

            rec.performance_rating = perf_rating
            rec.potential_rating = pot_rating

            # 3. Match the exact 9-box cell corresponding to (performance_rating, potential_rating)
            matched_cell = cells.filtered(
                lambda c: c.performance_rating == perf_rating and c.potential_rating == pot_rating
            )
            if matched_cell:
                rec.nine_box_label = matched_cell[0].name
                rec.is_high_potential = (pot_rating == 'high' and perf_rating == 'high')
            else:
                rec.nine_box_label = 'Not Assessed'
                rec.is_high_potential = False

    @api.depends('performance_rating', 'potential_rating', 'latest_pms_score', 'competency_match_percent')
    def _compute_9box_label(self):
        """Compute human-readable 9-box cell label dynamically from configured cell definitions."""
        cells = self.env['succession.ninebox.cell'].search([])
        for rec in self:
            if rec.performance_rating and rec.potential_rating:
                coord_match = cells.filtered(
                    lambda c: c.performance_rating == rec.performance_rating and
                              c.potential_rating == rec.potential_rating
                )
                if coord_match:
                    rec.nine_box_label = coord_match[0].name
                    rec.is_high_potential = (coord_match[0].potential_rating == 'high' and coord_match[0].performance_rating == 'high')
                    continue
            rec.nine_box_label = 'Not Assessed'
            rec.is_high_potential = False

    @staticmethod
    def _parse_grade_numeric(raw_val):
        """Converts numerical or Roman numeral grade codes (e.g. 'XII', 'Grade 6', 'IX') to integer."""
        if not raw_val:
            return None
        s = str(raw_val).strip()
        # 1. Direct digits if any
        digits = ''.join(filter(str.isdigit, s))
        if digits:
            try:
                return int(digits)
            except Exception:
                pass
        # 2. Roman numerals used across Bunna Bank (e.g. I to XX)
        roman_map = {
            'I': 1, 'II': 2, 'III': 3, 'IV': 4, 'V': 5, 'VI': 6, 'VII': 7, 'VIII': 8, 'IX': 9, 'X': 10,
            'XI': 11, 'XII': 12, 'XIII': 13, 'XIV': 14, 'XV': 15, 'XVI': 16, 'XVII': 17, 'XVIII': 18,
            'XIX': 19, 'XX': 20,
        }
        cleaned = re.sub(r'(?i)grade|level|\s+|-|_', '', s).upper()
        if cleaned in roman_map:
            return roman_map[cleaned]
        for token in re.findall(r'[A-Za-z]+', s):
            tok_upper = token.upper()
            if tok_upper in roman_map:
                return roman_map[tok_upper]
        return None

    @api.depends('employee_id', 'critical_position_id', 'critical_position_id.required_grade_id', 'critical_position_id.job_id.grade')
    def _compute_grade_gap(self):
        for rec in self:
            emp = rec.sudo().employee_id
            cp = rec.critical_position_id

            target_grade_code = None
            target_name = ''
            target_grade_obj = (cp.required_grade_id or (cp.job_id and cp.job_id.grade)) if cp else False
            if target_grade_obj:
                target_name = (
                    getattr(target_grade_obj, 'grade_code', '')
                    or getattr(target_grade_obj, 'name', '')
                    or getattr(target_grade_obj, 'grade_name', '')
                    or getattr(target_grade_obj, 'display_name', '')
                    or ''
                )
                raw_code = getattr(target_grade_obj, 'grade_code', '') or getattr(target_grade_obj, 'code', '') or target_name
                target_grade_code = self._parse_grade_numeric(raw_code)

            emp_grade_code = None
            emp_grade_name = ''
            emp_grade_obj = getattr(emp, 'job_grade', False) or getattr(emp, 'grade_id', False)
            if emp_grade_obj:
                emp_grade_name = (
                    getattr(emp_grade_obj, 'grade_code', '')
                    or getattr(emp_grade_obj, 'grade_name', '')
                    or getattr(emp_grade_obj, 'name', '')
                    or getattr(emp_grade_obj, 'display_name', '')
                    or ''
                )
                raw_code = getattr(emp_grade_obj, 'grade_code', '') or getattr(emp_grade_obj, 'code', '') or emp_grade_name
                emp_grade_code = self._parse_grade_numeric(raw_code)

            gap = 0
            if target_grade_code is not None and emp_grade_code is not None:
                gap = max(target_grade_code - emp_grade_code, 0)
                if gap == 0:
                    disp = _('Same Grade / Direct Feeder')
                elif gap == 1:
                    disp = _('Feeder Grade (1 Step Below)')
                elif gap == 2:
                    disp = _('Feeder Grade (2 Steps Below)')
                else:
                    disp = _('Seniority Gap (%d Steps Below)') % gap
            elif emp_grade_name and target_name:
                disp = f"{emp_grade_name} -> {target_name}"
            else:
                disp = _('Grade Aligned')

            rec.grade_gap = gap
            rec.grade_gap_display = disp
            rec.current_grade_display = emp_grade_name or 'N/A'
            rec.target_grade_display = target_name or 'N/A'

    @api.depends('dev_plan_ids', 'dev_plan_ids.state', 'dev_plan_ids.overall_progress', 'dev_plan_ids.end_date')
    def _compute_active_idp_info(self):
        for rec in self:
            plans = rec.dev_plan_ids.filtered(lambda p: p.state not in ('cancelled',))
            active_plan = plans.filtered(lambda p: p.state in ('active', 'under_review'))
            if not active_plan and plans:
                active_plan = plans.filtered(lambda p: p.state in ('completed', 'completed_ahead')) or plans

            selected = active_plan[0] if active_plan else False
            rec.active_idp_id = selected
            if selected:
                rec.active_idp_progress = selected.overall_progress or 0
            elif 'hr.career.idp' in self.env and rec.employee_id:
                job_id = rec.critical_position_id.job_id.id if rec.critical_position_id and rec.critical_position_id.job_id else False
                career_idp = self.env['hr.career.idp'].sudo().search([
                    ('employee_id', '=', rec.employee_id.id),
                    ('target_job_id', '=', job_id),
                    ('state', 'not in', ['cancelled']),
                ], order='id desc', limit=1)
                if not career_idp:
                    career_idp = self.env['hr.career.idp'].sudo().search([
                        ('employee_id', '=', rec.employee_id.id),
                        ('state', 'not in', ['cancelled']),
                    ], order='id desc', limit=1)
                if career_idp and career_idp.line_ids:
                    total_lines = len(career_idp.line_ids)
                    done_lines = len(career_idp.line_ids.filtered(lambda l: l.status == 'completed'))
                    rec.active_idp_progress = int((done_lines / total_lines) * 100) if total_lines else 0
                else:
                    rec.active_idp_progress = 0
            else:
                rec.active_idp_progress = 0

    @api.depends('readiness_level_id', 'nomination_date', 'active_idp_id',
                 'active_idp_id.end_date', 'active_idp_id.actual_completion_date',
                 'active_idp_id.state')
    def _compute_target_readiness_date(self):
        today = fields.Date.today()
        for rec in self:
            target_date = False
            active_plan = rec.active_idp_id

            # Priority 1: Completed IDP (Ready Now!)
            if active_plan and active_plan.state in ('completed', 'completed_ahead'):
                target_date = active_plan.actual_completion_date or today

            # Priority 2: Ready for Deployment Level (Ready Now!)
            elif rec.readiness_level_id and rec.readiness_level_id.is_ready_for_deployment:
                target_date = today

            # Priority 3: Active IDP scheduled End Date
            elif active_plan and active_plan.end_date:
                target_date = active_plan.end_date

            # Priority 4: Calculated from Readiness Level Month Horizon
            elif rec.readiness_level_id:
                base_date = rec.nomination_date or today
                months = rec.readiness_level_id.max_months or 12
                target_date = base_date + relativedelta(months=months)

            # Fallback
            if not target_date:
                target_date = today + relativedelta(years=1)

            rec.target_readiness_date = target_date
            rec.target_readiness_year = target_date.year

            # Format human-friendly display
            if rec.readiness_level_id and rec.readiness_level_id.is_ready_for_deployment:
                rec.target_readiness_display = _("Ready Now (Immediate)")
            else:
                rec.target_readiness_display = target_date.strftime("%B %Y")

    @api.depends('final_assessment_score', 'assessment_status', 'competency_match_percent',
                 'latest_pms_score', 'nine_box_label', 'is_high_potential', 'grade_gap')
    def _compute_system_readiness_suggestion(self):
        """
        Intelligent Multi-Factor Readiness Determination (BRD FR-TAR-002, FR-TAR-006, FR-SEL-005).
        Combines:
        1. Succession Final Assessment Score (Exam + Manager + SPMC + PMS).
        2. Role Competency Match % from Gap Analysis (if competencies mapped).
        3. 9-Box Grid Position & PMS Performance Consistency.
        4. Career Job Grade Gap.
        """
        levels = self.env['succession.readiness.level'].search([('active', '=', True)], order='sequence asc, id asc')
        ready_now = levels[0] if levels else False
        ready_soon = levels[1] if len(levels) > 1 else ready_now
        ready_later = levels[-1] if levels else False

        for rec in self:
            if not levels or rec.assessment_result == 'fail':
                rec.system_readiness_suggestion_id = False
                continue

            final_score = rec.final_assessment_score or 0.0
            comp_match = rec.competency_match_percent or 0.0
            pms = rec.latest_pms_score or 0.0
            if 0.0 < pms <= 5.0:
                pms = (pms / 5.0) * 100.0
            nine_box = (rec.nine_box_label or '').lower()
            is_star = bool(rec.is_high_potential or 'star' in nine_box or 'high potential' in nine_box)
            is_assessed = bool(rec.assessment_status in ('ready', 'finalized') and final_score > 0)
            gg = rec.grade_gap or 0

            # Advisory Recommendation derived from holistic multi-rater assessment and 9-Box
            # (HR/PPDD holds explicit authority to set official candidate readiness level)

            # Standard Rule 1: Succession Assessment has been scored (Multi-Rater, Exam, PMS)
            if is_assessed:
                if final_score >= 80.0 and (pms >= 75.0 or is_star) and gg <= 1:
                    rec.system_readiness_suggestion_id = ready_now
                elif final_score >= 60.0 or is_star or pms >= 80.0:
                    rec.system_readiness_suggestion_id = ready_soon
                else:
                    rec.system_readiness_suggestion_id = ready_later

            # Standard Rule 2: Competency Gap Analysis has been evaluated with mapped competencies (> 0%)
            elif comp_match > 0:
                if comp_match >= 85.0 and (pms >= 75.0 or is_star) and gg <= 1:
                    rec.system_readiness_suggestion_id = ready_now
                elif comp_match >= 60.0 or is_star or pms >= 80.0:
                    rec.system_readiness_suggestion_id = ready_soon
                else:
                    rec.system_readiness_suggestion_id = ready_later

            # Standard Rule 3: Baseline Nomination stage (Evaluated on PMS Appraisal & 9-Box position)
            else:
                if is_star and pms >= 85.0:
                    rec.system_readiness_suggestion_id = ready_soon
                elif pms >= 75.0 or 'solid' in nine_box:
                    rec.system_readiness_suggestion_id = ready_soon
                else:
                    rec.system_readiness_suggestion_id = ready_later


    # ==========================================================================
    # WORKFLOW ACTIONS
    # ==========================================================================

    # ==========================================================================
    # ASSESSMENT ENGINE
    # ==========================================================================

    _ASSESSED_STATES = ('assessed', 'approved', 'placed')

    def _compute_assessment_pass_mark(self):
        cfg = self.env['succession.assessment.config'].get_config()
        for rec in self:
            rec.assessment_pass_mark = cfg.pass_mark

    def _assessment_lines(self):
        self.ensure_one()
        return self.assessment_result_ids.filtered(lambda l: l.component_id.enabled)

    @api.depends('state', 'assessment_done', 'latest_pms_score', 'competency_eval_score',
                 'self_assessment_score', 'spmc_score',
                 'assessment_result_ids.score', 'assessment_result_ids.score_entered',
                 'assessment_result_ids.waived', 'assessment_result_ids.waiver_reason',
                 'assessment_result_ids.component_id', 'assessment_result_ids.contribution')
    def _compute_assessment_scores(self):
        cfg = self.env['succession.assessment.config'].get_config()
        has_components = bool(cfg.component_ids.filtered('enabled'))
        for rec in self:
            if not rec.assessment_criteria_synced:
                rec.assessment_status = 'pending'
                rec.final_assessment_score = 0.0
                rec.assessment_result = False
                rec.assessment_breakdown_display = _('Assessment Plan not synchronized with employee.')
                continue
            lines = rec._assessment_lines()
            all_waived = bool(lines and all(l.waived for l in lines))
            final = round(sum(lines.mapped('contribution')), 2)
            missing = lines.filtered(
                lambda l: l.component_id.mandatory and not l.waived and not l.is_scored)
            touched = lines.filtered(lambda l: l.waived or l.is_scored)
            if rec.assessment_done or rec.state in rec._ASSESSED_STATES:
                status = 'finalized'
            elif not lines:
                status = 'pending' if has_components else 'ready'
            elif not missing:
                status = 'ready'
            elif touched:
                status = 'partial'
            else:
                status = 'pending'
            rec.assessment_status = status
            # Final assessment score is published ONLY when assessment is complete (ready or finalized)
            # While in draft/nominated and assessments are still in progress/pending, final score remains 0.00
            if (status in ('ready', 'finalized') or rec.assessment_done or rec.state in rec._ASSESSED_STATES) and lines:
                rec.final_assessment_score = final
            else:
                rec.final_assessment_score = 0.0
            if all_waived:
                rec.assessment_result = 'waived'
            elif status in ('ready', 'finalized') and lines.filtered('is_applicable'):
                rec.assessment_result = 'pass' if final >= cfg.pass_mark else 'fail'
            else:
                rec.assessment_result = False
            rec.assessment_breakdown_display = rec._format_breakdown_display()

    def _format_breakdown_display(self):
        self.ensure_one()
        lines = self._assessment_lines()
        if not lines:
            return _('No active assessment components.')
        if all(l.waived for l in lines):
            return _('All assessment components marked Not Applicable (N/A) with recorded justification.')
        parts = []
        for l in lines:
            cname = l.component_id.name
            if l.waived:
                reason = (' [%s]' % l.waiver_reason) if l.waiver_reason else ''
                parts.append('%s: N/A%s' % (cname, reason))
            elif l.is_scored or l.component_id.source == 'pms':
                if l.component_id.source == 'pms' and 0.0 < (self.latest_pms_score or 0.0) <= 5.0 and l.max_score > 5.0:
                    parts.append('%s (%.1f%% wt): %.2f/5.0 (%.0f%%) (%.2f pts)' % (
                        cname, l.effective_weight, self.latest_pms_score, l.normalized_score, l.contribution))
                else:
                    parts.append('%s (%.1f%% wt): %.1f/%.0f (%.2f pts)' % (
                        cname, l.effective_weight, l.effective_score, l.max_score, l.contribution))
            else:
                if l.component_id.source == 'competency_eval' and l.effective_score > 0:
                    parts.append('%s (%.1f%% wt): In Progress (%.1f pts)' % (
                        cname, l.effective_weight, l.contribution))
                else:
                    parts.append('%s (%.1f%% wt): Pending' % (cname, l.effective_weight))
        cfg = self.env['succession.assessment.config'].get_config()
        label = "Average Score" if cfg.scoring_method == 'average' else "Total Score"
        if self.assessment_status in ('ready', 'finalized'):
            return ' | '.join(parts) + (' | %s: %.2f%% (Pass Mark: %.2f%%)' % (label, self.final_assessment_score, cfg.pass_mark))
        else:
            return ' | '.join(parts) + (' | Assessment In Progress (Pass Mark: %.2f%%)' % cfg.pass_mark)

    def _refresh_assessment_scores(self):
        cands = self.sudo().with_context(force_write=True)
        for fname in ('competency_eval_score', 'self_assessment_score', 'spmc_score',
                      'succession_competency_score', 'competency_breakdown_display',
                      'final_assessment_score', 'assessment_result', 'assessment_status',
                      'assessment_breakdown_display'):
            field = cands._fields.get(fname)
            if field and field.store and field.compute:
                cands.env.add_to_compute(field, cands)
        cands.assessment_result_ids._compute_line()
        cands.assessment_result_ids._compute_source_type_display()
        cands.mapped('final_assessment_score')

    def _ensure_assessment_results(self):
        """Create or update a result line for every enabled component using ORM upsert."""
        cfg = self.env['succession.assessment.config'].get_config()
        components = cfg.component_ids.filtered(lambda c: c.enabled and c.active)

        ResultModel = self.env['succession.candidate.assessment.result'].sudo()

        for rec in self:
            if rec.assessment_done and rec.state in ('assessed', 'approved', 'placed'):
                continue
            if not rec.id:
                continue
            if not rec.assessment_criteria_synced:
                continue

            pos = rec.critical_position_id
            if pos and not pos.assessment_line_ids:
                pos._ensure_assessment_lines()

            pos_lines = pos.assessment_line_ids if pos else self.env['succession.critical.position.assessment.line'].browse()

            for comp in components:
                comp_id = comp.id
                pl = pos_lines.filtered(lambda l, cid=comp_id: l.component_id.id == cid)
                if pl:
                    weight = pl[0].weight if pl[0].enabled else 0.0
                    max_score = pl[0].max_score or 100.0
                    is_disabled = not pl[0].enabled
                else:
                    weight = comp.weight or 0.0
                    max_score = comp.max_score or 100.0
                    is_disabled = False

                # In-memory lookup and selective write to avoid redundant queries and compute triggers
                existing = rec.assessment_result_ids.filtered(lambda r, cid=comp_id: r.component_id.id == cid)[:1]
                if existing:
                    update_vals = {}
                    if existing.max_score != max_score:
                        update_vals['max_score'] = max_score
                    if not existing.score_entered and existing.weight != weight:
                        update_vals['weight'] = weight
                    if update_vals:
                        existing.with_context(force_write=True).write(update_vals)
                else:
                    ResultModel.create({
                        'candidate_id': rec.id,
                        'component_id': comp_id,
                        'weight': weight,
                        'max_score': max_score,
                        'waived': is_disabled,
                        'score': 0.0,
                        'score_entered': False,
                    })

            rec.invalidate_recordset(['assessment_result_ids'])

    def _check_assessment_ready(self):
        self.ensure_one()
        if self.state != 'nominated':
            raise UserError(_('Only candidates in "Nominated" status can be marked as Assessed.'))

        if not self.assessment_criteria_synced:
            raise UserError(_(
                'Assessment criteria must be synced first before marking as Assessed. '
                'Please click "Sync Assessment Criteria" in the header toolbar.'
            ))

        # Check Testing & Appraisal Components
        missing = self._assessment_lines().filtered(
            lambda l: l.component_id.mandatory and not l.waived and not l.is_scored)
        if missing:
            raise UserError(_(
                'Cannot mark as Assessed! Please record the assessment scores '
                '(click "Record Assessment Scores" above) before completing the assessment.\n\n'
                'Pending Assessment Components: %s'
            ) % ', '.join(missing.mapped('component_id.name')))

        # Check Multi-Rater Competency Evaluation
        comp_res = self.assessment_result_ids.filtered(
            lambda l: l.component_id.source == 'competency_eval')
        if not (comp_res and comp_res[0].waived):
            if not self.eval_line_ids:
                raise UserError(_(
                    'Cannot mark as Assessed! No competencies are loaded for this candidate. '
                    'Please click "Load Role Competencies" in the Competency Evaluation Matrix.'
                ))

            pending_raters = []
            if self.plan_include_manager:
                if not self.manager_evaluation_submitted:
                    mgr_missing = self.eval_line_ids.filtered(lambda l: not l.manager_score)
                    if mgr_missing:
                        pending_raters.append(
                            _("• Direct Manager Evaluation: %d competencies pending (%s)") % (
                                len(mgr_missing), ', '.join(mgr_missing.mapped('competency_id.name'))
                            )
                        )
                    else:
                        pending_raters.append(_("• Direct Manager Evaluation: Pending submission"))
            if self.plan_include_spmc:
                if self.spmc_eval_ids:
                    unsubmitted = self.spmc_eval_ids.filtered(lambda e: not e.submitted)
                    if unsubmitted:
                        names = ', '.join(unsubmitted.mapped('user_id.name'))
                        pending_raters.append(
                            _("• SPMC Committee Evaluation: Pending separate submission from %d assessor(s) (%s)") % (
                                len(unsubmitted), names
                            )
                        )
                elif not self.spmc_evaluation_submitted:
                    spmc_missing = self.eval_line_ids.filtered(lambda l: not l.spmc_score)
                    if spmc_missing:
                        pending_raters.append(
                            _("• SPMC Committee Evaluation: %d competencies pending (%s)") % (
                                len(spmc_missing), ', '.join(spmc_missing.mapped('competency_id.name'))
                            )
                        )
                    else:
                        pending_raters.append(_("• SPMC Committee Evaluation: Pending submission"))

            if pending_raters:
                raise UserError(_(
                    "Cannot mark as Assessed! According to the active Assessment Plan, all configured evaluators must complete their ratings before the assessment can be finalized.\n\n"
                    "Pending Evaluations:\n%s"
                ) % '\n'.join(pending_raters))

        if not self.readiness_level_id:
            raise UserError(_('Please assign an Official Readiness Level before marking this candidate as Assessed.'))

    def _assessment_breakdown_text(self):
        self.ensure_one()
        out = []
        for l in self._assessment_lines():
            if l.waived:
                out.append('%s: N/A (%s)' % (l.component_id.name, l.waiver_reason or '-'))
            elif l.is_applicable:
                out.append('%s: %.2f/%.0f x %.2f%% = %.2f pts' % (
                    l.component_id.name, l.effective_score, l.max_score,
                    l.effective_weight, l.contribution))
            else:
                out.append('%s: not applicable' % l.component_id.name)
        return '; '.join(out)

    def _log_candidate_event(self, action, comment):
        """Immutable governance log entry linked to this candidate."""
        self.ensure_one()
        valid_actions = dict(self.env['succession.governance.log']._fields['action'].selection or [])
        log_action = action if action in valid_actions else 'note'
        self.env['succession.governance.log'].sudo().create({
            'critical_position_id': self.critical_position_id.id,
            'candidate_id': self.id,
            'action': log_action,
            'comment': comment,
            'user_id': self.env.user.id,
        })

    @api.depends('assessment_done', 'state')
    def _compute_assessment_plan_locked(self):
        for rec in self:
            rec.assessment_plan_locked = bool(rec.assessment_done or rec.state in ('assessed', 'approved', 'placed', 'rejected'))

    def _get_plan_booleans_from_scope(self, scope):
        """Return dict of multi-rater competency boolean values for a given scope (Decoupled from exams)."""
        scope = scope or 'manager_only'
        if scope == 'manager_only':
            return {
                'plan_include_manager': True,
                'plan_include_self': False,
                'plan_include_spmc': False,
            }
        elif scope == 'manager_self':
            return {
                'plan_include_manager': True,
                'plan_include_self': True,
                'plan_include_spmc': False,
            }
        elif scope == 'manager_spmc':
            return {
                'plan_include_manager': True,
                'plan_include_self': False,
                'plan_include_spmc': True,
            }
        elif scope == 'full_360':
            return {
                'plan_include_manager': True,
                'plan_include_self': True,
                'plan_include_spmc': True,
            }
        return {}

    def _sync_plan_booleans_from_scope(self):
        """Synchronize multi-rater competency checkboxes based on the chosen assessment scope."""
        for rec in self:
            vals = rec._get_plan_booleans_from_scope(rec.assessment_scope)
            if not vals:
                continue
            if not isinstance(rec.id, int):
                for k, v in vals.items():
                    rec[k] = v
            else:
                diffs = {k: v for k, v in vals.items() if rec[k] != v}
                if diffs:
                    rec.with_context(skip_apply_scope=True).write(diffs)

    def _apply_assessment_scope(self):
        """Configure which components are active or waived and sync plan weights to result lines."""
        for rec in self:
            if rec.assessment_done or not rec.assessment_result_ids:
                continue

            # Update governance metadata if not already defined or locked
            if not rec.assessment_plan_locked and not rec.assessment_plan_defined_by_id:
                if not isinstance(rec.id, int):
                    rec.assessment_plan_defined_by_id = self.env.user
                    rec.assessment_plan_defined_date = fields.Datetime.now()
                else:
                    rec.with_context(skip_apply_scope=True).write({
                        'assessment_plan_defined_by_id': self.env.user.id,
                        'assessment_plan_defined_date': fields.Datetime.now(),
                    })

            # Derive assessment scope name from active multi-rater toggles
            if rec.plan_include_manager and not rec.plan_include_self and not rec.plan_include_spmc:
                computed_scope = 'manager_only'
            elif rec.plan_include_manager and rec.plan_include_self and not rec.plan_include_spmc:
                computed_scope = 'manager_self'
            elif rec.plan_include_manager and not rec.plan_include_self and rec.plan_include_spmc:
                computed_scope = 'manager_spmc'
            elif rec.plan_include_manager and rec.plan_include_self and rec.plan_include_spmc:
                computed_scope = 'full_360'
            else:
                computed_scope = 'custom'
            if rec.assessment_scope != computed_scope:
                if not isinstance(rec.id, int):
                    rec.assessment_scope = computed_scope
                else:
                    rec.with_context(skip_apply_scope=True).write({'assessment_scope': computed_scope})

            rec._refresh_assessment_scores()

    @api.onchange('assessment_scope')
    def _onchange_assessment_scope(self):
        if self.assessment_scope:
            self._sync_plan_booleans_from_scope()
            self._apply_assessment_scope()

    @api.onchange('plan_include_manager', 'plan_include_spmc')
    def _onchange_competency_plan_checkboxes(self):
        if self.plan_include_manager and not self.plan_include_spmc:
            self.assessment_scope = 'manager_only'
        elif self.plan_include_manager and self.plan_include_spmc:
            self.assessment_scope = 'manager_spmc'
        else:
            self.assessment_scope = 'custom'
        self._apply_assessment_scope()

    @api.onchange('plan_include_pms', 'plan_include_exam', 'weight_pms', 'weight_exam')
    def _onchange_exam_checkboxes(self):
        if not self.plan_include_pms:
            self.weight_pms = 0.0
        elif not self.weight_pms:
            self.weight_pms = 20.0

        if not self.plan_include_exam:
            self.weight_exam = 0.0
        elif not self.weight_exam:
            self.weight_exam = 20.0

        self._apply_assessment_scope()

    @api.constrains('plan_include_pms', 'pms_exemption_reason', 'weight_pms',
                    'plan_include_manager', 'plan_include_self', 'plan_include_spmc',
                    'plan_include_exam', 'exam_exemption_reason', 'weight_exam',
                    'spmc_assessor_ids')
    def _check_candidate_assessment_plan(self):
        for rec in self:
            # Only validate if the assessment plan has been explicitly defined via wizard and not skipping
            if not rec.assessment_plan_defined_date or self.env.context.get('skip_plan_validation'):
                continue
            if not (rec.plan_include_manager or rec.plan_include_spmc):
                raise ValidationError(_(
                    "At least one evaluator (Manager or SPMC Committee) must be enabled for Succession Competency Assessment."
                ))
            if rec.plan_include_spmc and not rec.spmc_assessor_ids:
                raise ValidationError(_(
                    "Designated SPMC Committee Assessors Required!\n\n"
                    "SPMC Committee Evaluation is enabled for candidate '%(cand)s', but no Designated SPMC Committee Assessors have been assigned.\n\n"
                    "Please assign at least one SPMC Committee Member under 'Assigned SPMC Assessors'.",
                    cand=rec.display_name,
                ))

            total_weight = rec.plan_total_weight
            if abs(total_weight - 100.0) > 0.01:
                # Provide informational notice rather than hard crash on draft
                pass

    def _sync_evaluator_scope_from_position(self):
        """Synchronize multi-rater evaluator flags and assigned SPMC assessors from the critical position."""
        for rec in self:
            pos = rec.critical_position_id
            if not pos or pos.plan_status not in ('active', 'draft', 'reopened'):
                continue
            if not (pos.plan_include_manager or pos.plan_include_self or pos.plan_include_spmc):
                continue
            inc_mgr = bool(pos.plan_include_manager)
            inc_spmc = bool(pos.plan_include_spmc)
            inc_self = bool(pos.plan_include_self and rec._default_plan_include_self())
            if inc_mgr and inc_spmc and inc_self:
                scope = 'full_360'
            elif inc_mgr and inc_spmc:
                scope = 'manager_spmc'
            elif inc_mgr and inc_self:
                scope = 'manager_self'
            elif inc_mgr:
                scope = 'manager_only'
            else:
                scope = 'custom'
            vals = {
                'assessment_scope': scope,
                'plan_include_manager': inc_mgr,
                'plan_include_self': inc_self,
                'plan_include_spmc': inc_spmc,
                'spmc_assessor_ids': [(6, 0, pos.spmc_assessor_ids.ids)],
                'spmc_assigned_user_id': pos.spmc_assessor_ids[0].id if pos.spmc_assessor_ids else False,
            }
            if isinstance(rec.id, int):
                rec.with_context(force_write=True, skip_apply_scope=True).write(vals)
                if inc_spmc:
                    rec._sync_spmc_eval_records()
            else:
                for k, v in vals.items():
                    rec[k] = v

    @api.onchange('critical_position_id')
    def _onchange_critical_position_id_plan(self):
        self._sync_evaluator_scope_from_position()

    @api.model_create_multi
    def create(self, vals_list):
        Emp = self.env['hr.employee'].sudo()
        for vals in vals_list:
            vals.setdefault('plan_include_exam', True)
            vals.setdefault('weight_exam', 20.0)
            vals.setdefault('plan_include_pms', True)
            vals.setdefault('weight_pms', 20.0)
            vals.setdefault('plan_include_manager', True)
            vals.setdefault('plan_include_spmc', True)
            emp_id = vals.get('employee_id')
            if emp_id:
                emp = Emp.browse(emp_id)
                if emp.exists():
                    if not vals.get('nominated_job_id'):
                        emp_job = emp.job_id or getattr(emp, 'job_position', False)
                        if emp_job:
                            vals['nominated_job_id'] = emp_job.id
                    if not vals.get('nominated_grade_id'):
                        emp_grade = emp.job_grade or getattr(emp, 'grade_id', False)
                        if emp_grade:
                            vals['nominated_grade_id'] = emp_grade.id
        recs = super().create(vals_list)
        self.env.registry.clear_cache()

        # Auto-populate assessment scope from critical position on creation
        for rec in recs:
            try:
                rec._sync_evaluator_scope_from_position()
            except Exception:
                pass
        return recs

    def write(self, vals):
        user = self.env.user
        is_admin_or_ppdd = self.env.su or \
                           user.has_group('bunna_succession_management.group_succession_ppdd') or \
                           user.has_group('bunna_succession_management.group_succession_ppdd_manager') or \
                           user.has_group('bunna_succession_management.group_succession_spmc') or \
                           user.has_group('bunna_succession_management.group_succession_admin') or \
                           user._is_admin() or user.id in (SUPERUSER_ID, 1)
        if not is_admin_or_ppdd and not self.env.context.get('force_write'):
            restricted_fields = {
                'critical_position_id', 'employee_id', 'readiness_level_id', 'state',
                'plan_include_exam', 'plan_include_pms', 'plan_include_manager',
                'plan_include_self', 'plan_include_spmc', 'assessment_scope',
                'weight_pms', 'weight_exam', 'weight_competency', 'spmc_assigned_user_id', 'spmc_assessor_ids',
            }
            attempted = restricted_fields.intersection(vals.keys())
            if attempted:
                raise AccessError(_("You do not have permission to modify restricted candidate fields: %s") % ', '.join(attempted))

        if any(f in vals for f in ('spmc_assessment_document', 'spmc_assessment_document_filename', 'spmc_deliberation_notes')):
            is_spmc = user.has_group('bunna_succession_management.group_succession_spmc')
            if not (is_spmc or is_admin_or_ppdd) and not self.env.context.get('force_write'):
                raise AccessError(_("Security Restriction: You do not have permission to modify committee assessment documents or notes."))

        if 'readiness_level_id' in vals and not self.env.context.get('force_write'):
            vals['manager_override'] = True
        res = super().write(vals)
        if 'spmc_assessor_ids' in vals or 'plan_include_spmc' in vals:
            self._sync_spmc_eval_records()
        if self.env.context.get('skip_apply_scope'):
            return res

        scope_fields = {'assessment_scope', 'plan_include_exam',
                        'plan_include_pms', 'plan_include_self', 'plan_include_spmc',
                        'plan_include_manager'}
        if any(f in vals for f in scope_fields):
            self.with_context(skip_apply_scope=True)._apply_assessment_scope()
        return res

    def action_load_assessment_components(self):
        """Load or refresh assessment component rows for nominated candidates.

        Uses upsert logic: updates weights on existing rows and only creates
        rows for components that are not yet present. This means:
          - Existing scores are NEVER wiped
          - The unique (candidate_id, component_id) constraint is never violated
          - Safe to call multiple times
        """
        ResultModel = self.env['succession.candidate.assessment.result'].sudo()
        for rec in self:
            if rec.state == 'draft':
                raise UserError(_(
                    'Nomination must come first! Please click "Nominate Candidate" '
                    'to officially nominate this candidate before syncing assessment criteria.'
                ))

            pos = rec.critical_position_id
            _logger.warning('=== SYNC DEBUG: candidate=%s pos=%s plan_status=%s assessment_lines=%s components=%s',
                rec.id, pos.id if pos else None,
                pos.plan_status if pos else None,
                len(pos.assessment_line_ids) if pos else 0,
                len(self.env['succession.assessment.config'].get_config().component_ids.filtered(lambda c: c.enabled and c.active))
            )

            # Step 1: Sync evaluator scope & assigned SPMC assessors from critical position plan
            rec._sync_evaluator_scope_from_position()

            # Step 2: Ensure position has assessment lines (create from global config if missing)
            if pos and not pos.assessment_line_ids:
                pos._ensure_assessment_lines()

            # Step 3: Get global config components
            cfg = self.env['succession.assessment.config'].get_config()
            components = cfg.component_ids.filtered(lambda c: c.enabled and c.active)
            pos_lines = pos.assessment_line_ids if pos else self.env['succession.critical.position.assessment.line'].browse()

            # Step 4: Delete existing results via ORM (preserves audit, triggers computes)
            if rec.id and not rec.assessment_done:
                existing_results = ResultModel.search([('candidate_id', '=', rec.id)])
                if existing_results:
                    existing_results.sudo().unlink()
                rec.invalidate_recordset(['assessment_result_ids'])

            # Step 5: Insert fresh lines for all components
            for comp in components:
                comp_id = comp.id
                pl = pos_lines.filtered(lambda l, cid=comp_id: l.component_id.id == cid)
                if pl:
                    weight = pl[0].weight if pl[0].enabled else 0.0
                    max_score = pl[0].max_score or 100.0
                    is_disabled = not pl[0].enabled
                    waiver_reason = _('Excluded by Position Assessment Plan') if is_disabled else False
                else:
                    weight = comp.weight or 0.0
                    max_score = comp.max_score or 100.0
                    is_disabled = False
                    waiver_reason = False

                ResultModel.create({
                    'candidate_id': rec.id,
                    'component_id': comp_id,
                    'weight': weight,
                    'max_score': max_score,
                    'waived': is_disabled,
                    'waiver_reason': waiver_reason,
                    'score': 0.0,
                    'score_entered': False,
                })

            rec.invalidate_recordset(['assessment_result_ids'])

            # Step 5: Apply scope and refresh scores
            rec._apply_assessment_scope()
            rec._refresh_assessment_scores()

            # Step 6: Mark as synced
            rec.with_context(force_write=True).write({
                'assessment_criteria_synced': True,
                'assessment_criteria_synced_date': fields.Datetime.now(),
                'assessment_criteria_synced_by_id': self.env.user.id,
            })

            rec._log_candidate_event(
                'criteria_synced',
                'Assessment criteria synced from Critical Position plan (%s). '
                'Evaluator scope: Manager=%s, Self=%s, SPMC=%s. '
                'Record Assessment is now unlocked.' % (
                    pos.display_name if pos else 'N/A',
                    rec.plan_include_manager,
                    rec.plan_include_self,
                    rec.plan_include_spmc,
                )
            )
            rec.message_post(
                body=_('    Assessment criteria synced by %s.<br/>'
                       'Components: %d loaded.<br/>'
                       'Evaluator Scope: Manager=%s | Self=%s | SPMC=%s') % (
                    self.env.user.name,
                    len(components),
                    rec.plan_include_manager,
                    rec.plan_include_self,
                    rec.plan_include_spmc,
                )
            )
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'succession.candidate',
            'res_id': self[0].id if self else False,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'current',
        }


    def action_open_assessment_plan_wizard(self):
        self.ensure_one()
        if self.state == 'draft':
            raise UserError(_(
                'Candidate nomination must be completed first! Please click "Nominate Candidate" '
                'before configuring the assessment plan.'
            ))
        if self.assessment_plan_locked:
            raise UserError(_("The Assessment Plan is locked and cannot be modified."))
        self._ensure_assessment_results()
        self.invalidate_recordset(['assessment_result_ids'])
        return {
            'type': 'ir.actions.act_window',
            'name': _('Configure Assessment Plan & Evaluators: %s') % (self.employee_id.name or ''),
            'res_model': 'succession.candidate.plan.wizard',
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
            'context': {'default_candidate_id': self.id},
        }

    def action_open_assessment_entry_wizard(self):
        self.ensure_one()
        if self.state == 'draft':
            raise UserError(_(
                'Nomination must come first! Please click "Nominate Candidate" '
                'before recording assessment scores.'
            ))
        if not self.assessment_criteria_synced:
            raise UserError(_(
                "Assessment Plan has not been synchronized with this employee. "
                "Please synchronize the Assessment Plan from the Critical Position before recording scores."
            ))
        if not self.assessment_result_ids:
            raise UserError(_(
                "No assessment components found for this candidate. "
                "Please synchronize the Assessment Plan from the Critical Position."
            ))
        self._ensure_assessment_results()
        self.invalidate_recordset(['assessment_result_ids'])
        return {
            'type': 'ir.actions.act_window',
            'name': _('Record Assessment Results: %s') % (self.employee_id.name or ''),
            'res_model': 'succession.candidate.assessment.wizard',
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
            'context': {'default_candidate_id': self.id},
        }

    @api.model
    def _repair_missing_spmc_plans(self):
        """Backfill SPMC evaluation flags on unsubmitted positions and open candidates created before defaults."""
        draft_positions = self.env['succession.critical.position'].sudo().search([
            ('plan_status', '=', 'draft'),
            ('plan_include_spmc', '=', False),
            ('assessment_scope', '=', 'manager_self'),
        ])
        if draft_positions:
            draft_positions.write({
                'plan_include_spmc': True,
                'plan_include_self': False,
                'assessment_scope': 'manager_spmc',
            })

        open_cands = self.sudo().search([
            ('state', 'in', ('draft', 'nominated')),
            ('assessment_done', '=', False),
            ('critical_position_id', '!=', False),
        ])
        for cand in open_cands:
            pos = cand.critical_position_id
            if not cand.spmc_evaluation_submitted and pos.plan_include_spmc and not cand.plan_include_spmc:
                cand._sync_evaluator_scope_from_position()
                cand._apply_assessment_scope()
            if cand.plan_include_spmc and cand.eval_line_ids and cand.spmc_assessor_ids:
                cand._sync_spmc_eval_records()

    def action_view_assessment_history(self):
        """Open archived assessment cycles for this candidate."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Assessment History: %s') % (self.employee_id.name or self.display_name),
            'res_model': 'succession.candidate.assessment.history',
            'view_mode': 'list,form',
            'domain': [('candidate_id', '=', self.id)],
            'context': {'default_candidate_id': self.id, 'create': False, 'edit': False, 'delete': False},
        }

    def action_reopen_assessment(self):
        self.ensure_one()
        if self.state not in ('assessed', 'approved', 'rejected', 'waitlisted'):
            raise UserError(_(
                'Candidate "%s" cannot be re-assessed from status "%s". '
                'Re-assessment is available after evaluation has been completed (Assessed, Approved, Rejected, or Waitlisted).'
            ) % (
                self.employee_id.name or self.display_name,
                dict(self._fields['state'].selection).get(self.state, self.state),
            ))
        prev_spmc_ids = self.spmc_assessor_ids.ids or (
            [self.spmc_assigned_user_id.id] if self.spmc_assigned_user_id else []
        )
        return {
            'type': 'ir.actions.act_window',
            'name': _('Re-Assess Candidate: %s') % (self.employee_id.name or self.display_name),
            'res_model': 'succession.assessment.reopen.wizard',
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
            'context': {
                'default_candidate_id': self.id,
                'default_current_cycle': self.assessment_cycle or 1,
                'default_current_state': self.state,
                'default_previous_score': self.final_assessment_score or 0.0,
                'default_previous_readiness_id': self.readiness_level_id.id if self.readiness_level_id else False,
                'default_previous_manager_id': self.parent_id.id if self.parent_id else False,
                'default_previous_spmc_assessor_ids': [(6, 0, prev_spmc_ids)],
                'default_plan_include_manager': self.plan_include_manager,
                'default_plan_include_spmc': self.plan_include_spmc,
                'default_spmc_assessor_ids': [(6, 0, prev_spmc_ids)],
            },
        }

    def _reopen_assessment(
        self,
        reason,
        reopen_mode='new_cycle',
        reset_result_ids=None,
        reopen_scope='all',
        evaluator_assignment_mode='keep_previous',
        plan_include_manager=None,
        plan_include_spmc=None,
        spmc_assessor_ids=None,
        notify_evaluators=True,
    ):
        user = self.env.user
        allowed = (
            user.has_group('bunna_succession_management.group_succession_ppdd')
            or user.has_group('bunna_succession_management.group_succession_ppdd_manager')
            or user.has_group('bunna_succession_management.group_succession_spmc')
            or user.has_group('bunna_succession_management.group_succession_admin')
        )
        if not allowed:
            raise AccessError(_('Only PPDD Officers, PPDD Managers, SPMC members, or Succession Administrators can initiate a candidate re-assessment.'))

        HistoryModel = self.env['succession.candidate.assessment.history'].sudo()
        eval_map = dict(
            self.env['succession.assessment.component']._fields['evaluation_type'].selection or []
        )

        for rec in self:
            if rec.state not in ('assessed', 'approved', 'rejected', 'waitlisted'):
                raise UserError(_(
                    'Only candidates in Assessed, SPMC Approved, Rejected, or Waitlisted status can be re-assessed. '
                    'Deployed or exited candidates cannot be re-assessed.'
                ))

            current_num = rec.assessment_cycle or 1
            prev_spmc_users = rec.spmc_assessor_ids or (
                rec.spmc_assigned_user_id and self.env['res.users'].sudo().browse([rec.spmc_assigned_user_id.id])
            )
            prev_spmc_ids = prev_spmc_users.ids if prev_spmc_users else []

            # Determine which components are reset for this re-assessment
            if reopen_mode == 'new_cycle':
                if reset_result_ids is not None:
                    reset_results = rec.assessment_result_ids.filtered(lambda r: r.id in reset_result_ids)
                elif reopen_scope == 'exams':
                    reset_results = rec.assessment_result_ids.filtered(lambda r: r.component_id.source == 'manual' and not r.waived)
                elif reopen_scope == 'competency':
                    reset_results = rec.assessment_result_ids.filtered(lambda r: r.component_id.source == 'competency_eval' and not r.waived)
                else:
                    reset_results = rec.assessment_result_ids.filtered(lambda r: not r.waived and r.component_id.source != 'pms')
                reset_manual_results = reset_results.filtered(lambda r: r.component_id.source == 'manual')
                reset_competency = bool(reset_results.filtered(lambda r: r.component_id.source == 'competency_eval'))
                reset_summary = ', '.join(reset_results.mapped('component_id.name')) or _('None')
            else:
                reset_manual_results = self.env['succession.candidate.assessment.result']
                reset_competency = bool(rec.has_competency_assessment)
                reset_summary = _('Score Revision (All Scores Retained)')

            # 1. Capture immutable snapshot of current assessment BEFORE any resets or evaluator changes
            history_lines = []
            for res in rec.assessment_result_ids:
                comp = res.component_id
                history_lines.append((0, 0, {
                    'sequence': res.sequence,
                    'component_name': comp.name if comp else _('Component'),
                    'evaluation_type_label': eval_map.get(comp.evaluation_type, comp.name) if comp else '',
                    'component_source': comp.source if comp else 'manual',
                    'weight': res.weight or 0.0,
                    'max_score': res.max_score or 100.0,
                    'applicability_status': res.applicability_status or ('not_applicable' if res.waived else 'applicable'),
                    'score': res.display_score or 0.0,
                    'contribution': res.contribution or 0.0,
                    'waiver_reason': res.waiver_reason or False,
                }))

            archived = HistoryModel.create({
                'candidate_id': rec.id,
                'employee_id': rec.employee_id.id if rec.employee_id else False,
                'critical_position_id': rec.critical_position_id.id if rec.critical_position_id else False,
                'cycle_number': current_num,
                'previous_state': rec.state,
                'final_assessment_score': rec.final_assessment_score or 0.0,
                'assessment_result': rec.assessment_result or False,
                'readiness_level_id': rec.readiness_level_id.id if rec.readiness_level_id else False,
                'competency_match_percent': rec.competency_match_percent or 0.0,
                'latest_pms_score': rec.latest_pms_score or 0.0,
                'competency_eval_score': rec.competency_eval_score or 0.0,
                'spmc_score': rec.spmc_score or 0.0,
                'succession_competency_score': rec.succession_competency_score or 0.0,
                'assessed_by_id': rec.assessment_by_id.id if rec.assessment_by_id else False,
                'assessed_date': rec.assessment_date or False,
                'spmc_approved_by_id': rec.approved_by_id.id if rec.approved_by_id else False,
                'spmc_approved_date': rec.approval_date or False,
                'reopened_by_id': user.id,
                'reopened_date': fields.Datetime.now(),
                'reopen_mode': reopen_mode,
                'reopen_scope': reopen_scope if (reopen_mode == 'new_cycle' and reset_result_ids is None) else False,
                'reset_components_summary': reset_summary,
                'evaluator_assignment_mode': evaluator_assignment_mode if (reopen_mode == 'revise' or reset_competency) else False,
                'line_manager_id': rec.parent_id.id if rec.parent_id else False,
                'spmc_assessor_ids': [(6, 0, prev_spmc_ids)],
                'reason': reason,
                'breakdown_summary': rec._assessment_breakdown_text(),
                'line_ids': history_lines,
            })

            # 2. Reset active candidate fields cleanly (preserving criteria sync, dev plans, invitations)
            cand_write_vals = {
                'state': 'nominated',
                'assessment_done': False,
                'assessment_date': False,
                'assessment_by_id': False,
                'approved_by_id': False,
                'approval_date': False,
            }

            if (reopen_mode == 'revise' or reset_competency) and evaluator_assignment_mode == 'reassign':
                inc_mgr = rec.plan_include_manager if plan_include_manager is None else bool(plan_include_manager)
                inc_spmc = rec.plan_include_spmc if plan_include_spmc is None else bool(plan_include_spmc)
                new_spmc_ids = list(spmc_assessor_ids or []) if inc_spmc else []
                if rec.has_competency_assessment and not (inc_mgr or inc_spmc):
                    raise UserError(_('At least one Competency Evaluator (Line Manager or SPMC Committee) must be selected.'))
                if inc_spmc and not new_spmc_ids:
                    raise UserError(_('Please select at least one SPMC Committee Assessor when SPMC Evaluation is enabled.'))
                if inc_mgr and inc_spmc:
                    new_scope = 'manager_spmc'
                elif inc_mgr:
                    new_scope = 'manager_only'
                else:
                    new_scope = 'custom'
                cand_write_vals.update({
                    'plan_include_manager': inc_mgr,
                    'plan_include_self': False,
                    'plan_include_spmc': inc_spmc,
                    'assessment_scope': new_scope,
                    'spmc_assessor_ids': [(6, 0, new_spmc_ids)],
                    'spmc_assigned_user_id': new_spmc_ids[0] if new_spmc_ids else False,
                    'assessment_plan_defined_by_id': user.id,
                    'assessment_plan_defined_date': fields.Datetime.now(),
                })

            if reopen_mode == 'new_cycle':
                cand_write_vals['assessment_cycle'] = current_num + 1
                cand_write_vals['readiness_level_id'] = False

                for res in reset_manual_results:
                    res.sudo().with_context(force_write=True).write({
                        'score': 0.0,
                        'score_entered': False,
                        'entered_by_id': False,
                        'entered_date': False,
                    })

                if reset_competency:
                    cand_write_vals.update({
                        'spmc_evaluation_submitted': False,
                        'spmc_evaluation_date': False,
                        'spmc_recommendation': False,
                        'spmc_deliberation_notes': False,
                        'spmc_assessment_document': False,
                        'spmc_assessment_document_filename': False,
                        'manager_evaluation_submitted': False,
                        'manager_evaluation_date': False,
                    })
                    if rec.eval_line_ids:
                        rec.eval_line_ids.sudo().with_context(force_write=True, skip_candidate_refresh=True).write({
                            'manager_score': False,
                            'manager_evidence': False,
                            'spmc_score': False,
                            'spmc_evidence': False,
                            'self_score': False,
                            'self_evidence': False,
                            'score': False,
                            'evidence': False,
                        })
                    if rec.spmc_eval_ids:
                        rec.spmc_eval_ids.sudo().write({
                            'submitted': False,
                            'submitted_date': False,
                            'deliberation_notes': False,
                        })
                        spmc_lines = rec.spmc_eval_ids.mapped('line_ids')
                        if spmc_lines:
                            spmc_lines.sudo().write({'score': False, 'evidence': False})
            else:
                # Revise / Correct Existing Scores mode: unlock submissions while keeping all marks intact
                cand_write_vals.update({
                    'spmc_evaluation_submitted': False,
                    'spmc_evaluation_date': False,
                    'manager_evaluation_submitted': False,
                    'manager_evaluation_date': False,
                })
                if rec.spmc_eval_ids:
                    rec.spmc_eval_ids.sudo().write({
                        'submitted': False,
                        'submitted_date': False,
                    })

            rec.sudo().with_context(force_write=True, skip_apply_scope=True, skip_plan_validation=True).write(cand_write_vals)
            if (reopen_mode == 'revise' or reset_competency) and evaluator_assignment_mode == 'reassign':
                expected_spmc_ids = set(rec.spmc_assessor_ids.ids) if rec.plan_include_spmc else set()
                stale_evals = rec.spmc_eval_ids.filtered(lambda e: e.user_id.id not in expected_spmc_ids)
                if stale_evals:
                    stale_evals.sudo().unlink()
            if (reopen_mode == 'revise' or reset_competency) and rec.plan_include_spmc and rec.eval_line_ids:
                rec.sudo()._sync_spmc_eval_records()

            rec.sudo()._compute_competency_eval_score()
            rec.sudo()._compute_self_assessment_score()
            rec.sudo()._compute_spmc_score()
            rec.sudo()._compute_succession_competency_score()
            rec.sudo()._refresh_assessment_scores()
            try:
                rec.sudo().action_compute_gap_analysis()
            except Exception:
                pass

            mode_label = _('New Re-Assessment (Assessment #%d)') % (rec.assessment_cycle or 1) if reopen_mode == 'new_cycle' else _('Score Revision')
            archived_score = archived.final_assessment_score or 0.0
            eval_info = _('Not Applicable (Competency Kept)')
            if reopen_mode == 'revise' or reset_competency:
                eval_parts = []
                if rec.plan_include_manager and rec.parent_id:
                    eval_parts.append(_('Line Manager: %s') % rec.parent_id.name)
                if rec.plan_include_spmc:
                    spmc_names = ', '.join(rec.spmc_assessor_ids.mapped('name')) or (
                        rec.spmc_assigned_user_id.name if rec.spmc_assigned_user_id else _('Unassigned')
                    )
                    eval_parts.append(_('SPMC: %s') % spmc_names)
                assign_label = _('Reassigned Evaluators') if evaluator_assignment_mode == 'reassign' else _('Kept Previous Evaluators')
                eval_info = '%s (%s)' % (assign_label, ' | '.join(eval_parts) or _('None'))

            rec._log_candidate_event(
                'assessment_reopened',
                _('Re-assessment initiated (%s). Previous Assessment #%d (Score: %.2f%%) archived. Re-assessed: %s. Competency Evaluators: %s. Reason: %s') % (
                    mode_label, current_num, archived_score, reset_summary, eval_info, reason
                ),
            )
            rec.with_context(mail_notify_force_send=False, mail_post_autofollow=False).message_post(body=_(
                "<b>🔄 Candidate Re-Assessment Initiated (%s)</b><br/>"
                "Previous <b>Assessment #%d</b> (Final Score: %.2f%%) has been permanently archived under <b>Assessment History</b>.<br/>"
                "<ul>"
                "<li><b>Initiated By:</b> %s</li>"
                "<li><b>Re-Assessed Components:</b> %s</li>"
                "<li><b>Competency Evaluators:</b> %s</li>"
                "<li><b>Reason:</b> %s</li>"
                "</ul>"
            ) % (
                mode_label,
                current_num,
                archived_score,
                user.name,
                reset_summary,
                eval_info,
                reason,
            ))

            # 3. Notify Competency Evaluators & PPDD Oversight
            pos_title = rec.critical_position_id.job_id.name if rec.critical_position_id.job_id else rec.critical_position_id.display_name
            emp = rec.employee_id
            emp_name = emp.name if emp else rec.display_name
            assess_num = rec.assessment_cycle or 1
            today = fields.Date.today()

            if notify_evaluators and (reopen_mode == 'revise' or reset_competency) and rec.has_competency_assessment:
                if rec.plan_include_manager:
                    mgr_user = (emp.parent_id and emp.parent_id.user_id) or (rec.parent_id and rec.parent_id.user_id)
                    if mgr_user and mgr_user.active and not mgr_user.share:
                        rec._send_succession_notification(
                            mgr_user,
                            summary=_('Re-Evaluate Competencies (Assessment #%d): %s') % (assess_num, emp_name),
                            body_text=_(
                                'Competency re-assessment (Assessment #%(num)d) initiated for %(emp)s targeting %(pos)s by %(user)s. Reason: %(reason)s'
                            ) % {'num': assess_num, 'emp': emp_name, 'pos': pos_title, 'user': user.name, 'reason': reason},
                            button_label=_('Open Candidate'),
                            date_deadline=today,
                            schedule_todo=True,
                            send_discuss=True,
                            send_inbox=True,
                        )
                if rec.plan_include_spmc:
                    spmc_users = rec.spmc_assessor_ids or (
                        rec.spmc_assigned_user_id and self.env['res.users'].sudo().browse([rec.spmc_assigned_user_id.id])
                    )
                    if spmc_users:
                        rec._send_succession_notification(
                            spmc_users,
                            summary=_('SPMC Competency Re-Evaluation (Assessment #%d): %s') % (assess_num, emp_name),
                            body_text=_(
                                'Competency re-assessment (Assessment #%(num)d) initiated for %(emp)s targeting %(pos)s by %(user)s. Reason: %(reason)s'
                            ) % {'num': assess_num, 'emp': emp_name, 'pos': pos_title, 'user': user.name, 'reason': reason},
                            button_label=_('Open Candidate'),
                            date_deadline=today,
                            schedule_todo=True,
                            send_discuss=True,
                            send_inbox=True,
                        )

            is_ppdd_initiator = bool(
                user.has_group('bunna_succession_management.group_succession_ppdd')
                or user.has_group('bunna_succession_management.group_succession_ppdd_manager')
            )
            ppdd_xmlids = ['bunna_succession_management.group_succession_ppdd_manager']
            if not is_ppdd_initiator or reset_manual_results:
                ppdd_xmlids.append('bunna_succession_management.group_succession_ppdd')
            ppdd_targets = rec._get_group_users(*ppdd_xmlids) - user
            if ppdd_targets:
                rec._send_succession_notification(
                    ppdd_targets,
                    summary=_('Re-Assessment Initiated (Assessment #%d): %s') % (assess_num, emp_name),
                    body_text=_(
                        '%(user)s initiated a candidate re-assessment (%(mode)s) for %(emp)s targeting %(pos)s. '
                        'Components: %(comps)s. Reason: %(reason)s'
                    ) % {
                        'user': user.name,
                        'mode': mode_label,
                        'emp': emp_name,
                        'pos': pos_title,
                        'comps': reset_summary,
                        'reason': reason,
                    },
                    button_label=_('Open Candidate'),
                    date_deadline=today,
                    schedule_todo=bool(reset_manual_results),
                    send_discuss=True,
                    send_inbox=True,
                )

    def action_view_development_plans(self):
        self.ensure_one()
        if self.state not in ('approved', 'placed'):
            status_label = dict(self._fields['state'].selection).get(self.state, self.state)
            raise UserError(_(
                "Cannot View Development Plans: SPMC Approval Required!\n\n"
                "Candidate '%s' is in status '%s'. Development Plans can only be conducted after the SPMC Committee has approved the candidate's assessment."
            ) % (self.employee_id.name or self.display_name, status_label))
        action = self.env['ir.actions.act_window']._for_xml_id('bunna_succession_management.action_succession_dev_plan')
        action['domain'] = [('candidate_id', '=', self.id)]
        action['context'] = {
            'default_candidate_id': self.id,
        }
        return action

    def action_create_development_plan(self):
        self.ensure_one()
        if self.assessment_result != 'pass':
            raise UserError(_(
                "Cannot Create Development Plan: Assessment Not Passed!\n\n"
                "Candidate '%s' has not passed the required succession assessment and exam. "
                "Development Plans can only be created for candidates who passed the succession assessment."
            ) % (self.employee_id.name or self.display_name))

        if self.state not in ('approved', 'placed'):
            status_label = dict(self._fields['state'].selection).get(self.state, self.state)
            raise UserError(_(
                "Cannot Create Development Plan: SPMC Approval Required!\n\n"
                "Candidate '%s' is in status '%s'. A Development Plan can only be created and conducted after the SPMC Committee has approved the candidate's assessment."
            ) % (self.employee_id.name or self.display_name, status_label))

        existing = self.dev_plan_ids.filtered(lambda p: p.active and p.state not in ('cancelled', 'completed'))
        if existing:
            action = self.action_view_development_plans()
            action['views'] = [(self.env.ref('bunna_succession_management.view_succession_dev_plan_form').id, 'form')]
            action['res_id'] = existing[0].id
            return action
        return {
            'type': 'ir.actions.act_window',
            'name': _('Create Development Plan: %s') % (self.employee_id.name or ''),
            'res_model': 'succession.development.plan',
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'current',
            'context': {
                'default_candidate_id': self.id,
            },
        }

    def action_nominate(self):
        """Move candidate from Draft to Nominated."""
        if not (self.env.user.has_group('bunna_succession_management.group_succession_ppdd') or
                self.env.user.has_group('bunna_succession_management.group_succession_spmc') or
                self.env.user.has_group('bunna_succession_management.group_succession_admin')):
            raise AccessError(_('Only PPDD Officers or Succession Administrators can nominate candidates.'))

        policy = self.env['succession.governance.policy'].get_policy()
        for rec in self:
            emp_sudo = rec.employee_id.sudo()
            if self._is_employee_resigned(emp_sudo):
                raise UserError(_(
                    'Cannot nominate %s because the employee has resigned or is inactive.'
                ) % (emp_sudo.name or rec.display_name))
            if policy.succ_require_spmc_approval and rec.critical_position_id.state != 'approved':
                raise UserError(_(
                    'Cannot nominate candidate! Critical Position "%s" is not approved yet (Status: %s). '
                    'According to Bank Succession Policy, only approved critical positions can have succession candidates nominated.'
                ) % (rec.critical_position_id.display_name, rec.critical_position_id.state))

            nominate_vals = {
                'active': True,
                'state': 'nominated',
                'nomination_date': fields.Date.today(),
                'nominated_by_id': self.env.user.id,
                'plan_include_self': False,  # Self-assessment disabled
                'assessment_criteria_synced': False,  # Scorecard and matrix remain empty until synced
            }
            if not rec.nominated_job_id:
                emp_job = emp_sudo.job_id or getattr(emp_sudo, 'job_position', False)
                if emp_job:
                    nominate_vals['nominated_job_id'] = emp_job.id
            if not rec.nominated_grade_id:
                emp_grade = emp_sudo.job_grade or getattr(emp_sudo, 'grade_id', False)
                if emp_grade:
                    nominate_vals['nominated_grade_id'] = emp_grade.id
            rec.with_context(force_write=True).write(nominate_vals)

            # Score Card and Competency Evaluation Matrix remain empty
            # until the Assessment Plan is officially synchronized with the employee.

            # Also auto-run gap analysis if possible
            if rec.critical_position_id.sudo().required_role_mapping_line_ids and not rec.competency_gap_ids:
                try:
                    rec.action_compute_gap_analysis()
                except Exception:
                    pass

            rec.critical_position_id._log_governance(
                'candidate_nominated',
                'Candidate %s nominated for %s' % (
                    rec.employee_id.name, rec.critical_position_id.job_id.name)
            )

        names = ", ".join(self.mapped('employee_id.name'))
        count = len(self)
        if count == 1:
            title = _('Candidate Successfully Nominated')
            msg = _('Successfully nominated 1 candidate into the Succession Pipeline! Assessment scorecards and evaluation plan initialized.')
        else:
            title = _('Candidates Successfully Nominated')
            msg = _('Successfully nominated %d candidates into the Succession Pipeline! Assessment scorecards and evaluation plans initialized.') % count

        return self._notify_and_reload(title, msg)

    def _validate_assessment_complete(self):
        """Validate that all assessment components and multi-rater evaluations are filled before submitting for approval."""
        self.ensure_one()
        cand = self.sudo()
        # 1. SPMC committee evaluations
        if cand.plan_include_spmc:
            if cand.spmc_eval_ids:
                unsubmitted = cand.spmc_eval_ids.filtered(lambda e: not e.submitted)
                if unsubmitted:
                    names = ', '.join(unsubmitted.mapped('user_id.name'))
                    raise UserError(_(
                        "Cannot submit assessment for approval! All %d assigned SPMC committee assessors must submit their evaluations separately before readiness can be calibrated.\n\n"
                        "Pending submissions from: %s"
                    ) % (len(cand.spmc_eval_ids), names))
            elif not cand.spmc_evaluation_submitted:
                raise UserError(_(
                    "Cannot submit assessment for approval! SPMC committee evaluation must be submitted before readiness can be calibrated."
                ))

        # 2. Manager evaluation
        if cand.plan_include_manager and not cand.manager_evaluation_submitted:
            raise UserError(_(
                "Cannot submit assessment for approval! Manager competency evaluation must be submitted before readiness can be calibrated."
            ))

        # 3. Scorecard initialization
        cand._ensure_assessment_results()
        if not cand.assessment_criteria_synced or not cand.assessment_result_ids:
            raise UserError(_(
                "Cannot submit assessment for approval! Assessment scorecard has not been initialized. Please configure the assessment plan and sync criteria first."
            ))

        # 4. Check all applicable scorecard components are filled / scored
        pending_lines = cand.assessment_result_ids.filtered(lambda l: l.is_applicable and not l.is_scored)
        if pending_lines:
            pending_names = '\n'.join([f"• {l.component_id.name} (Weight: {l.effective_weight:.1f}%, Status: {l.status_label})" for l in pending_lines])
            raise UserError(_(
                "Cannot submit assessment for approval! All applicable assessment scorecard components must be completed and filled.\n\n"
                "The following scorecard components are still pending:\n%s\n\n"
                "Please enter the scores or mark non-applicable components before submitting."
            ) % pending_names)

    def action_open_set_readiness_wizard(self):
        """Opens the PPDD Talent Calibration Wizard to assign readiness level and finalize assessment."""
        self.ensure_one()
        user = self.env.user
        is_admin = bool(user.has_group('bunna_succession_management.group_succession_admin') or user._is_admin() or user.id in (SUPERUSER_ID, 1))
        is_ppdd = bool(user.has_group('bunna_succession_management.group_succession_ppdd') or user.has_group('bunna_succession_management.group_succession_ppdd_manager') or user.has_group('bunna_succession_management.group_succession_spmc'))

        if not (is_admin or is_ppdd):
            if user.has_group('bunna_succession_management.group_succession_spmc'):
                raise AccessError(_("Security Restriction: SPMC committee members cannot complete assessment or set readiness. This action is reserved for PPDD Officers and PPDD Managers."))
            raise AccessError(_("Security Restriction: Line Managers and non-PPDD users cannot complete assessment or set readiness. This action is reserved for PPDD Officers and PPDD Managers."))

        # Validate that all evaluations and scorecard lines are completed
        self._validate_assessment_complete()

        self._ensure_assessment_results()
        self._refresh_assessment_scores()
        default_level_id = False
        if self.assessment_result != 'fail':
            default_level_id = self.readiness_level_id.id if self.readiness_level_id else (self.system_readiness_suggestion_id.id if self.system_readiness_suggestion_id else False)
        return {
            'type': 'ir.actions.act_window',
            'name': _('Complete Assessment & Set Readiness: %s') % (self.employee_id.name or ''),
            'res_model': 'succession.candidate.set.readiness.wizard',
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
            'context': {
                'default_candidate_id': self.id,
                'default_readiness_level_id': default_level_id,
            },
        }

    def _notify_spmc_for_candidate_approval(self, score_val=None):
        """Notify SPMC committee members (To-Do, Discuss) that a candidate awaits SPMC approval."""
        spmc_users = self._get_group_users('bunna_succession_management.group_succession_spmc')
        if not spmc_users:
            return
        for rec in self.sudo():
            final_val = score_val if score_val is not None else (rec.final_assessment_score or 0.0)
            emp_name = rec.employee_id.name or rec.display_name
            pos_name = rec.critical_position_id.display_name if rec.critical_position_id else ''
            rec._send_succession_notification(
                spmc_users,
                summary=_('SPMC Candidate Approval: %s') % emp_name,
                body_text=_(
                    'Candidate %(emp)s has been assessed for %(pos)s (Final Score: %(score).1f%%). '
                    'Please review and grant SPMC approval.'
                ) % {'emp': emp_name, 'pos': pos_name, 'score': final_val},
                button_label=_('Review Candidate'),
                schedule_todo=True,
                send_discuss=True,
                send_inbox=True,
            )

    def action_assess(self):
        """
        PPDD marks candidate as Assessed.
        If readiness_level_id is not yet set, opens the PPDD Readiness Decision Wizard.
        """
        user = self.env.user
        is_admin = bool(user.has_group('bunna_succession_management.group_succession_admin') or user._is_admin() or user.id in (SUPERUSER_ID, 1))
        is_ppdd = bool(user.has_group('bunna_succession_management.group_succession_ppdd') or user.has_group('bunna_succession_management.group_succession_ppdd_manager') or user.has_group('bunna_succession_management.group_succession_spmc'))

        if not (is_admin or is_ppdd):
            if user.has_group('bunna_succession_management.group_succession_spmc'):
                raise AccessError(_("Security Restriction: SPMC committee members cannot mark candidates as Assessed. This action is reserved for PPDD Officers and PPDD Managers."))
            raise AccessError(_("Security Restriction: Line Managers and non-PPDD users cannot mark candidates as Assessed. This action is reserved for PPDD Officers and PPDD Managers."))

        for rec in self:
            rec._ensure_assessment_results()
            rec._validate_assessment_complete()
            rec._check_assessment_ready()

            if not rec.competency_gap_ids:
                try:
                    rec.action_compute_gap_analysis()
                except Exception:
                    pass

            rec._refresh_assessment_scores()

            # If PPDD has not set readiness level yet (and candidate passed), open the Calibration Wizard
            if not rec.readiness_level_id and rec.assessment_result != 'fail':
                return rec.action_open_set_readiness_wizard()

            cfg = self.env['succession.assessment.config'].get_config()
            final = rec.final_assessment_score
            below_pass = rec.assessment_result == 'fail'
            breakdown = rec._assessment_breakdown_text()

            assess_vals = {
                'assessment_done': True,
                'assessment_date': fields.Datetime.now(),
                'assessment_by_id': self.env.user.id,
            }
            if below_pass:
                assess_vals['readiness_level_id'] = False
            rec.with_context(force_write=True).write(assess_vals)

            require_spmc = rec.env['succession.governance.policy'].get_policy().succ_require_spmc_approval
            can_auto_approve = (not require_spmc) and not (below_pass and cfg.enforce_pass_mark)
            summary = _(
                'Final assessment score: %.2f (pass mark %.2f) - %s\n%s\n'
                'Match: %.1f%% | Readiness: %s') % (
                    final, cfg.pass_mark,
                    dict(rec._fields['assessment_result'].selection).get(rec.assessment_result, _('n/a')),
                    breakdown, rec.competency_match_percent,
                    rec.readiness_level_id.name if rec.readiness_level_id else _('Not Eligible (Below Pass Mark)'))
            if can_auto_approve:
                rec.with_context(force_write=True).write({'state': 'approved'})
                rec.message_post(body=_(
                    'Candidate marked as Assessed and automatically Approved '
                    '(SPMC Approval is disabled in Settings).\n') + summary)
            else:
                rec.with_context(force_write=True).write({'state': 'assessed'})
                rec.message_post(body=_('Candidate assessed. Awaiting SPMC Approval.\n') + summary)
                rec._notify_spmc_for_candidate_approval(score_val=final)

            rec._log_candidate_event(
                'candidate_assessed',
                'Candidate %s assessed for %s. Final score %.2f (pass mark %.2f). %s' % (
                    rec.employee_id.name, rec.critical_position_id.display_name,
                    final, cfg.pass_mark, breakdown))

        return self._notify_and_reload(
            _('Candidate Assessed'),
            _('Candidate %s has been assessed. %s') % (
                self.employee_id.name,
                _('Automatically Approved.') if can_auto_approve else _('Awaiting SPMC Approval.')
            ),
        )

    def action_spmc_approve(self):
        """SPMC final approval of the successor candidate."""
        from odoo.exceptions import ValidationError
        if not (self.env.user.has_group('bunna_succession_management.group_succession_spmc') or
                self.env.user.has_group('bunna_succession_management.group_succession_admin')):
            raise AccessError(_('Only SPMC members or Succession Administrators can grant final candidate approval.'))

        for rec in self:
            rec._validate_assessment_complete()

            # Note: Candidates below pass mark can still be officially approved by SPMC
            # to complete the assessment cycle, but carry no Readiness Level and are
            # excluded from the Talent Pool, Readiness Levels, and Development Plans.
            approve_vals = {
                'state': 'approved',
                'approved_by_id': self.env.user.id,
                'approval_date': fields.Datetime.now(),
            }
            if rec.assessment_result == 'fail' and rec.readiness_level_id:
                approve_vals['readiness_level_id'] = False

            rec.sudo().with_context(force_write=True, mail_notify_force_send=False, mail_post_autofollow=False).write(approve_vals)

            # Mark pending SPMC approval activities done
            try:
                rec.sudo().with_context(mail_notify_force_send=False, mail_post_autofollow=False).activity_feedback(['mail.mail_activity_data_todo'])
            except Exception:
                pass

            rec.critical_position_id.sudo()._log_governance('candidate_approved', 'SPMC approved candidate %s' % rec.employee_id.name)
            
            if rec.assessment_result == 'pass':
                rec.sudo().with_context(mail_notify_force_send=False, mail_post_autofollow=False).message_post(body=_(
                    "<b>🎉 Candidate Officially Approved by SPMC</b><br/>"
                    "Candidate <b>%s</b> has been approved as a qualified successor for <b>%s</b>.<br/>"
                    "<ul>"
                    "<li><b>Approved By:</b> %s</li>"
                    "<li><b>Readiness Level:</b> %s</li>"
                    "<li><b>Competency Match:</b> %.1f%%</li>"
                    "<li><b>Final Score:</b> %.2f%%</li>"
                    "</ul>"
                ) % (
                    rec.employee_id.name,
                    rec.critical_position_id.display_name,
                    self.env.user.name,
                    rec.readiness_level_id.name if rec.readiness_level_id else 'N/A',
                    rec.competency_match_percent,
                    rec.final_assessment_score
                ))
                if rec.is_high_potential and rec.employee_id:
                    if hasattr(rec.employee_id, 'is_high_potential'):
                        rec.employee_id.sudo().write({'is_high_potential': True})

                # Notify line manager to initiate Succession Development Plan
                mgr_user = (rec.employee_id.parent_id and rec.employee_id.parent_id.user_id) or (rec.parent_id and rec.parent_id.user_id)
                if mgr_user and mgr_user.active and not mgr_user.share:
                    act_summary = f"Initiate Succession Development Plan: {rec.employee_id.name}"
                    existing_act = self.env['mail.activity'].sudo().search([
                        ('res_model', '=', 'succession.candidate'),
                        ('res_id', '=', rec.id),
                        ('user_id', '=', mgr_user.id),
                        ('summary', '=', act_summary),
                    ], limit=1)
                    if not existing_act:
                        rec._send_succession_notification(
                            mgr_user,
                            summary=act_summary,
                            body_text=_(
                                'Candidate %(emp)s has been officially approved by SPMC for %(pos)s. '
                                'Please initiate their Succession Development Plan.'
                            ) % {'emp': rec.employee_id.name, 'pos': rec.critical_position_id.display_name},
                            button_label=_('Open Candidate'),
                            date_deadline=fields.Date.today(),
                            schedule_todo=True,
                            send_discuss=True,
                            send_inbox=True,
                        )
            else:
                # Below pass mark: SPMC approved the assessment review, but candidate is excluded from talent pool & development plan
                rec.sudo().with_context(mail_notify_force_send=False, mail_post_autofollow=False).message_post(body=_(
                    "<b>Candidate Assessment Formally Approved by SPMC</b><br/>"
                    "The assessment evaluation for candidate <b>%s</b> has been formally reviewed and approved by SPMC.<br/>"
                    "<i>Note: The candidate scored %.2f%% (below the required pass mark) and is excluded from the active Talent Pool and Development Plan initiation.</i><br/>"
                    "<ul>"
                    "<li><b>Approved By:</b> %s</li>"
                    "<li><b>Assessment Result:</b> Fail (Below Pass Mark)</li>"
                    "<li><b>Final Score:</b> %.2f%%</li>"
                    "<li><b>Readiness Level:</b> %s</li>"
                    "</ul>"
                ) % (
                    rec.employee_id.name,
                    rec.final_assessment_score,
                    self.env.user.name,
                    rec.final_assessment_score,
                    rec.readiness_level_id.name if rec.readiness_level_id else 'N/A'
                ))

        return self._notify_and_reload(
            _('Candidate Approved'),
            _('Candidate %s has been officially approved by SPMC as a qualified successor.') % self.employee_id.name,
        )


    def action_reject(self):
        for rec in self:
            rec.sudo().with_context(force_write=True, mail_notify_force_send=False, mail_post_autofollow=False).write({'state': 'rejected'})
            rec.critical_position_id.sudo()._log_governance(
                'candidate_rejected',
                'Candidate %s rejected for %s' % (
                    rec.employee_id.name, rec.critical_position_id.display_name))
        return self._notify_and_reload(
            _('Candidate Rejected'),
            _('Candidate %s has been marked as Rejected.') % self.employee_id.name,
            notif_type='warning',
        )

    def action_waitlist(self):
        for rec in self:
            rec.sudo().with_context(force_write=True, mail_notify_force_send=False, mail_post_autofollow=False).write({'state': 'waitlisted'})
            rec.sudo().with_context(mail_notify_force_send=False, mail_post_autofollow=False).message_post(body=_('Candidate %s moved to Waitlist.') % rec.employee_id.name)
        return self._notify_and_reload(
            _('Candidate Waitlisted'),
            _('Candidate %s has been moved to the Waitlist.') % self.employee_id.name,
            notif_type='info',
        )

    def action_reactivate(self):
        for rec in self:
            if rec.state != 'waitlisted':
                continue
            rec.sudo().with_context(force_write=True, mail_notify_force_send=False, mail_post_autofollow=False).write({'state': 'nominated'})
            rec.critical_position_id.sudo()._log_governance(
                'candidate_nominated',
                'Candidate %s reactivated from Waitlist into active pipeline for %s' % (
                    rec.employee_id.name, rec.critical_position_id.display_name))
            rec.sudo().with_context(mail_notify_force_send=False, mail_post_autofollow=False).message_post(body=_('Candidate %s reactivated from Waitlist back into the active succession pipeline.') % rec.employee_id.name)
        return self._notify_and_reload(
            _('Candidate Reactivated'),
            _('Candidate %s reactivated from Waitlist back into active pipeline.') % self.employee_id.name,
        )

    _RESIGNED_EMPLOYEE_STATUSES = (
        'approved',
        'release_date_set',
        'handover_completed',
        'clearance_in_progress',
        'cleared',
        'settled',
        'completed',
    )
    _STATUS_CHANGE_ELIGIBLE_STATES = (
        'draft',
        'nominated',
        'assessed',
        'approved',
        'waitlisted',
    )
    _RESIGNATION_ELIGIBLE_CANDIDATE_STATES = _STATUS_CHANGE_ELIGIBLE_STATES
    _DEPARTED_STATES = (
        'placed',
        'promoted_other',
        'resigned',
        'demoted',
    )
    _POOL_DEPLOYABLE_STATES = (
        'approved',
    )

    @staticmethod
    def _is_ready_now_level(level):
        if not level:
            return False
        return bool(
            level.is_ready_for_deployment
            or 'now' in (level.name or '').lower()
            or (level.sequence and level.sequence <= 10)
        )

    @staticmethod
    def _get_grade_rank(grade):
        if not grade:
            return 0
        if hasattr(grade, 'get_grade_level_num'):
            try:
                return int(grade.get_grade_level_num() or 0)
            except Exception:
                return 0
        return 0

    @classmethod
    def _is_employee_resigned(cls, employee):
        if not employee:
            return False
        emp_sudo = employee.sudo()
        if not emp_sudo.active:
            return True
        if getattr(emp_sudo, 'resignation_status', False) in cls._RESIGNED_EMPLOYEE_STATUSES:
            return True
        if getattr(emp_sudo, 'departure_date', False) or getattr(emp_sudo, 'departure_reason_id', False):
            return True
        if 'hr.resignation' in emp_sudo.env:
            try:
                if emp_sudo.env['hr.resignation'].sudo().search_count([
                    ('employee_id', '=', emp_sudo.id),
                    ('state', 'in', list(cls._RESIGNED_EMPLOYEE_STATUSES)),
                ]):
                    return True
            except Exception:
                pass
        return False

    @api.model
    def _get_eligible_active_employee_domain(self):
        """Return hr.employee domain excluding inactive, departed, or resigned employees."""
        Emp = self.env['hr.employee'].sudo()
        domain = [
            ('active', '=', True),
            ('departure_date', '=', False),
            ('departure_reason_id', '=', False),
        ]
        if 'resignation_status' in Emp._fields:
            domain.append(('resignation_status', 'not in', list(self._RESIGNED_EMPLOYEE_STATUSES)))
        if 'hr.resignation' in self.env:
            try:
                resigned_emp_ids = self.env['hr.resignation'].sudo().search([
                    ('state', 'in', list(self._RESIGNED_EMPLOYEE_STATUSES)),
                    ('employee_id.active', '=', True),
                ]).mapped('employee_id.id')
                if resigned_emp_ids:
                    domain.append(('id', 'not in', resigned_emp_ids))
            except Exception:
                pass
        return domain

    @classmethod
    def _is_employee_demoted(cls, employee):
        if not employee:
            return False
        emp_sudo = employee.sudo()
        if getattr(emp_sudo, 'is_demoted', False):
            return True
        if getattr(emp_sudo, 'is_ineligible_for_promotion_transfer', False):
            return True
        if getattr(emp_sudo, 'demotion_count', 0) > 0:
            return True
        return False

    @api.depends(
        'state',
        'readiness_level_id',
        'readiness_level_id.is_ready_for_deployment',
        'readiness_level_id.name',
        'readiness_level_id.sequence',
    )
    @api.depends_context('uid')
    def _compute_can_deploy_from_pool(self):
        can_deploy_role = (
            self.env.user.has_group('bunna_succession_management.group_succession_ppdd_manager')
            or self.env.user.has_group('hr.group_hr_manager')
            or self.env.user.has_group('bunna_succession_management.group_succession_admin')
        )
        for rec in self:
            rec.can_deploy_from_pool = bool(
                can_deploy_role
                and rec.state in self._POOL_DEPLOYABLE_STATES
                and rec._is_ready_now_level(rec.readiness_level_id)
            )

    def action_deploy_candidate(self):
        """Deploy a Ready Now candidate from the Talent Pool (PPDD Manager, HR Manager, or Succession Administrator)."""
        if not (
            self.env.user.has_group('bunna_succession_management.group_succession_ppdd_manager')
            or self.env.user.has_group('bunna_succession_management.group_succession_spmc')
            or self.env.user.has_group('hr.group_hr_manager')
            or self.env.user.has_group('bunna_succession_management.group_succession_admin')
        ):
            raise AccessError(_('Only PPDD Managers, HR Managers, or Succession Administrators can deploy candidates from the Talent Pool.'))
        now = fields.Datetime.now()
        for rec in self:
            rec_sudo = rec.sudo()
            if rec_sudo.state == 'resigned' or self._is_employee_resigned(rec_sudo.employee_id):
                raise UserError(_("Cannot deploy '%s' because the employee has resigned from the bank.") % (rec_sudo.employee_id.name or rec_sudo.display_name))
            if rec_sudo.state == 'placed':
                raise UserError(_("Candidate '%s' is already Deployed.") % (rec_sudo.employee_id.name or rec_sudo.display_name))
            if rec_sudo.state not in self._POOL_DEPLOYABLE_STATES:
                state_label = dict(rec_sudo._fields['state'].selection).get(rec_sudo.state, rec_sudo.state)
                raise UserError(_(
                    "Cannot Deploy Candidate: SPMC Approval Required!\n\n"
                    "Candidate '%(emp)s' is currently in status '%(status)s'.\n\n"
                    "Candidates can only be deployed after the SPMC Committee has officially reviewed and approved their assessment.",
                    emp=rec_sudo.employee_id.name or rec_sudo.display_name,
                    status=state_label,
                ))
            if not rec._is_ready_now_level(rec_sudo.readiness_level_id):
                readiness_name = rec_sudo.readiness_level_id.name if rec_sudo.readiness_level_id else 'None'
                raise UserError(_(
                    "Cannot Deploy Candidate: 'Ready Now' Status Required!\n\n"
                    "Candidate '%(emp)s' has readiness level '%(readiness)s'.\n\n"
                    "Only candidates evaluated and categorized as 'Ready Now' can be deployed into critical positions.",
                    emp=rec_sudo.employee_id.name or rec_sudo.display_name,
                    readiness=readiness_name,
                ))

            rec_sudo.with_context(mail_notify_force_send=False, mail_post_autofollow=False).write({
                'state': 'placed',
                'active': False,
                'deployed_by_id': self.env.user.id,
                'deployment_date': now,
                'promoted_to_job_id': rec_sudo.critical_position_id.job_id.id if rec_sudo.critical_position_id and rec_sudo.critical_position_id.job_id else False,
                'promotion_detected_date': now,
            })
            rec_sudo._cleanup_exited_candidates(cancel_invitations=True)
            rec_sudo.with_context(mail_notify_force_send=False, mail_post_autofollow=False).message_post(
                body=_(
                    "<b>Candidate Deployed from Talent Pool</b><br/>"
                    "Deployed by <b>%s</b> on %s. Status updated to <b>Deployed</b>."
                ) % (self.env.user.name, fields.Datetime.to_string(now))
            )
            pos = rec_sudo.critical_position_id
            if pos:
                pos._compute_succession_stats()
                pos._log_governance(
                    'placed',
                    _("Successor Deployed from Pool: %s (Remaining Pool: %s, Successors Needed: %s)")
                    % (rec_sudo.employee_id.name or 'Candidate', pos.bench_strength, pos.bench_deficit),
                )
                pos.with_context(mail_notify_force_send=False, mail_post_autofollow=False).message_post(
                    body=_(
                        "<b>Successor Deployed from Pool</b><br/>"
                        "Candidate <b>%s</b> was deployed by <b>%s</b>.<br/>"
                        "Active Pool Coverage: <b>%s</b> | Successors Needed: <b>%s</b>."
                    ) % (rec_sudo.employee_id.name or 'Candidate', self.env.user.name, pos.bench_strength, pos.bench_deficit)
                )
            rec_sudo._notify_pool_departure(
                _('Deployed / Promoted'),
                _('Deployed from active talent pool by %s.') % self.env.user.name,
            )

        if len(self) == 1:
            rec_sudo = self.sudo()
            pos = rec_sudo.critical_position_id
            deficit_msg = _(" Successors needed for %s: %s.") % (pos.display_name, pos.bench_deficit) if pos else ""
            return self._notify_and_reload(
                _('Candidate Deployed'),
                _('%s status updated to Deployed.%s') % (rec_sudo.employee_id.name or 'Candidate', deficit_msg),
            )
        return self._notify_and_reload(
            _('Candidates Deployed'),
            _('%d candidate(s) status updated to Deployed.') % len(self),
        )

    @api.model
    def _get_pool_departure_notify_users(self):
        """Return active internal PPDD Officers, PPDD Managers, and SPMC users."""
        users = self.env['res.users'].sudo()
        for xmlid in (
            'bunna_succession_management.group_succession_ppdd',
            'bunna_succession_management.group_succession_ppdd_manager',
            'bunna_succession_management.group_succession_spmc',
        ):
            grp = self.env.ref(xmlid, raise_if_not_found=False)
            if grp:
                grp_users = grp.all_user_ids if hasattr(grp, 'all_user_ids') else grp.user_ids
                users |= grp_users
        return users.filtered(lambda u: u.active and not u.share)

    def _notify_pool_departure(self, outcome_label, detail=''):
        """Schedule To-Do alert on the Critical Position for PPDD Officers, PPDD Managers, and SPMC users."""
        if self.env.context.get('skip_departure_notify'):
            return
        notify_users = self._get_pool_departure_notify_users()
        if not notify_users:
            return
        Activity = self.env['mail.activity'].sudo()
        pos_model_id = self.env['ir.model'].sudo()._get_id('succession.critical.position')
        cand_model_id = self.env['ir.model'].sudo()._get_id('succession.candidate')
        today = fields.Date.today()

        for cand in self.sudo():
            pos = cand.critical_position_id.sudo() if cand.critical_position_id else False
            emp_name = cand.employee_id.name or cand.display_name or 'Candidate'
            pos_name = pos.display_name if pos else _('Critical Position')
            summary = _('Pool Departure (%(outcome)s): %(emp)s') % {
                'outcome': outcome_label,
                'emp': emp_name,
            }
            if pos:
                pos._compute_succession_stats()
                coverage_line = _('Remaining Active Pool Coverage: %s | Successors Needed: %s') % (
                    pos.bench_strength, pos.bench_deficit,
                )
            else:
                coverage_line = ''
            note_parts = [
                _('TALENT POOL DEPARTURE ALERT'),
                _('Candidate: %s') % emp_name,
                _('Critical Position: %s') % pos_name,
                _('Departure Reason: %s') % outcome_label,
            ]
            if detail:
                note_parts.append(detail)
            if coverage_line:
                note_parts.append(coverage_line)
            note = '\n'.join(note_parts)

            target_rec = pos or cand
            target_rec._send_succession_notification(
                notify_users,
                summary=summary,
                body_text=note,
                button_label=_('Open Position') if pos else _('Open Candidate'),
                date_deadline=today,
                schedule_todo=True,
                send_discuss=True,
                send_inbox=True,
                toast_type='warning',
            )

    @api.model
    def _cron_check_readiness_review_overdue(self):
        """
        Daily Cron: Alert PPDD when an approved Talent Pool candidate's readiness
        review exceeds the configured Readiness Review Cycle (months).
        Guarded by succession policy: succ_alert_readiness_expiry.
        """
        from dateutil.relativedelta import relativedelta
        policy = self.env['succession.governance.policy'].get_policy()
        if not policy.succ_alert_readiness_expiry:
            return
        months = policy.succ_readiness_review_months or 6
        cutoff_dt = fields.Datetime.now() - relativedelta(months=months)
        ppdd_users = self._get_group_users(
            'bunna_succession_management.group_succession_ppdd',
            'bunna_succession_management.group_succession_ppdd_manager',
        )
        if not ppdd_users:
            return

        candidates = self.sudo().search([
            ('active', '=', True),
            ('state', '=', 'approved'),
            ('assessment_result', '=', 'pass'),
        ])
        Activity = self.env['mail.activity'].sudo()
        cand_model_id = self.env['ir.model'].sudo()._get_id('succession.candidate')
        today = fields.Date.today()
        for cand in candidates:
            last_dt = cand.approval_date or cand.write_date
            if not last_dt or last_dt > cutoff_dt:
                continue
            summary = _('Readiness Review Overdue: %s') % (cand.employee_id.name or cand.display_name)
            note = _(
                'Candidate %(emp)s (%(pos)s) has not had a readiness review in over %(m)d month(s). '
                'Please review and update their readiness level.'
            ) % {
                'emp': cand.employee_id.name or cand.display_name,
                'pos': cand.critical_position_id.display_name if cand.critical_position_id else '',
                'm': months,
            }
            existing_uids = set(Activity.search([
                ('res_model_id', '=', cand_model_id),
                ('res_id', '=', cand.id),
                ('user_id', 'in', ppdd_users.ids),
                ('summary', '=', summary),
            ]).mapped('user_id.id'))
            pending_users = ppdd_users.filtered(lambda u: u.id not in existing_uids)
            if pending_users:
                cand._send_succession_notification(
                    pending_users,
                    summary=summary,
                    body_text=note,
                    button_label=_('Review Candidate'),
                    date_deadline=today,
                    schedule_todo=True,
                    send_discuss=True,
                    send_inbox=True,
                    send_toast=False,
                    sender_mode='system',
                )

    @api.model
    def _cleanup_exited_candidates(self, candidates=None, cancel_invitations=True):
        """Close open activities, cancel incomplete IDPs, and cancel open invitations for exited candidates."""
        target = candidates if candidates is not None else self
        if not target:
            return
        target_sudo = target.sudo()
        Activity = self.env['mail.activity'].sudo()

        # 1. Remove pending mail activities on the departed candidate records
        cand_acts = Activity.search([
            ('res_model', '=', 'succession.candidate'),
            ('res_id', 'in', target_sudo.ids),
        ])
        if cand_acts:
            cand_acts.unlink()

        # 2. Cancel incomplete development plans (preserve completed historical plans)
        open_plans = self.env['succession.development.plan'].with_context(active_test=False).sudo().search([
            ('candidate_id', 'in', target_sudo.ids),
            ('state', 'in', ['draft', 'submitted', 'active', 'extension_pending', 'extended']),
        ])
        if open_plans:
            plan_acts = Activity.search([
                ('res_model', '=', 'succession.development.plan'),
                ('res_id', 'in', open_plans.ids),
            ])
            if plan_acts:
                plan_acts.unlink()
            open_plans.with_context(force_write=True, mail_notify_force_send=False, mail_post_autofollow=False).write({
                'state': 'cancelled',
            })

        # 3. Cancel pending invitations for exited candidates
        if cancel_invitations and 'succession.candidate.invitation' in self.env:
            pairs = {
                (c.employee_id.id, c.critical_position_id.id)
                for c in target_sudo
                if c.employee_id and c.critical_position_id
            }
            if pairs:
                emp_ids = list({e for e, _ in pairs})
                pos_ids = list({p for _, p in pairs})
                open_invs = self.env['succession.candidate.invitation'].sudo().search([
                    ('employee_id', 'in', emp_ids),
                    ('critical_position_id', 'in', pos_ids),
                    ('state', 'in', ['invited', 'accepted']),
                ]).filtered(lambda i: (i.employee_id.id, i.critical_position_id.id) in pairs)
                if open_invs:
                    inv_acts = Activity.search([
                        ('res_model', '=', 'succession.candidate.invitation'),
                        ('res_id', 'in', open_invs.ids),
                    ])
                    if inv_acts:
                        inv_acts.unlink()
                    open_invs.with_context(skip_expire_check=True).write({'state': 'cancelled'})

    @api.model
    def _backfill_nomination_snapshots(self, candidates):
        """Ensure existing candidates record their initial job/grade baseline before promotion checks."""
        missing = candidates.sudo().filtered(lambda c: c.employee_id and (not c.nominated_job_id or not c.nominated_grade_id))
        if not missing:
            return
        HasHist = 'hr.job.history' in self.env
        Hist = self.env['hr.job.history'].sudo() if HasHist else None
        for cand in missing:
            emp = cand.employee_id.sudo()
            job_val = cand.nominated_job_id
            grade_val = cand.nominated_grade_id
            if HasHist and cand.create_date:
                prev_hist = Hist.search([
                    ('employee_id', '=', emp.id),
                    ('create_date', '<=', cand.create_date),
                ], order='job_history_start_date desc, id desc', limit=1)
                if prev_hist:
                    job_val = job_val or prev_hist.to_job_id or prev_hist.job_id
                    grade_val = grade_val or prev_hist.to_grade_id or prev_hist.grade_id
            if not job_val:
                job_val = emp.job_id or getattr(emp, 'job_position', False)
            if not grade_val:
                grade_val = emp.job_grade or getattr(emp, 'grade_id', False)
            vals = {}
            if job_val and not cand.nominated_job_id:
                vals['nominated_job_id'] = job_val.id
            if grade_val and not cand.nominated_grade_id:
                vals['nominated_grade_id'] = grade_val.id
            if vals:
                cand.with_context(force_write=True).write(vals)

    def _detect_promotion_outcome(self):
        """Inspect a candidate and return ('placed'|'promoted_other', target_job_id) or (None, False)."""
        self.ensure_one()
        cand = self.sudo()
        emp = cand.employee_id.sudo() if cand.employee_id else False
        pos = cand.critical_position_id.sudo() if cand.critical_position_id else False
        if not emp or not pos:
            return None, False

        emp_job = emp.job_id or getattr(emp, 'job_position', False)
        emp_grade = emp.job_grade or getattr(emp, 'grade_id', False)
        pos_job = pos.job_id

        # Case 1: Placed / promoted into the target Critical Position itself
        if pos_job and emp_job and emp_job.id == pos_job.id:
            return 'placed', emp_job.id

        # Case 2: Promoted into ANOTHER position
        ref_date = cand.nomination_date or (cand.create_date.date() if cand.create_date else fields.Date.today())
        promo_hist = False
        if 'hr.job.history' in self.env and cand.create_date:
            promo_hist = self.env['hr.job.history'].sudo().search([
                ('employee_id', '=', emp.id),
                '|', ('reason_for_movement', '=', 'promotion'),
                     ('reason_for_change', '=', 'promotion'),
                '|', ('create_date', '>=', cand.create_date),
                     ('job_history_start_date', '>', ref_date),
            ], order='job_history_start_date desc, id desc', limit=1)
        elif 'hr.job.history' in self.env:
            promo_hist = self.env['hr.job.history'].sudo().search([
                ('employee_id', '=', emp.id),
                '|', ('reason_for_movement', '=', 'promotion'),
                     ('reason_for_change', '=', 'promotion'),
                ('job_history_start_date', '>', ref_date),
            ], order='job_history_start_date desc, id desc', limit=1)

        if promo_hist:
            from_rank = self._get_grade_rank(promo_hist.from_grade_id)
            to_rank = self._get_grade_rank(promo_hist.to_grade_id)
            if from_rank > 0 and to_rank > 0 and to_rank < from_rank:
                return None, False
            target_job = promo_hist.to_job_id or promo_hist.job_id or emp_job
            changed_since_nom = (
                not cand.nominated_job_id
                or (target_job and target_job.id != cand.nominated_job_id.id)
                or (promo_hist.to_grade_id and cand.nominated_grade_id and promo_hist.to_grade_id.id != cand.nominated_grade_id.id)
                or (emp_job and cand.nominated_job_id and emp_job.id != cand.nominated_job_id.id)
            )
            if changed_since_nom and (not pos_job or not target_job or target_job.id != pos_job.id):
                return 'promoted_other', (target_job.id if target_job else False)

        # Fallback: grade + job increased compared to nomination snapshot without a history promo tag
        if cand.nominated_job_id and emp_job and emp_job.id != cand.nominated_job_id.id:
            if cand.nominated_grade_id and emp_grade and emp_grade.id != cand.nominated_grade_id.id:
                nom_rank = self._get_grade_rank(cand.nominated_grade_id)
                cur_rank = self._get_grade_rank(emp_grade)
                if cur_rank > nom_rank > 0:
                    return 'promoted_other', emp_job.id

        return None, False

    @api.model
    def _mark_resigned_for_employees(self, employees):
        """Transition active succession candidates for resigned/departed employees to 'resigned' and archive them."""
        if not employees:
            return self.env['succession.candidate']
        resigned_emps = employees.sudo().filtered(lambda e: self._is_employee_resigned(e))
        if not resigned_emps:
            return self.env['succession.candidate']
        if 'succession.candidate.invitation' in self.env:
            self.env['succession.candidate.invitation'].sudo()._cancel_for_inactive_employees(resigned_emps)
        candidates = self.with_context(active_test=False).sudo().search([
            ('employee_id', 'in', resigned_emps.ids),
            ('state', 'in', self._RESIGNATION_ELIGIBLE_CANDIDATE_STATES),
        ])
        if not candidates:
            return candidates
        now = fields.Datetime.now()
        affected_positions = candidates.mapped('critical_position_id')
        candidates.with_context(force_write=True, mail_notify_force_send=False, mail_post_autofollow=False).write({
            'state': 'resigned',
            'active': False,
            'resignation_detected_date': now,
        })
        self._cleanup_exited_candidates(candidates, cancel_invitations=True)
        for cand in candidates:
            cand.with_context(mail_notify_force_send=False, mail_post_autofollow=False).message_post(
                body=_(
                    "<b>Employee Resigned from the Bank</b><br/>"
                    "Employee <b>%s</b> has resigned or separated from the bank. "
                    "Candidate status updated to <b>Employee Resigned</b>, archived from active pipelines, and removed from active pool count."
                ) % (cand.employee_id.name or 'Employee')
            )
        if affected_positions:
            affected_positions.sudo()._compute_succession_stats()
            for pos in affected_positions.sudo():
                pos._log_governance(
                    'note',
                    _("Candidate Resigned: Active Pool Coverage %s, Successors Needed: %s")
                    % (pos.bench_strength, pos.bench_deficit),
                )
        candidates._notify_pool_departure(_('Employee Resigned'))
        return candidates

    @api.model
    def _mark_demoted_for_employees(self, employees):
        """Transition active succession candidates for demoted employees to 'demoted' and archive them."""
        if not employees:
            return self.env['succession.candidate']
        demoted_emps = employees.sudo().filtered(lambda e: self._is_employee_demoted(e))
        if not demoted_emps:
            return self.env['succession.candidate']
        if 'succession.candidate.invitation' in self.env:
            self.env['succession.candidate.invitation'].sudo()._cancel_for_inactive_employees(demoted_emps)
        candidates = self.with_context(active_test=False).sudo().search([
            ('employee_id', 'in', demoted_emps.ids),
            ('state', 'in', self._STATUS_CHANGE_ELIGIBLE_STATES),
        ])
        if not candidates:
            return candidates
        now = fields.Datetime.now()
        affected_positions = candidates.mapped('critical_position_id')
        candidates.with_context(force_write=True, mail_notify_force_send=False, mail_post_autofollow=False).write({
            'state': 'demoted',
            'active': False,
            'demotion_detected_date': now,
        })
        self._cleanup_exited_candidates(candidates, cancel_invitations=True)
        for cand in candidates:
            cand.with_context(mail_notify_force_send=False, mail_post_autofollow=False).message_post(
                body=_(
                    "<b>Employee Demoted</b><br/>"
                    "Employee <b>%s</b> has been demoted or flagged as ineligible for succession. "
                    "Candidate status updated to <b>Employee Demoted</b>, archived from active pipelines, and removed from active pool count."
                ) % (cand.employee_id.name or 'Employee')
            )
        if affected_positions:
            affected_positions.sudo()._compute_succession_stats()
            for pos in affected_positions.sudo():
                pos._log_governance(
                    'note',
                    _("Candidate Demoted: Active Pool Coverage %s, Successors Needed: %s")
                    % (pos.bench_strength, pos.bench_deficit),
                )
        candidates._notify_pool_departure(_('Employee Demoted'))
        return candidates

    @api.model
    def _sync_talent_pool_status_changes(self):
        """Detect and archive active candidates whose employees resigned, were demoted, or were promoted."""
        Cand = self.with_context(active_test=False).sudo()

        # 0. Archive any departed candidates still marked active (e.g. legacy resigned rows)
        stale_active_departed = Cand.search([
            ('state', 'in', self._DEPARTED_STATES),
            ('active', '=', True),
        ])
        if stale_active_departed:
            stale_positions = stale_active_departed.mapped('critical_position_id')
            stale_active_departed.with_context(force_write=True, mail_notify_force_send=False, mail_post_autofollow=False).write({
                'active': False,
            })
            self._cleanup_exited_candidates(stale_active_departed, cancel_invitations=True)
            if stale_positions:
                stale_positions.sudo()._compute_succession_stats()

        # Also cancel open invitations for any resigned / inactive employees
        if 'succession.candidate.invitation' in self.env:
            self.env['succession.candidate.invitation'].sudo()._cancel_for_inactive_employees()

        candidates = Cand.search([
            ('state', 'in', self._STATUS_CHANGE_ELIGIBLE_STATES),
        ])
        if not candidates:
            return True

        # Ensure baseline snapshots exist before checking promotions
        self._backfill_nomination_snapshots(candidates)

        # 1. Sync Resignations
        resigned_candidates = self._mark_resigned_for_employees(candidates.mapped('employee_id'))

        # Remaining candidates to check
        remaining = candidates - resigned_candidates
        if not remaining:
            return True

        # 2. Sync Demotions
        demoted_candidates = self._mark_demoted_for_employees(remaining.mapped('employee_id'))

        # Remaining candidates to check
        remaining = remaining - demoted_candidates
        if not remaining:
            return True

        # 3. Sync Promotions / Placements (both into Target Critical Position & into Other Roles)
        now = fields.Datetime.now()
        affected_positions = self.env['succession.critical.position'].sudo()
        for cand in remaining:
            outcome, target_job_id = cand._detect_promotion_outcome()
            if not outcome:
                continue
            pos = cand.critical_position_id.sudo() if cand.critical_position_id else False
            emp_name = cand.employee_id.name or 'Employee'
            if outcome == 'placed':
                cand.with_context(force_write=True, mail_notify_force_send=False, mail_post_autofollow=False).write({
                    'state': 'placed',
                    'active': False,
                    'deployment_date': now,
                    'promoted_to_job_id': target_job_id,
                    'promotion_detected_date': now,
                })
                self._cleanup_exited_candidates(cand, cancel_invitations=True)
                cand.with_context(mail_notify_force_send=False, mail_post_autofollow=False).message_post(
                    body=_(
                        "<b>Promotion / Deployment Detected</b><br/>"
                        "Employee <b>%s</b> has assumed the target position of <b>%s</b>. "
                        "Status updated to <b>Deployed / Promoted</b> and archived from active pool."
                    ) % (emp_name, pos.display_name if pos else 'Target Position')
                )
                cand._notify_pool_departure(
                    _('Deployed / Promoted'),
                    _('Employee %s assumed target role %s.') % (emp_name, pos.display_name if pos else 'Target Position'),
                )
            elif outcome == 'promoted_other':
                new_job_rec = self.env['hr.job'].sudo().browse(target_job_id) if target_job_id else False
                new_job_name = new_job_rec.name if new_job_rec and new_job_rec.exists() else (cand.employee_id.job_id.name if cand.employee_id.job_id else 'Another Position')
                cand.with_context(force_write=True, mail_notify_force_send=False, mail_post_autofollow=False).write({
                    'state': 'promoted_other',
                    'active': False,
                    'promoted_to_job_id': target_job_id,
                    'promotion_detected_date': now,
                })
                self._cleanup_exited_candidates(cand, cancel_invitations=True)
                cand.with_context(mail_notify_force_send=False, mail_post_autofollow=False).message_post(
                    body=_(
                        "<b>Candidate Promoted to Another Position</b><br/>"
                        "Employee <b>%s</b> has been promoted to <b>%s</b>. "
                        "Candidate removed from the active pipeline for <b>%s</b> and archived under <b>Promoted (Other Role)</b>."
                    ) % (emp_name, new_job_name, pos.display_name if pos else 'Target Position')
                )
                cand._notify_pool_departure(
                    _('Promoted (Other Role)'),
                    _('Promoted to: %s') % new_job_name,
                )
            if pos:
                affected_positions |= pos
                pos._log_governance(
                    'placed' if outcome == 'placed' else 'note',
                    _("Candidate %s (%s): Active Pool Coverage %s, Successors Needed: %s") % (
                        emp_name,
                        'Deployed to Target Role' if outcome == 'placed' else 'Promoted to Other Role',
                        pos.bench_strength,
                        pos.bench_deficit,
                    ),
                )

        if affected_positions:
            affected_positions.sudo()._compute_succession_stats()

        return True

    def action_mark_demoted(self):
        """Manually mark candidate as Demoted, archive, and exclude from active pool."""
        now = fields.Datetime.now()
        for rec in self:
            rec.sudo().with_context(force_write=True, mail_notify_force_send=False, mail_post_autofollow=False).write({
                'state': 'demoted',
                'active': False,
                'demotion_detected_date': now,
            })
            rec.sudo()._cleanup_exited_candidates(cancel_invitations=True)
            if rec.critical_position_id:
                rec.critical_position_id.sudo()._log_governance(
                    'note',
                    'Candidate %s marked as Demoted for %s' % (
                        rec.employee_id.name, rec.critical_position_id.display_name))
                rec.critical_position_id.sudo()._compute_succession_stats()
            rec.sudo().with_context(mail_notify_force_send=False, mail_post_autofollow=False).message_post(
                body=_('Candidate %s status updated to Employee Demoted and removed from active pool.') % rec.employee_id.name)
            rec.sudo()._notify_pool_departure(
                _('Employee Demoted'),
                _('Marked as demoted by %s.') % self.env.user.name,
            )
        return self._notify_and_reload(
            _('Candidate Marked as Demoted'),
            _('Candidate %s marked as Demoted and removed from active talent pool.') % self.employee_id.name,
            notif_type='warning',
        )

    def action_mark_resigned(self):
        """Manually mark candidate as Resigned, archive, and exclude from active pool."""
        now = fields.Datetime.now()
        for rec in self:
            rec.sudo().with_context(force_write=True, mail_notify_force_send=False, mail_post_autofollow=False).write({
                'state': 'resigned',
                'active': False,
                'resignation_detected_date': now,
            })
            rec.sudo()._cleanup_exited_candidates(cancel_invitations=True)
            if rec.critical_position_id:
                rec.critical_position_id.sudo()._log_governance(
                    'note',
                    'Candidate %s marked as Resigned for %s' % (
                        rec.employee_id.name, rec.critical_position_id.display_name))
                rec.critical_position_id.sudo()._compute_succession_stats()
            rec.sudo().with_context(mail_notify_force_send=False, mail_post_autofollow=False).message_post(
                body=_('Candidate %s status updated to Employee Resigned and removed from active pool.') % rec.employee_id.name)
            rec.sudo()._notify_pool_departure(
                _('Employee Resigned'),
                _('Marked as resigned by %s.') % self.env.user.name,
            )
        return self._notify_and_reload(
            _('Candidate Marked as Resigned'),
            _('Candidate %s marked as Resigned and removed from active talent pool.') % self.employee_id.name,
            notif_type='warning',
        )

    @api.model
    def _repair_resigned_candidates(self):
        """Upgrade-safe sync: archive exited candidates and clear readiness on failed candidates."""
        failed_with_readiness = self.with_context(active_test=False).sudo().search([
            ('assessment_result', '=', 'fail'),
            ('readiness_level_id', '!=', False),
        ])
        if failed_with_readiness:
            affected_positions = failed_with_readiness.mapped('critical_position_id')
            failed_with_readiness.with_context(force_write=True, mail_notify_force_send=False, mail_post_autofollow=False).write({
                'readiness_level_id': False,
            })
            if affected_positions:
                affected_positions.sudo()._compute_succession_stats()
        return self._sync_talent_pool_status_changes()

    @api.model
    def _repair_legacy_deployment_states(self):
        """Upgrade-safe cleanup: reset candidates in removed deployment_* states back to SPMC Approved."""
        legacy_states = ('deployment_lm', 'deployment_po', 'deployment_ppdd', 'deployment_spmc')
        candidates = self.with_context(active_test=False).sudo().search([
            ('state', 'in', legacy_states),
        ])
        if not candidates:
            return True
        positions = candidates.mapped('critical_position_id')
        candidates.with_context(mail_notify_force_send=False, mail_post_autofollow=False).write({
            'state': 'approved',
        })
        if positions:
            positions.sudo()._compute_succession_stats()
        return True

    def action_compute_gap_analysis(self):
        """
        Pull the employee's latest approved competency assessment and compare
        against the Critical Position's required competencies (FR-SEL-002).
        Auto-suggests readiness level based on match percentage and PMS score.
        """
        self.ensure_one()
        if not self.critical_position_id.sudo().required_role_mapping_line_ids:
            raise UserError(
                _('The critical position has no required competencies configured. '
                  'Please ask HR to update the critical position profile.'))

        # Clear existing gap lines
        self.competency_gap_ids.unlink()

        employee = self.employee_id
        gap_lines = []

        # Derive competency gaps directly from Succession Competency Evaluation (eval_line_ids)
        eval_lines_by_comp = {l.competency_id.id: l for l in self.eval_line_ids if l.competency_id}

        # Resolve employee's latest rated submitted Competency Assessment once
        latest_asm = False
        if 'competency.assessment' in self.env:
            asms = self.env['competency.assessment'].sudo().search([
                ('employee_id', '=', employee.id),
                ('state', 'in', ['submitted', 'approved', 'locked']),
            ], order='id desc')
            has_ratings = lambda a: any(
                l.current_level or l.weighted_current_level or l.current_level_num
                for l in a.line_ids
            )
            for atype in ('self', 'supervisor', 'team'):
                latest_asm = next((a for a in asms if a.assessment_type == atype and has_ratings(a)), False)
                if latest_asm:
                    break
            if not latest_asm:
                latest_asm = next((a for a in asms if has_ratings(a)), asms[:1])

        for mapping_line in self.critical_position_id.sudo().required_role_mapping_line_ids:
            competency = mapping_line.competency_id
            required_score = float(mapping_line.required_proficiency or '3.0')
            weight = mapping_line.weight or 1.0

            current_score = 0.0
            eval_line = eval_lines_by_comp.get(competency.id)
            if eval_line and (eval_line.score or eval_line.manager_score):
                current_score = float(eval_line.score or eval_line.manager_score)
            elif latest_asm:
                asm_line = latest_asm.line_ids.filtered(lambda l: l.competency_id.id == competency.id)
                if asm_line:
                    current_score = asm_line[0].weighted_current_level or float(
                        asm_line[0].current_level_num or (asm_line[0].current_level if asm_line[0].current_level and str(asm_line[0].current_level).isdigit() else 0.0)
                    )

            gap_val = current_score - required_score
            if gap_val > 0.0:
                status = 'exceeds'
            elif gap_val == 0.0:
                status = 'meets'
            else:
                status = 'below'

            gap_lines.append({
                'candidate_id': self.id,
                'competency_id': competency.id,
                'weight': weight,
                'required_score': required_score,
                'current_score': current_score,
                'gap_score': gap_val,
                'achievement_status': status,
                '_req': required_score,
                '_cur': current_score,
            })

        # Calculate weighted match percentage based on Assessment Score and Required Weight
        total_req_weighted = 0.0
        total_cur_weighted = 0.0
        
        for g in gap_lines:
            w = g['weight']
            req = g.pop('_req')
            cur = g.pop('_cur')
            
            # Cap current score at required score so overachieving in one doesn't hide failing in another
            cur_capped = min(cur, req)
            
            total_req_weighted += (req * w)
            total_cur_weighted += (cur_capped * w)

        self.env['succession.candidate.competency.gap'].create(gap_lines)

        match_pct = round((total_cur_weighted / total_req_weighted) * 100, 1) if total_req_weighted > 0.0 else 0.0
        pms = self.latest_pms_score or 0.0

        # Gap analysis computed notification
        self.invalidate_recordset(['competency_match_percent'])
        
        self.with_context(mail_notify_force_send=False, mail_post_autofollow=False).message_post(
            body=_('Gap analysis computed. Match: %s%%. PMS: %.1f.') % (
                match_pct, pms))

        return self._notify_and_reload(
            _('Gap Analysis Complete'),
            _('Competency match: %s%%.') % match_pct,
            notif_type='info',
        )

    def _render_assessment_reportlab_pdf(self):
        """Render Candidate Assessment & Re-Assessment History PDF directly via ReportLab."""
        buf, doc, usable_w = pdfu.create_pdf_buffer(is_landscape=False)
        styles = pdfu.make_styles()
        logo_path = self.env['succession.report.wizard']._get_logo_path()
        story = []

        for idx, cand in enumerate(self.sudo()):
            if idx > 0:
                story.append(PageBreak())
            story.extend(pdfu.build_corporate_banner(
                logo_path,
                'BUNNA BANK S.C. - PPDD SUCCESSION MANAGEMENT',
                'Candidate Succession Assessment & Re-Assessment History',
                '',
                usable_w,
                styles,
            ))
            meta_tbl = Table(
                [
                    [pdfu.p('Candidate', styles['td_bold']), pdfu.p(cand.employee_id.name or '', styles['td_left']),
                     pdfu.p('Target Position', styles['td_bold']), pdfu.p(cand.critical_position_id.display_name or '', styles['td_left'])],
                    [pdfu.p('Department', styles['td_bold']), pdfu.p(cand.department_id.name or '', styles['td_left']),
                     pdfu.p('Current Assessment', styles['td_bold']), pdfu.p(cand.assessment_cycle_display or 'Assessment #1', styles['td_left'])],
                    [pdfu.p('Final Score', styles['td_bold']), pdfu.p(f"{cand.final_assessment_score or 0.0:.2f}%", styles['sum_left']),
                     pdfu.p('Readiness Level', styles['td_bold']), pdfu.p(cand.readiness_level_id.name or 'Pending', styles['td_left'])],
                ],
                colWidths=[usable_w * 0.18, usable_w * 0.32, usable_w * 0.18, usable_w * 0.32],
            )
            meta_tbl.setStyle(TableStyle([
                ('GRID', (0, 0), (-1, -1), 0.4, pdfu.BORDER_GRAY),
                ('BACKGROUND', (0, 0), (0, -1), pdfu.TINT_MAROON),
                ('BACKGROUND', (2, 0), (2, -1), pdfu.TINT_MAROON),
                ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                ('TOPPADDING', (0, 0), (-1, -1), 4),
                ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
            ]))
            story.extend([meta_tbl, Spacer(1, 5 * mm), pdfu.p('Current Assessment Scorecard', styles['section_title']), Spacer(1, 2 * mm)])

            sc_rows = [[
                pdfu.p('Component', styles['th_left']),
                pdfu.p('Weight (%)', styles['th_right']),
                pdfu.p('Applicability', styles['th_center']),
                pdfu.p('Score (0-100)', styles['th_right']),
                pdfu.p('Contribution', styles['th_right']),
            ]]
            for line in cand.assessment_result_ids:
                sc_rows.append([
                    pdfu.p(line.component_id.name or '', styles['td_left']),
                    pdfu.p(f"{line.weight or 0.0:.2f}", styles['td_right']),
                    pdfu.p('N/A' if line.waived else 'Applicable', styles['td_center']),
                    pdfu.p(f"{line.display_score or 0.0:.2f}", styles['td_right']),
                    pdfu.p(f"{line.contribution or 0.0:.2f}", styles['td_right']),
                ])
            story.append(pdfu.build_data_table(
                sc_rows, [usable_w * 0.36, usable_w * 0.14, usable_w * 0.16, usable_w * 0.17, usable_w * 0.17],
            ))

            if cand.assessment_history_ids:
                story.extend([Spacer(1, 5 * mm), pdfu.p('Archived Re-Assessment History', styles['section_title']), Spacer(1, 2 * mm)])
                state_sel = dict(cand.assessment_history_ids._fields['previous_state'].selection)
                h_rows = [[
                    pdfu.p('Assessment', styles['th_left']),
                    pdfu.p('Status', styles['th_left']),
                    pdfu.p('Score (%)', styles['th_right']),
                    pdfu.p('Readiness', styles['th_left']),
                    pdfu.p('Archived On', styles['th_left']),
                    pdfu.p('Reason', styles['th_left']),
                ]]
                for h in cand.assessment_history_ids:
                    h_rows.append([
                        pdfu.p(h.cycle_display or '', styles['td_left']),
                        pdfu.p(state_sel.get(h.previous_state, h.previous_state or ''), styles['td_left']),
                        pdfu.p(f"{h.final_assessment_score or 0.0:.2f}", styles['td_right']),
                        pdfu.p(h.readiness_level_id.name or '-', styles['td_left']),
                        pdfu.p(h.reopened_date.strftime('%Y-%m-%d %H:%M') if h.reopened_date else '', styles['td_left']),
                        pdfu.p(h.reason or '', styles['td_left']),
                    ])
                story.append(pdfu.build_data_table(
                    h_rows,
                    [usable_w * 0.14, usable_w * 0.13, usable_w * 0.11, usable_w * 0.17, usable_w * 0.16, usable_w * 0.29],
                    header_color=pdfu.NAVY,
                ))

        doc.build(story, canvasmaker=pdfu.NumberedPdfCanvas)
        return buf.getvalue()

    def unlink(self):
        can_delete = (
            self.env.is_admin()
            or self.env.user.has_group('base.group_system')
            or self.env.user.has_group('bunna_succession_management.group_succession_admin')
            or self.env.user.has_group('bunna_succession_management.group_succession_ppdd_manager')
            or self.env.user.has_group('bunna_succession_management.group_succession_spmc')
        )
        if not can_delete:
            raise AccessError(_('Only PPDD Managers and Succession Administrators can delete candidate records.'))
        draft_recs = self.env['succession.candidate']
        archive_recs = self.env['succession.candidate']
        for rec in self:
            if rec.sudo().state == 'draft':
                draft_recs |= rec
            else:
                archive_recs |= rec
        res = True
        if archive_recs:
            archive_recs.sudo().write({'active': False})
        if draft_recs:
            res = super(SuccessionCandidate, draft_recs.sudo()).unlink()
        self.env.registry.clear_cache()
        return res

    _employee_position_uniq = models.Constraint(
        'unique(employee_id, critical_position_id)',
        'This employee is already a candidate for this critical position!',
    )


class SuccessionCandidateCompetencyGap(models.Model):
    """
    Competency Gap Line for a Succession Candidate (FR-SEL-002).
    Side-by-side comparison of Current vs Required proficiency
    for each competency required by the Critical Position.
    """
    _name = 'succession.candidate.competency.gap'
    _description = 'Succession Candidate Competency Gap'
    _order = 'achievement_status desc, competency_id'

    candidate_id = fields.Many2one(
        'succession.candidate', string='Candidate',
        required=True, ondelete='cascade', index=True)
    critical_position_id = fields.Many2one(
        'succession.critical.position', string='Critical Position',
        related='candidate_id.critical_position_id', store=True, readonly=True, index=True)
    department_id = fields.Many2one(
        'hr.department', string='Department',
        related='candidate_id.department_id', store=True, readonly=True, index=True)
    competency_id = fields.Many2one(
        'competency.competency', string='Competency',
        required=True, ondelete='restrict', index=True)
    competency_pillar = fields.Selection(
        related='competency_id.pillar', string='Pillar', store=True, readonly=True, index=True)
    weight = fields.Float(string='Weight', default=1.0)
    required_score = fields.Float(string='Required Score', required=True)
    current_score = fields.Float(string='Assessment Score', required=True, default=0.0)
    gap_score = fields.Float(string='Variance (+/-)', readonly=True)
    
    variance_display = fields.Char(string='Variance', compute='_compute_variance_display')

    @api.depends('gap_score')
    def _compute_variance_display(self):
        for rec in self:
            if rec.gap_score == 0.0:
                rec.variance_display = 'Match'
            else:
                # User specifically requested all positive numbers for better UX
                rec.variance_display = f"{abs(rec.gap_score):.2f}"
                
    # DEPRECATED FIELDS: Kept temporarily to prevent browser cache crashes (RPC_ERROR)
    # The client might still request these until a hard refresh is performed.
    required_proficiency = fields.Char(string='(Deprecated) Req', compute='_compute_deprecated', store=False)
    current_proficiency = fields.Char(string='(Deprecated) Cur', compute='_compute_deprecated', store=False)
    gap = fields.Integer(string='(Deprecated) Gap', compute='_compute_deprecated', store=False)

    def _compute_deprecated(self):
        for rec in self:
            rec.required_proficiency = str(rec.required_score)
            rec.current_proficiency = str(rec.current_score)
            rec.gap = int(rec.gap_score)
    achievement_status = fields.Selection([
        ('exceeds', 'Exceeds'),
        ('meets', 'Meets'),
        ('below', 'Gap / Below Required'),
    ], string='Status', index=True)

