# -*- coding: utf-8 -*-
import datetime
import re
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from .performance_notification_helper import send_performance_notification


def detect_period_type(period_rec=None, start_date=None, end_date=None, fiscal_year=None):
    if period_rec:
        code = (getattr(period_rec, 'code', '') or '').strip().upper()
        if code in ('H1', 'Q2', 'H-1', 'H 1'):
            return 'H1'
        if code in ('H2', 'Q4', 'H-2', 'H 2'):
            return 'H2'
        if code in ('Q1', 'Q-1', 'Q 1'):
            return 'Q1'
        if code in ('Q3', 'Q-3', 'Q 3'):
            return 'Q3'

        name = (getattr(period_rec, 'name', '') or '').strip().upper()
        normalized = re.sub(r'[^A-Z0-9]', ' ', name)
        words = normalized.split()

        # Check H1 / Q2 patterns
        if any(w in ('H1', 'Q2', 'SEM1', 'SEMESTER1') for w in words) or \
           'H1' in name or 'Q2' in name or \
           'HALF 1' in normalized or 'FIRST HALF' in normalized or '1ST HALF' in normalized or \
           'SEMESTER 1' in normalized or 'QUARTER 2' in normalized or '2ND QUARTER' in normalized or \
           'SECOND QUARTER' in normalized:
            return 'H1'

        # Check H2 / Q4 patterns
        if any(w in ('H2', 'Q4', 'SEM2', 'SEMESTER2') for w in words) or \
           'H2' in name or 'Q4' in name or \
           'HALF 2' in normalized or 'SECOND HALF' in normalized or '2ND HALF' in normalized or \
           'SEMESTER 2' in normalized or 'QUARTER 4' in normalized or '4TH QUARTER' in normalized or \
           'FOURTH QUARTER' in normalized:
            return 'H2'

        # Check Q1 patterns
        if any(w in ('Q1',) for w in words) or 'Q1' in name or \
           'QUARTER 1' in normalized or 'FIRST QUARTER' in normalized or '1ST QUARTER' in normalized:
            return 'Q1'

        # Check Q3 patterns
        if any(w in ('Q3',) for w in words) or 'Q3' in name or \
           'QUARTER 3' in normalized or 'THIRD QUARTER' in normalized or '3RD QUARTER' in normalized:
            return 'Q3'

    if start_date and end_date and fiscal_year:
        fy_start = fiscal_year.date_start
        fy_end = fiscal_year.date_end
        if fy_start and fy_end:
            total_days = (fy_end - fy_start).days
            mid_date = fy_start + datetime.timedelta(days=total_days // 2)
            if end_date <= mid_date:
                return 'H1'
            else:
                return 'H2'

    return False


def get_target_for_period(sc_line, period_type):
    if not sc_line:
        return 0.0
    if period_type == 'H1':
        return sc_line.h1_target or 0.0
    elif period_type == 'H2':
        return sc_line.h2_target or 0.0
    elif period_type == 'Q1':
        return sc_line.q1_target or 0.0
    elif period_type == 'Q3':
        return sc_line.q3_target or 0.0
    elif period_type == 'ANNUAL':
        return sc_line.annual_target or 0.0
    return 0.0


def get_line_max_score(weight, measure=None, job_measure=None):
    """Return manual max score from job measure or performance measure, else default to weight."""
    if job_measure:
        if (job_measure.max_score or 0.0) > 0.0:
            return job_measure.max_score
        parent_measure = job_measure.job_objective_id.parent_measure_id if job_measure.job_objective_id else False
        if parent_measure and (parent_measure.max_score or 0.0) > 0.0:
            return parent_measure.max_score
    if measure and (measure.max_score or 0.0) > 0.0:
        return measure.max_score
    return weight or 0.0


def calculate_appraisal_accomplishment(target, uploaded, weight, appraisal_type='number', max_score=None):
    """Compute (% accomplished, capped score) handling negative values and custom max score."""
    target = target or 0.0
    uploaded = uploaded or 0.0
    weight = weight or 0.0
    app_type = (appraisal_type or 'number').lower()

    if app_type in ('expense', 'hours', 'days'):
        accomplished = round(((target / uploaded) * 100.0), 2) if uploaded != 0 else 0.0
    elif target < 0:
        # Negative target (e.g. target=-1000): uploaded=-500 is +500 progress (150%, over-achieved);
        # worse loss (e.g. target=-500, uploaded=-1000 -> 0%) reduces accomplishment below 100%.
        accomplished = round((((uploaded - target) / abs(target)) * 100.0) + 100.0, 2)
    elif target != 0:
        accomplished = round(((uploaded / target) * 100.0), 2)
    else:
        accomplished = 0.0

    effective_max = max_score if (max_score is not None and max_score > 0.0) else weight
    score = round((accomplished / 100.0) * weight, 2)
    if score < 0:
        score = 0.0
    if effective_max > 0 and score > effective_max:
        score = effective_max
    return accomplished, score


class T2Appraisal(models.Model):
    _name = 't2.appraisal'
    _description = 'Tier 2 Performance Appraisal'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'start_date desc, name'

    name = fields.Char(
        string='Appraisal Name',
        compute='_compute_name',
        store=True,
        readonly=True,
    )
    scorecard_id = fields.Many2one(
        't2.scorecard',
        string='Tier 2 Scorecard',
        readonly=True,
    )
    planning_name = fields.Char(
        string='Planning Name',
        readonly=True,
    )
    fiscal_year_id = fields.Many2one(
        'performance.fiscal.year',
        string='Fiscal Year',
        readonly=True,
    )
    fiscal_year_date_start = fields.Date(
        string='Fiscal Year Start Date',
        related='fiscal_year_id.date_start',
        readonly=True,
    )
    fiscal_year_date_end = fields.Date(
        string='Fiscal Year End Date',
        related='fiscal_year_id.date_end',
        readonly=True,
    )
    appraisal_period_id = fields.Many2one(
        'appraisal.period',
        string='Appraisal Period',
        readonly=True,
    )
    appraisal_period_code = fields.Selection(
        related='appraisal_period_id.code',
        store=True,
        readonly=True,
    )
    company_id = fields.Many2one(
        'res.company',
        string='Company Name',
        default=lambda self: self.env.company,
        readonly=True,
    )
    employee_id = fields.Many2one(
        'hr.employee',
        string='Employee',
        required=True,
        default=lambda self: self.env.user.employee_id,
    )
    employee_image_128 = fields.Image(
        string='Employee Photo',
        related='employee_id.image_128',
        compute_sudo=True,
        max_width=128,
        max_height=128,
        store=True,
    )
    operating_unit_id = fields.Many2one(
        'operating.unit',
        string='Operating Unit Name',
        compute='_compute_operating_unit_id',
        store=True,
        readonly=False,
    )
    department_id = fields.Many2one(
        'hr.department',
        compute='_compute_department_id',
        compute_sudo=True,
        string='Department',
        store=True,
    )
    job_id = fields.Many2one(
        'hr.job',
        string='Job Position',
        readonly=True,
    )
    start_date = fields.Date(
        string='Period Start Date',
        readonly=True,
    )
    end_date = fields.Date(
        string='Period End Date',
        readonly=True,
    )
    appraisal_date = fields.Date(
        string='Appraisal Date',
        default=fields.Date.context_today,
    )
    accept_by = fields.Date(
        string='Accept By',
        help='Date before which the employee should accept or reject the appraisal.',
    )

    @api.depends('employee_id', 'scorecard_id')
    def _compute_operating_unit_id(self):
        for rec in self:
            if rec.scorecard_id and rec.scorecard_id.operating_unit_id:
                rec.operating_unit_id = rec.scorecard_id.operating_unit_id
            elif rec.employee_id:
                obj = self.env['performance.objective'].search([('employee_id', '=', rec.employee_id.id)], limit=1)
                if obj and obj.employee_operating_unit_id:
                    rec.operating_unit_id = obj.employee_operating_unit_id
                elif hasattr(rec.employee_id, 'default_operating_unit_id') and rec.employee_id.default_operating_unit_id:
                    rec.operating_unit_id = rec.employee_id.default_operating_unit_id

    @api.depends('operating_unit_id', 'employee_id', 'fiscal_year_id', 'appraisal_period_id')
    def _compute_name(self):
        for rec in self:
            unit = rec.operating_unit_id.name if rec.operating_unit_id else (rec.employee_id.name if rec.employee_id else '')
            fy = rec.fiscal_year_id.name if rec.fiscal_year_id else ''
            period = rec.appraisal_period_id.name if rec.appraisal_period_id else ''
            parts = [unit, 'Appraisal', fy, period]
            rec.name = ' '.join([p for p in parts if p]).strip() or 'Tier 2 Appraisal'
    manager_id = fields.Many2one(
        'hr.employee',
        string='Manager',
    )
    manager_job_id = fields.Many2one(
        'hr.job',
        string='Manager Job Position',
        related='manager_id.job_id',
        compute_sudo=True,
        store=True,
        readonly=True,
    )
    employee_score = fields.Float(
        string='Employee Score',
        digits=(16, 2),
        compute='_compute_employee_score',
        store=True,
        readonly=False,
    )
    t2_allocation_id = fields.Many2one(
        'performance.t2.score.allocation',
        string='Score Allocation Rule',
        compute='_compute_source_allocation_score',
        store=True,
        readonly=True,
    )
    source_t2_appraisal_id = fields.Many2one(
        't2.appraisal',
        string='Source Tier 2 Appraisal',
        compute='_compute_source_allocation_score',
        store=True,
        readonly=True,
    )
    source_corp_appraisal_id = fields.Many2one(
        'corporate.appraisal',
        string='Source Corporate Appraisal',
        compute='_compute_source_allocation_score',
        store=True,
        readonly=True,
    )
    source_score = fields.Float(
        string='Allocated Source Score',
        digits=(16, 2),
        compute='_compute_source_allocation_score',
        store=True,
        readonly=True,
    )
    average_score = fields.Float(
        string='Average Score',
        digits=(16, 2),
        compute='_compute_average_score',
        store=True,
        readonly=True,
    )
    performance_rating = fields.Char(
        string='Performance Rating',
        compute='_compute_performance_rating',
        store=True,
        readonly=True,
    )
    state = fields.Selection([
        ('draft', 'Draft'),
        ('notified', 'Notified'),
        ('accepted', 'Accepted'),
        ('auto_accepted', 'Auto Accepted'),
        ('rejected', 'Rejected'),
    ], string='Status', default='draft', required=True, tracking=True, copy=False)
    rejection_reason = fields.Text(string='Rejection Reason', copy=False)
    manager_rejection_reply = fields.Text(string='Manager Rejection Response', copy=False, tracking=True)

    is_current_employee = fields.Boolean(
        compute='_compute_current_user_roles',
        string='Is Current Employee',
    )
    is_current_manager = fields.Boolean(
        compute='_compute_current_user_roles',
        string='Is Current Manager',
    )
    is_planning_role = fields.Boolean(
        compute='_compute_current_user_roles',
        string='Is Planning Role',
    )
    is_hr_role = fields.Boolean(
        compute='_compute_current_user_roles',
        string='Is HR Role',
    )
    is_admin_role = fields.Boolean(
        compute='_compute_current_user_roles',
        string='Is Admin Role',
    )

    @api.depends_context('uid')
    def _compute_current_user_roles(self):
        user = self.env.user
        is_planning = user.has_group('performance_management.group_performance_planning') or user.has_group('base.group_system')
        is_hr = user.has_group('performance_management.group_performance_hr') or user.has_group('base.group_system')
        is_admin = user.has_group('performance_management.group_performance_admin') or user.has_group('base.group_system')
        user_emp_ids = user.sudo().employee_ids.ids

        for rec in self:
            rec.is_planning_role = is_planning
            rec.is_hr_role = is_hr
            rec.is_admin_role = is_admin

            emp_sudo = rec.sudo().employee_id
            mgr_sudo = rec.sudo().manager_id

            emp_user = emp_sudo.user_id.id if emp_sudo else False
            emp_id = emp_sudo.id if emp_sudo else False
            rec.is_current_employee = bool(
                (emp_user and emp_user == user.id) or
                (emp_id and emp_id in user_emp_ids)
            )

            mgr_user = mgr_sudo.user_id.id if mgr_sudo else False
            mgr_id = mgr_sudo.id if mgr_sudo else False
            coach_user = emp_sudo.coach_id.user_id.id if emp_sudo and emp_sudo.coach_id else False
            parent_user = emp_sudo.parent_id.user_id.id if emp_sudo and emp_sudo.parent_id else False

            planning_parent = getattr(emp_sudo, 'planning_parent_id', False)
            planning_parent_user = planning_parent.user_id.id if planning_parent else False
            planning_parent_id = planning_parent.id if planning_parent else False

            ou_sudo = rec.sudo().operating_unit_id
            parent_ou_mgr = ou_sudo.parent_unit.manager_id if ou_sudo and ou_sudo.parent_unit else False
            parent_ou_mgr_user = parent_ou_mgr.user_id.id if parent_ou_mgr else False
            parent_ou_mgr_id = parent_ou_mgr.id if parent_ou_mgr else False

            rec.is_current_manager = bool(
                (mgr_user and mgr_user == user.id) or
                (mgr_id and mgr_id in user_emp_ids) or
                (coach_user and coach_user == user.id) or
                (parent_user and parent_user == user.id) or
                (planning_parent_user and planning_parent_user == user.id) or
                (planning_parent_id and planning_parent_id in user_emp_ids) or
                (parent_ou_mgr_user and parent_ou_mgr_user == user.id) or
                (parent_ou_mgr_id and parent_ou_mgr_id in user_emp_ids)
            )

    line_ids = fields.One2many(
        't2.appraisal.line',
        'appraisal_id',
        string='Performance Appraisal Details',
        copy=True,
    )

    @api.depends('employee_id')
    def _compute_department_id(self):
        for rec in self:
            rec.department_id = rec.sudo().employee_id.department_id if rec.sudo().employee_id else False

    @api.depends('line_ids.appraised_score', 'line_ids.appraised', 'line_ids.weight')
    def _compute_employee_score(self):
        for rec in self:
            appraised_lines = rec.line_ids.filtered(lambda l: l.appraised == 'yes')
            total_appraised_weight = sum(appraised_lines.mapped('weight'))
            total_score = sum(appraised_lines.mapped('appraised_score'))
            if total_appraised_weight > 0:
                rec.employee_score = round((total_score / total_appraised_weight) * 100.0, 2)
            else:
                rec.employee_score = 0.0

    def _find_source_appraisal_for_rule(self, rule):
        self.ensure_one()
        if not rule or not self.fiscal_year_id or not self.appraisal_period_id:
            return self.env['t2.appraisal'].browse(), self.env['corporate.appraisal'].browse()

        Alloc = self.env['performance.t2.score.allocation'].sudo()
        T2App = self.env['t2.appraisal'].sudo()
        CorpApp = self.env['corporate.appraisal'].sudo()
        OU = self.env['operating.unit'].sudo()

        base_domain = [
            ('fiscal_year_id', '=', self.fiscal_year_id.id),
            ('appraisal_period_id', '=', self.appraisal_period_id.id),
            ('state', '!=', 'rejected'),
        ]

        job_domain = []
        if rule.source_job_id:
            same_job_ids = Alloc._same_name_job_ids(rule.source_job_id)
            job_domain = [
                '|',
                ('job_id', 'in', same_job_ids),
                ('employee_id.job_id', 'in', same_job_ids),
            ]

        src_ou = rule.source_operating_unit_id.sudo() if rule.source_operating_unit_id else False
        unit_domain = []
        if src_ou:
            if src_ou.manager_id:
                unit_domain = [
                    '|', '|',
                    ('operating_unit_id', '=', src_ou.id),
                    ('employee_id.default_operating_unit_id', '=', src_ou.id),
                    ('employee_id', '=', src_ou.manager_id.id),
                ]
            else:
                unit_domain = [
                    '|',
                    ('operating_unit_id', '=', src_ou.id),
                    ('employee_id.default_operating_unit_id', '=', src_ou.id),
                ]

        # When source OU is empty on a multi-unit rule, prefer the target employee's own manager or parent unit
        emp_sudo = self.sudo().employee_id
        ou_sudo = self.sudo().operating_unit_id
        preferred_emps = [
            e for e in (
                self.sudo().manager_id,
                emp_sudo.parent_id if emp_sudo else False,
                emp_sudo.coach_id if emp_sudo else False,
                getattr(emp_sudo, 'planning_parent_id', False) if emp_sudo else False,
                ou_sudo.parent_unit.manager_id if (ou_sudo and 'parent_unit' in ou_sudo._fields and ou_sudo.parent_unit) else False,
            ) if e
        ]
        preferred_emp_ids = list({e.id for e in preferred_emps})
        preferred_ou_ids = []
        if ou_sudo and 'parent_unit' in ou_sudo._fields and ou_sudo.parent_unit:
            preferred_ou_ids.append(ou_sudo.parent_unit.id)
        if preferred_emp_ids:
            preferred_ou_ids.extend(OU.search([('manager_id', 'in', preferred_emp_ids)]).ids)
        preferred_ou_ids = list(set(preferred_ou_ids))

        src_t2 = T2App.browse()
        src_corp = CorpApp.browse()

        if rule.source_tier in ('auto', 'tier2'):
            t2_base = [('id', '!=', self.id)] + base_domain
            if not src_ou and (preferred_emp_ids or preferred_ou_ids):
                rel_clauses = []
                if preferred_emp_ids:
                    rel_clauses.append(('employee_id', 'in', preferred_emp_ids))
                if preferred_ou_ids:
                    rel_clauses.append(('operating_unit_id', 'in', preferred_ou_ids))
                    rel_clauses.append(('employee_id.default_operating_unit_id', 'in', preferred_ou_ids))
                rel_domain = (['|'] * (len(rel_clauses) - 1)) + rel_clauses
                src_t2 = T2App.search(t2_base + rel_domain + job_domain, order='employee_score desc, id desc', limit=1)
                if not src_t2 and job_domain:
                    src_t2 = T2App.search(t2_base + job_domain, order='employee_score desc, id desc', limit=1)
            else:
                src_t2 = T2App.search(t2_base + unit_domain + job_domain, order='employee_score desc, id desc', limit=1)

        if not src_t2 and rule.source_tier in ('auto', 'tier1', 'tier2'):
            if not src_ou and preferred_emp_ids:
                src_corp = CorpApp.search(
                    base_domain + [('employee_id', 'in', preferred_emp_ids)] + job_domain,
                    order='employee_score desc, id desc',
                    limit=1,
                )
            if not src_corp:
                src_corp = CorpApp.search(base_domain + unit_domain + job_domain, order='employee_score desc, id desc', limit=1)
            if not src_corp and unit_domain and job_domain:
                src_corp = CorpApp.search(base_domain + job_domain, order='employee_score desc, id desc', limit=1)

        return src_t2, src_corp

    @api.depends(
        'operating_unit_id',
        'job_id',
        'manager_id',
        'state',
        'employee_id',
        'employee_id.job_id',
        'employee_id.default_operating_unit_id',
        'fiscal_year_id',
        'appraisal_period_id',
        'source_t2_appraisal_id.employee_score',
        'source_corp_appraisal_id.employee_score',
    )
    def _compute_source_allocation_score(self):
        Allocation = self.env['performance.t2.score.allocation'].sudo()
        for rec in self:
            emp_sudo = rec.sudo().employee_id
            ou = rec.operating_unit_id or (emp_sudo.default_operating_unit_id if emp_sudo else False)
            job = rec.job_id or (emp_sudo.job_id if emp_sudo else False)
            rule = Allocation.find_matching_rule(
                job_id=job.id if job else False,
                operating_unit_id=ou.id if ou else False,
            )
            rec.t2_allocation_id = rule.id if rule else False
            if rule:
                src_t2, src_corp = rec._find_source_appraisal_for_rule(rule)
                rec.source_t2_appraisal_id = src_t2.id if src_t2 else False
                rec.source_corp_appraisal_id = src_corp.id if src_corp else False
                if src_t2:
                    rec.source_score = src_t2.employee_score or 0.0
                elif src_corp:
                    rec.source_score = src_corp.employee_score or 0.0
                else:
                    rec.source_score = 0.0
            else:
                rec.source_t2_appraisal_id = False
                rec.source_corp_appraisal_id = False
                rec.source_score = 0.0

    @api.depends(
        'employee_score',
        'source_score',
        't2_allocation_id',
        't2_allocation_id.source_weight',
        't2_allocation_id.own_weight',
        't2_allocation_id.active',
    )
    def _compute_average_score(self):
        skip_closed = self.env.context.get('skip_closed_fy_allocation_recompute')
        today = fields.Date.context_today(self) if skip_closed else False
        for rec in self:
            if skip_closed:
                fy = rec.fiscal_year_id
                is_open_fy = bool(
                    fy and fy.active and fy.date_start and fy.date_end
                    and fy.date_start <= today <= fy.date_end
                )
                if not is_open_fy:
                    rec.average_score = rec.average_score
                    continue
            rule = rec.t2_allocation_id
            if rule and rule.active and rec.source_score:
                src_pct = (rule.source_weight or 0.0) / 100.0
                own_pct = (rule.own_weight or 0.0) / 100.0
                rec.average_score = round((src_pct * rec.source_score) + (own_pct * (rec.employee_score or 0.0)), 2)
            else:
                rec.average_score = rec.employee_score or 0.0

    @api.depends('employee_score', 'average_score', 'source_score', 't2_allocation_id')
    def _compute_performance_rating(self):
        for rec in self:
            score_to_rank = rec.average_score if (rec.t2_allocation_id and rec.source_score and rec.average_score) else rec.employee_score
            if score_to_rank:
                lookup_score = max(0.0, min(100.0, score_to_rank))
                ranking = self.env['pms.ranking'].search([
                    ('score_from', '<=', lookup_score),
                    ('score_to', '>=', lookup_score),
                ], limit=1)
                if not ranking:
                    ranking = self.env['pms.ranking'].search([
                        ('score_from', '<=', lookup_score),
                    ], order='score_from desc', limit=1)
                if not ranking:
                    ranking = self.env['pms.ranking'].search([], order='score_from asc', limit=1)

                if ranking:
                    rec.performance_rating = dict(
                        ranking._fields['ranking'].selection
                    ).get(ranking.ranking, ranking.ranking)
                else:
                    rec.performance_rating = False
            else:
                rec.performance_rating = False

    @api.constrains('accept_by')
    def _check_accept_by(self):
        today = fields.Date.context_today(self)
        for rec in self:
            if rec.accept_by and rec.accept_by < today:
                raise ValidationError("Acceptance deadline ('Accept By') cannot be earlier than the current date.")

    @api.onchange('accept_by')
    def _onchange_accept_by(self):
        if self.accept_by and self.accept_by < fields.Date.context_today(self):
            return {
                'warning': {
                    'title': 'Invalid Acceptance Deadline',
                    'message': "Acceptance deadline ('Accept By') cannot be earlier than the current date.",
                }
            }

    def action_populate_score(self):
        for rec in self:
            if not (rec.is_current_manager or rec.is_planning_role or rec.is_admin_role or self.env.is_admin()):
                raise UserError('Employees and HR roles are not permitted to populate Tier 2 appraisal scores.')
            
            invalid_lines = rec.line_ids.filtered(lambda l: l.appraised == 'yes' and (l.uploaded_value or 0.0) == 0.0)
            if invalid_lines:
                measure_names = ", ".join(invalid_lines.mapped(lambda l: l.measure_id.name or 'KPI Measure'))
                raise UserError(
                    f"Uploaded value cannot be 0 or missing for appraised measures before calculating scores.\n"
                    f"Please enter valid uploaded values for:\n- {measure_names}"
                )
            
            invalid_percent_lines = rec.line_ids.filtered(
                lambda l: (l.appraisal_type or '').lower() in ('percent', 'percentage') and (l.uploaded_value or 0.0) > 100.0
            )
            if invalid_percent_lines:
                measure_names = ", ".join(invalid_percent_lines.mapped(lambda l: f"{l.measure_id.name or 'KPI Measure'} ({l.uploaded_value}%)"))
                raise UserError(
                    f"Uploaded value for percentage-based measures cannot exceed 100%.\n"
                    f"Please correct the following measures:\n- {measure_names}"
                )

            period_type = detect_period_type(
                period_rec=rec.appraisal_period_id or (rec.scorecard_id.appraisal_period_id if rec.scorecard_id else False),
                start_date=rec.start_date,
                end_date=rec.end_date,
                fiscal_year=rec.fiscal_year_id,
            )

            for line in rec.line_ids:
                # Sync target from parent scorecard line
                scorecard = rec.scorecard_id
                if not scorecard and rec.employee_id:
                    scorecard = self.env['t2.scorecard'].search([
                        ('employee_id', '=', rec.employee_id.id),
                        ('fiscal_year_id', '=', rec.fiscal_year_id.id),
                    ], limit=1)

                if scorecard and line.measure_id:
                    sc_line = scorecard.line_ids.filtered(
                        lambda sl: sl.measure_id == line.measure_id
                    )[:1]
                    if sc_line:
                        line.target = get_target_for_period(sc_line, period_type)

                if line.appraised == 'no':
                    line.weight = 0.0
                    line.accomplishment_percent = 0.0
                    line.appraised_score = 0.0
                    line.maximum_score = 0.0
                    line.appraisal_rating = False
                else:
                    if not line.planned_weight and line.weight:
                        line.planned_weight = line.weight
                    line.weight = line.planned_weight or line.weight or 0.0
                    weight = line.weight or 0.0
                    max_score = line.measure_max_score if (line.measure_max_score or 0.0) > 0.0 else weight
                    line.maximum_score = max_score
                    accomplished, score = calculate_appraisal_accomplishment(
                        line.target, line.uploaded_value, weight, line.appraisal_type, max_score=max_score
                    )

                    line.accomplishment_percent = accomplished
                    line.appraised_score = score

                    lookup_score = max(0.0, min(100.0, accomplished))
                    ranking = self.env['pms.ranking'].search([
                        ('score_from', '<=', lookup_score),
                        ('score_to', '>=', lookup_score),
                    ], limit=1)
                    if not ranking:
                        ranking = self.env['pms.ranking'].search([
                            ('score_from', '<=', lookup_score),
                        ], order='score_from desc', limit=1)
                    if not ranking:
                        ranking = self.env['pms.ranking'].search([], order='score_from asc', limit=1)

                    if ranking:
                        line.appraisal_rating = dict(ranking._fields['ranking'].selection).get(ranking.ranking, ranking.ranking)
                    else:
                        line.appraisal_rating = False

            rec._compute_employee_score()
            rec._compute_source_allocation_score()
            rec._compute_average_score()
            rec._compute_performance_rating()
            if rec.fiscal_year_id and rec.appraisal_period_id:
                dependents = self.sudo().search([
                    ('id', '!=', rec.id),
                    ('fiscal_year_id', '=', rec.fiscal_year_id.id),
                    ('appraisal_period_id', '=', rec.appraisal_period_id.id),
                ])
                if dependents:
                    dependents._compute_source_allocation_score()
                    dependents._compute_average_score()
                    dependents._compute_performance_rating()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': 'Scores Populated',
                'message': 'Appraisal scores and ratings have been successfully calculated.',
                'type': 'success',
                'sticky': False,
            }
        }

    def action_notify(self):
        today = fields.Date.context_today(self)
        for rec in self:
            if rec.state == 'rejected':
                if not rec.manager_rejection_reply or not rec.manager_rejection_reply.strip():
                    return {
                        'name': 'Reply to Employee Rejection Reason',
                        'type': 'ir.actions.act_window',
                        'res_model': 'performance.rejection.reply.wizard',
                        'view_mode': 'form',
                        'target': 'new',
                        'context': {
                            'default_res_model': rec._name,
                            'default_res_id': rec.id,
                            'default_action_type': 'notify',
                            'default_rejection_reason': rec.rejection_reason,
                        },
                    }
        for rec in self:
            if not (rec.is_current_manager or rec.is_planning_role or rec.is_hr_role or rec.is_admin_role or self.env.is_admin()):
                raise UserError('Only the Manager, Planning, or HR administrator can notify the employee.')
            if not rec.accept_by:
                raise UserError(f"Please provide an 'Accept By' deadline before notifying the employee for appraisal '{rec.name or rec.display_name}'.")
            if rec.accept_by < today:
                raise UserError(f"The 'Accept By' deadline cannot be earlier than the current date ({today}) for appraisal '{rec.name or rec.display_name}'.")
            
            invalid_lines = rec.line_ids.filtered(lambda l: l.appraised == 'yes' and (l.uploaded_value or 0.0) == 0.0)
            if invalid_lines:
                measure_names = ", ".join(invalid_lines.mapped(lambda l: l.measure_id.name or 'KPI Measure'))
                raise UserError(
                    f"Tier 2 Appraisal cannot be notified because some appraised measures have 0 or missing uploaded values.\n"
                    f"Please provide valid uploaded values for:\n- {measure_names}"
                )
            
            invalid_percent_lines = rec.line_ids.filtered(
                lambda l: (l.appraisal_type or '').lower() in ('percent', 'percentage') and (l.uploaded_value or 0.0) > 100.0
            )
            if invalid_percent_lines:
                measure_names = ", ".join(invalid_percent_lines.mapped(lambda l: f"{l.measure_id.name or 'KPI Measure'} ({l.uploaded_value}%)"))
                raise UserError(
                    f"Tier 2 Appraisal cannot be notified because some percentage-based measures exceed 100%:\n- {measure_names}"
                )
            
            rec.write({'state': 'notified'})
            emp = rec.employee_id
            emp_user = emp.user_id if emp else False
            emp_partner = emp_user.partner_id if emp_user else False
            partner_ids = [emp_partner.id] if emp_partner else []

            period_name = rec.appraisal_period_id.name if rec.appraisal_period_id else ''
            fy_name = rec.fiscal_year_id.name if rec.fiscal_year_id else ''
            accept_by_str = str(rec.accept_by) if rec.accept_by else 'N/A'
            manager_name = (rec.manager_id.name if rec.manager_id else (self.env.user.name or 'Manager / Planning'))
            emp_name = emp.name if emp else (rec.operating_unit_id.name or 'Work Unit Manager')
            score = rec.employee_score or 0.0
            rating = rec.performance_rating or 'Not Rated'
            doc_name = rec.name or f"Tier 2 Appraisal - {emp_name}"

            details = [
                ("Document Name", f"<strong>{doc_name}</strong>"),
                ("Work Unit / Employee", f"<strong>{emp_name}</strong>"),
                ("Operating Unit", rec.operating_unit_id.name if rec.operating_unit_id else "N/A"),
                ("Manager / Planning", manager_name),
                ("Appraisal Period", f"{period_name} ({fy_name})"),
                ("Overall Evaluated Score", f'<span style="font-size: 14px; font-weight: bold; color: #541718;">{score:.2f}%</span>'),
                ("Performance Rating", f'<span style="font-weight: bold; color: #2b6cb0;">{rating}</span>'),
                ("Accept By Deadline", f'<span style="color: #c53030; font-weight: bold;">{accept_by_str}</span>'),
                ("Manager Response to Rejection", f'<span style="color: #2b6cb0; font-weight: bold;">{rec.manager_rejection_reply}</span>'),
                ("Current Status", '<span style="background-color: #feebc8; color: #7b341e; padding: 2px 8px; border-radius: 4px; font-weight: bold; font-size: 11px;">NOTIFIED</span>'),
            ]

            send_performance_notification(
                record=rec,
                title="🏆 Tier 2 Appraisal Notified: Review & Accept Score",
                badge_text="NOTIFIED",
                badge_bg="#c17540",
                border_color="#c17540",
                intro_text=f"Manager / Planning <strong>{manager_name}</strong> has evaluated and notified the <strong>Tier 2 Appraisal</strong> for <strong>{emp_name}</strong> for period <strong>{period_name}</strong> ({fy_name}) with an overall score of <strong>{score:.2f}% ({rating})</strong>. Please review and accept or reject before the deadline.",
                details=details,
                action_btn_text="🎯 Review & Accept Tier 2 Appraisal",
                action_btn_color="#541718",
                footer_note=f"Notified to <b>{emp_name}</b> for evaluation review and acceptance before <b>{accept_by_str}</b>.",
                recipient_partner_ids=partner_ids,
                activity_user_id=emp_user.id if emp_user else False,
                activity_summary=f"Review Tier 2 Appraisal ({score:.2f}%, {rating}) - Deadline: {accept_by_str}",
                activity_deadline=rec.accept_by,
            )

    def action_accept(self):
        for rec in self:
            if not (rec.is_current_employee or self.env.is_admin()):
                raise UserError('Only the assigned employee can accept this Tier 2 Appraisal.')
            rec.sudo().write({'state': 'accepted'})
            
            manager = (
                rec.manager_id
                or (rec.operating_unit_id.parent_unit.manager_id if rec.operating_unit_id and rec.operating_unit_id.parent_unit else False)
                or getattr(rec.employee_id, 'planning_parent_id', False)
                or rec.employee_id.parent_id
                or rec.employee_id.coach_id
            )
            mgr_user = manager.user_id if manager else False
            mgr_partner = mgr_user.partner_id if mgr_user else False
            partner_ids = [mgr_partner.id] if mgr_partner else []

            period_name = rec.appraisal_period_id.name if rec.appraisal_period_id else ''
            fy_name = rec.fiscal_year_id.name if rec.fiscal_year_id else ''
            emp_name = rec.employee_id.name if rec.employee_id else (rec.operating_unit_id.name or 'Work Unit Manager')
            manager_name = manager.name if manager else 'Manager / Planning'
            score = rec.employee_score or 0.0
            rating = rec.performance_rating or 'Not Rated'
            doc_name = rec.name or f"Tier 2 Appraisal - {emp_name}"

            try:
                rec.activity_feedback(['mail.mail_activity_data_todo'], feedback="Tier 2 Appraisal accepted by employee.")
            except Exception:
                pass

            details = [
                ("Document Name", f"<strong>{doc_name}</strong>"),
                ("Work Unit / Employee", f"<strong>{emp_name}</strong>"),
                ("Operating Unit", rec.operating_unit_id.name if rec.operating_unit_id else "N/A"),
                ("Appraisal Period", f"{period_name} ({fy_name})"),
                ("Accepted Score", f'<span style="font-weight: bold; color: #166534; font-size: 14px;">{score:.2f}%</span>'),
                ("Performance Rating", f'<span style="font-weight: bold; color: #2b6cb0;">{rating}</span>'),
                ("Current Status", '<span style="background-color: #dcfce7; color: #166534; padding: 2px 8px; border-radius: 4px; font-weight: bold; font-size: 11px;">ACCEPTED</span>'),
            ]

            send_performance_notification(
                record=rec,
                title="🎉 Tier 2 Appraisal Accepted",
                badge_text="ACCEPTED",
                badge_bg="#28a745",
                border_color="#28a745",
                intro_text=f"<strong>{emp_name}</strong> has reviewed and <strong>ACCEPTED</strong> the evaluated Tier 2 Appraisal (Score: <strong>{score:.2f}%</strong>, Rating: <strong>{rating}</strong>) for period <strong>{period_name}</strong> ({fy_name}).",
                details=details,
                action_btn_text="🎯 Open & Confirm Tier 2 Appraisal",
                action_btn_color="#166534",
                footer_note=f"Manager / Planning <b>{manager_name}</b>, please confirm this Tier 2 appraisal to finalize.",
                recipient_partner_ids=partner_ids,
                activity_user_id=mgr_user.id if mgr_user else False,
                activity_summary=f"Tier 2 Appraisal Accepted by {emp_name} ({score:.2f}%) - Action: Confirm",
            )

    def action_auto_accept(self):
        """Automatically accept appraisals whose deadline has passed without employee response."""
        for rec in self:
            if rec.state != 'notified':
                continue
            rec.sudo().write({
                'state': 'auto_accepted',
            })
            try:
                rec.activity_feedback(['mail.mail_activity_data_todo'], feedback="Tier 2 Appraisal automatically accepted by system.")
            except Exception:
                pass

            period_name = rec.appraisal_period_id.name if rec.appraisal_period_id else ''
            fy_name = rec.fiscal_year_id.name if rec.fiscal_year_id else ''
            emp_name = rec.employee_id.name if rec.employee_id else (rec.operating_unit_id.name or 'Work Unit Manager')
            doc_name = rec.name or f"Tier 2 Appraisal - {emp_name}"
            deadline_str = str(rec.accept_by) if rec.accept_by else 'N/A'
            score = rec.final_score or 0.0
            rating = rec.performance_rating or 'N/A'

            details = [
                ("Document Name", f"<strong>{doc_name}</strong>"),
                ("Work Unit / Employee", f"<strong>{emp_name}</strong>"),
                ("Operating Unit", rec.operating_unit_id.name if rec.operating_unit_id else "N/A"),
                ("Appraisal Period", f"{period_name} ({fy_name})"),
                ("Evaluated Score", f'<span style="font-weight: bold; color: #6d28d9; font-size: 14px;">{score:.2f}%</span>'),
                ("Performance Rating", f'<span style="font-weight: bold; color: #2b6cb0;">{rating}</span>'),
                ("Acceptance Deadline", deadline_str),
                ("Current Status", '<span style="background-color: #ede9fe; color: #5b21b6; padding: 2px 8px; border-radius: 4px; font-weight: bold; font-size: 11px;">AUTO-ACCEPTED</span>'),
            ]

            send_performance_notification(
                record=rec,
                title="⚡ Tier 2 Appraisal Automatically Accepted",
                badge_text="AUTO-ACCEPTED",
                badge_bg="#6d28d9",
                border_color="#6d28d9",
                intro_text=f"The Tier 2 Appraisal for <strong>{emp_name}</strong> ({score:.2f}%, {rating}) has been <strong>AUTOMATICALLY ACCEPTED</strong> by the system because the deadline (<strong>{deadline_str}</strong>) passed without employee review.",
                details=details,
                action_btn_text="🎯 View Auto-Accepted Appraisal",
                action_btn_color="#5b21b6",
                footer_note="Appraisal accepted automatically by system policy.",
            )

    def action_reject(self):
        for rec in self:
            if not (rec.is_current_employee or self.env.is_admin()):
                raise UserError('Only the assigned employee can reject this Tier 2 Appraisal.')
        return {
            'name': 'Reject Appraisal',
            'type': 'ir.actions.act_window',
            'res_model': 'performance.rejection.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_res_model': self._name,
                'default_res_id': self.id,
            },
        }

    def action_confirm(self):
        for rec in self:
            if not (rec.is_current_manager or rec.is_planning_role or rec.is_admin_role or self.env.is_admin()):
                raise UserError('Only the Manager or Planning administrator can confirm this Tier 2 Appraisal.')
            
            invalid_lines = rec.line_ids.filtered(lambda l: l.appraised == 'yes' and (l.uploaded_value or 0.0) == 0.0)
            if invalid_lines:
                measure_names = ", ".join(invalid_lines.mapped(lambda l: l.measure_id.name or 'KPI Measure'))
                raise UserError(
                    f"Tier 2 Appraisal cannot be confirmed because some appraised measures have 0 or missing uploaded values:\n- {measure_names}"
                )
            
            invalid_percent_lines = rec.line_ids.filtered(
                lambda l: (l.appraisal_type or '').lower() in ('percent', 'percentage') and (l.uploaded_value or 0.0) > 100.0
            )
            if invalid_percent_lines:
                measure_names = ", ".join(invalid_percent_lines.mapped(lambda l: f"{l.measure_id.name or 'KPI Measure'} ({l.uploaded_value}%)"))
                raise UserError(
                    f"Tier 2 Appraisal cannot be confirmed because some percentage-based measures exceed 100%:\n- {measure_names}"
                )
            
            rec.write({'state': 'confirmed'})
            
            emp = rec.employee_id
            emp_user = emp.user_id if emp else False
            emp_partner = emp_user.partner_id if emp_user else False
            partner_ids = [emp_partner.id] if emp_partner else []

            period_name = rec.appraisal_period_id.name if rec.appraisal_period_id else ''
            fy_name = rec.fiscal_year_id.name if rec.fiscal_year_id else ''
            emp_name = emp.name if emp else (rec.operating_unit_id.name or 'Work Unit Manager')
            manager_name = self.env.user.name or 'Manager / Planning'
            score = rec.employee_score or 0.0
            rating = rec.performance_rating or 'Not Rated'
            doc_name = rec.name or f"Tier 2 Appraisal - {emp_name}"

            try:
                rec.activity_feedback(['mail.mail_activity_data_todo'], feedback="Tier 2 Appraisal confirmed.")
            except Exception:
                pass

            details = [
                ("Document Name", f"<strong>{doc_name}</strong>"),
                ("Work Unit / Employee", f"<strong>{emp_name}</strong>"),
                ("Operating Unit", rec.operating_unit_id.name if rec.operating_unit_id else "N/A"),
                ("Manager / Planning", manager_name),
                ("Appraisal Period", f"{period_name} ({fy_name})"),
                ("Final Confirmed Score", f'<span style="font-weight: bold; color: #425727; font-size: 14px;">{score:.2f}%</span>'),
                ("Final Performance Rating", f'<span style="font-weight: bold; color: #2b6cb0;">{rating}</span>'),
                ("Current Status", '<span style="background-color: #dbeafe; color: #1e40af; padding: 2px 8px; border-radius: 4px; font-weight: bold; font-size: 11px;">CONFIRMED</span>'),
            ]

            send_performance_notification(
                record=rec,
                title="🔒 Tier 2 Appraisal Confirmed & Finalized",
                badge_text="CONFIRMED",
                badge_bg="#425727",
                border_color="#425727",
                intro_text=f"Manager / Planning <strong>{manager_name}</strong> has <strong>CONFIRMED &amp; FINALIZED</strong> the Tier 2 Appraisal for <strong>{emp_name}</strong> for period <strong>{period_name}</strong> ({fy_name}). Final Score: <strong>{score:.2f}%</strong> | Rating: <strong>{rating}</strong>.",
                details=details,
                action_btn_text="🎯 View Confirmed Tier 2 Appraisal",
                action_btn_color="#425727",
                footer_note="Tier 2 Appraisal evaluation concluded and recorded.",
                recipient_partner_ids=partner_ids,
            )

    def action_reset_draft(self):
        for rec in self:
            if rec.state == 'rejected':
                if not rec.manager_rejection_reply or not rec.manager_rejection_reply.strip():
                    return {
                        'name': 'Reply to Employee Rejection Reason',
                        'type': 'ir.actions.act_window',
                        'res_model': 'performance.rejection.reply.wizard',
                        'view_mode': 'form',
                        'target': 'new',
                        'context': {
                            'default_res_model': rec._name,
                            'default_res_id': rec.id,
                            'default_action_type': 'reset_draft',
                            'default_rejection_reason': rec.rejection_reason,
                        },
                    }
        for rec in self:
            if rec.is_current_employee and not (rec.is_current_manager or rec.is_planning_role or rec.is_admin_role or self.env.is_admin()):
                raise UserError('Employees are not permitted to reset appraisals to draft.')
            if rec.state in ('accepted', 'auto_accepted'):
                if not (rec.is_planning_role or rec.is_admin_role or self.env.is_admin()):
                    raise UserError('Once accepted, only the Planning administrator can reset this Tier 2 Appraisal to draft.')
            elif not (rec.is_current_manager or rec.is_planning_role or rec.is_admin_role or self.env.is_admin()):
                raise UserError('Only the Manager or Planning administrator can reset this Tier 2 Appraisal to draft.')
            rec.write({'state': 'draft'})
            rec.message_post(body='Tier 2 Appraisal has been reset to draft.')

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        if not self.env.context.get('recomputing_t2_allocations'):
            self.env['performance.t2.score.allocation'].sudo()._recompute_t2_appraisals_for_sources(
                records, exclude_t2=True
            )
        return records

    def write(self, vals):
        user = self.env.user
        is_planning_or_admin = (
            user.has_group('performance_management.group_performance_planning')
            or user.has_group('performance_management.group_performance_admin')
            or self.env.is_admin()
        )
        for rec in self:
            if rec.state == 'rejected' and vals.get('state') in ('notified', 'draft'):
                reply = vals.get('manager_rejection_reply') or rec.manager_rejection_reply
                if not reply or not str(reply).strip():
                    raise UserError("You must provide a reply/response to the employee's rejection reason before re-notifying or resetting to draft.")
            if not self.env.su and ({'employee_id', 'manager_id'} & set(vals.keys())):
                if not is_planning_or_admin:
                    raise UserError('Only the Planning role or Administrator can change the Employee or Manager on a Tier 2 Appraisal.')
            if not self.env.su and rec.is_current_employee and not (rec.is_current_manager or is_planning_or_admin):
                allowed_fields = {'state', 'rejection_reason', 'manager_rejection_reply'}
                if not set(vals.keys()).issubset(allowed_fields):
                    raise UserError('Employees are not permitted to edit appraisals.')
            if not self.env.su and rec.state in ('accepted', 'auto_accepted'):
                allowed_fields = {
                    'state', 'rejection_reason', 'manager_rejection_reply',
                    't2_allocation_id', 'source_t2_appraisal_id', 'source_corp_appraisal_id',
                    'source_score', 'average_score', 'performance_rating',
                }
                if is_planning_or_admin:
                    allowed_fields |= {'employee_id', 'manager_id', 'job_id', 'operating_unit_id', 'department_id', 'fiscal_year_id', 'appraisal_period_id'}
                if not set(vals.keys()).issubset(allowed_fields):
                    raise UserError(
                        'This Tier 2 Appraisal is %s and can no longer be edited.'
                        % dict(rec._fields['state'].selection).get(rec.state, rec.state)
                    )
        res = super().write(vals)
        if 'employee_id' in vals and 'job_id' not in vals:
            for rec in self:
                emp_sudo = rec.sudo().employee_id
                if emp_sudo and emp_sudo.job_id:
                    super(T2Appraisal, rec.sudo()).write({'job_id': emp_sudo.job_id.id})
        recompute_triggers = {'employee_score', 'state', 'employee_id', 'job_id', 'operating_unit_id', 'fiscal_year_id', 'appraisal_period_id', 'line_ids'}
        if not self.env.context.get('recomputing_t2_allocations') and (recompute_triggers & set(vals.keys())):
            self.env['performance.t2.score.allocation'].sudo()._recompute_t2_appraisals_for_sources(
                self, exclude_t2=True
            )
        return res


class T2AppraisalLine(models.Model):
    _name = 't2.appraisal.line'
    _description = 'Tier 2 Performance Appraisal Detail'
    _order = 'sequence, id'

    sequence = fields.Integer(default=10)
    appraisal_id = fields.Many2one(
        't2.appraisal',
        string='Tier 2 Appraisal',
        required=True,
        ondelete='cascade',
    )
    state = fields.Selection(
        related='appraisal_id.state',
        string='Status',
        readonly=True,
        store=True,
    )
    perspective_id = fields.Many2one(
        'performance.perspective',
        string='Perspective',
        readonly=True,
    )
    perspective_name = fields.Char(
        related='perspective_id.name',
        store=True,
        readonly=True,
    )
    objective_id = fields.Many2one(
        'performance.objective',
        string='Objective',
        readonly=True,
        ondelete='restrict',
    )
    measure_id = fields.Many2one(
        'performance.measure',
        string='Measurements',
        readonly=True,
        ondelete='restrict',
    )
    planned_weight = fields.Float(
        string='Planned Weight (%)',
        readonly=True,
    )
    weight = fields.Float(
        string='Weight (%)',
        compute='_compute_weight',
        store=True,
        readonly=False,
    )

    @api.depends('planned_weight', 'appraised', 'appraisal_id.scorecard_id', 'measure_id')
    def _compute_weight(self):
        for line in self:
            if not line.planned_weight:
                scorecard = line.appraisal_id.scorecard_id if line.appraisal_id else False
                if not scorecard and line.appraisal_id and line.appraisal_id.employee_id:
                    scorecard = self.env['t2.scorecard'].search([
                        ('employee_id', '=', line.appraisal_id.employee_id.id),
                        ('fiscal_year_id', '=', line.appraisal_id.fiscal_year_id.id),
                    ], limit=1)
                if scorecard and line.measure_id:
                    sc_line = scorecard.line_ids.filtered(lambda sl: sl.measure_id == line.measure_id)[:1]
                    if sc_line:
                        line.planned_weight = sc_line.weight
                if not line.planned_weight and line.weight:
                    line.planned_weight = line.weight

            if line.appraised == 'yes':
                line.weight = line.planned_weight or 0.0
            else:
                line.weight = 0.0

    target = fields.Float(
        string='Target',
        compute='_compute_target',
        store=True,
        readonly=False,
    )

    @api.depends('appraisal_id.scorecard_id', 'appraisal_id.appraisal_period_id', 'appraisal_id.start_date', 'appraisal_id.end_date', 'measure_id')
    def _compute_target(self):
        for line in self:
            appraisal = line.appraisal_id
            scorecard = appraisal.scorecard_id if appraisal else False
            if not scorecard and appraisal and appraisal.employee_id:
                scorecard = self.env['t2.scorecard'].search([
                    ('employee_id', '=', appraisal.employee_id.id),
                    ('fiscal_year_id', '=', appraisal.fiscal_year_id.id),
                ], limit=1)

            if scorecard and line.measure_id:
                sc_line = scorecard.line_ids.filtered(lambda sl: sl.measure_id == line.measure_id)[:1]
                if sc_line:
                    period_type = detect_period_type(
                        period_rec=appraisal.appraisal_period_id or scorecard.appraisal_period_id,
                        start_date=appraisal.start_date if appraisal else False,
                        end_date=appraisal.end_date if appraisal else False,
                        fiscal_year=appraisal.fiscal_year_id if appraisal else False,
                    )
                    line.target = get_target_for_period(sc_line, period_type)
                else:
                    line.target = line.target or 0.0
            else:
                line.target = line.target or 0.0

    appraisal_type = fields.Selection([
        ('number', 'Number'),
        ('percent', 'Percent'),
        ('expense', 'Expense'),
        ('hours', 'Hours'),
        ('days', 'Days'),
        ('text', 'Text'),
    ], compute='_compute_measure_snapshot', store=True, readonly=True, string='Appraisal Type')
    measure_max_score = fields.Float(
        string='Measure Max Score',
        compute='_compute_measure_snapshot',
        store=True,
        readonly=True,
        digits=(16, 2),
    )

    @api.depends('measure_id')
    def _compute_measure_snapshot(self):
        open_fy_ids = set(self.env['performance.fiscal.year']._get_open_fiscal_year_ids())
        for line in self:
            app = line.appraisal_id
            is_open_draft = bool(
                not app
                or (app.state == 'draft' and (not app.fiscal_year_id or app.fiscal_year_id.id in open_fy_ids))
            )
            m = line.measure_id.sudo()
            if not is_open_draft and line.appraisal_type:
                line.appraisal_type = line.appraisal_type
            elif m:
                line.appraisal_type = m.target_type or 'number'
            else:
                line.appraisal_type = False

            if not is_open_draft and line.maximum_score:
                base_w = line.weight or line.planned_weight or 0.0
                line.measure_max_score = line.maximum_score if round(line.maximum_score, 2) != round(base_w, 2) else 0.0
            elif m:
                line.measure_max_score = m.max_score or 0.0
            else:
                line.measure_max_score = 0.0
    appraisal_criteria = fields.Char(string='Appraisal Criteria')
    uploaded_value = fields.Float(string='Uploaded Value')

    @api.onchange('uploaded_value', 'appraisal_type')
    def _onchange_uploaded_value_percent(self):
        for line in self:
            app_type = (line.appraisal_type or '').lower()
            if app_type in ('percent', 'percentage') and (line.uploaded_value or 0.0) > 100.0:
                val = line.uploaded_value
                line.uploaded_value = 100.0
                return {
                    'warning': {
                        'title': 'Invalid Uploaded Value',
                        'message': f"Percentage-based measures cannot exceed 100%. The value has been adjusted from {val}% to 100%."
                    }
                }

    accomplishment_percent = fields.Float(
        string='% Accomplished',
        compute='_compute_scores',
        store=True,
        readonly=False,
    )
    appraised = fields.Selection([
        ('yes', 'Yes'),
        ('no', 'No'),
    ], string='Appraised', default='yes', required=True)

    appraised_score = fields.Float(
        string='Appraised Score',
        compute='_compute_scores',
        store=True,
        readonly=False,
    )
    appraisal_rating = fields.Char(
        string='Appraisal Rating',
        compute='_compute_scores',
        store=True,
        readonly=True,
    )
    maximum_score = fields.Float(
        string='Maximum Score',
        compute='_compute_scores',
        store=True,
        readonly=True,
    )
    recommendations = fields.Text(string='Recommendations')
    comments = fields.Text(string='Comments')

    @api.depends('uploaded_value', 'target', 'weight', 'planned_weight', 'appraised', 'appraisal_type', 'measure_max_score')
    def _compute_scores(self):
        for line in self:
            if line.appraised == 'yes':
                weight = line.weight or line.planned_weight or 0.0
                max_score = line.measure_max_score if (line.measure_max_score or 0.0) > 0.0 else weight
                line.maximum_score = max_score
                accomplished, score = calculate_appraisal_accomplishment(
                    line.target, line.uploaded_value, weight, line.appraisal_type, max_score=max_score
                )

                line.accomplishment_percent = accomplished
                line.appraised_score = score

                lookup_score = max(0.0, min(100.0, accomplished))
                ranking = self.env['pms.ranking'].search([
                    ('score_from', '<=', lookup_score),
                    ('score_to', '>=', lookup_score),
                ], limit=1)
                if not ranking:
                    ranking = self.env['pms.ranking'].search([
                        ('score_from', '<=', lookup_score),
                    ], order='score_from desc', limit=1)
                if not ranking:
                    ranking = self.env['pms.ranking'].search([], order='score_from asc', limit=1)

                if ranking:
                    line.appraisal_rating = dict(ranking._fields['ranking'].selection).get(ranking.ranking, ranking.ranking)
                else:
                    line.appraisal_rating = False
            else:
                line.accomplishment_percent = 0.0
                line.appraised_score = 0.0
                line.maximum_score = 0.0
                line.appraisal_rating = False

    def write(self, vals):
        if not self.env.su:
            for rec in self:
                app = rec.appraisal_id
                if app:
                    if app.is_current_employee and not (app.is_current_manager or app.is_planning_role or app.is_admin_role or self.env.is_admin()):
                        raise UserError('Employees are not permitted to edit appraisal lines.')
                    if 'uploaded_value' in vals and app.state != 'draft':
                        raise UserError('Uploaded Value can only be edited when the Appraisal is in Draft state.')
        return super().write(vals)
