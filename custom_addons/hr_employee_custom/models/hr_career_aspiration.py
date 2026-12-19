# -*- coding: utf-8 -*-
from markupsafe import Markup, escape
from odoo import api, fields, models, _, Command
from odoo.exceptions import ValidationError, UserError


class HrCareerAspiration(models.Model):
    """
    Employee Career Aspiration (FR-CAR-001, FR-CAR-003, FR-CAR-004).
    Captures the employee's declared career aspiration towards a specific target
    career path node, and automatically computes the full gap analysis against
    all eligibility requirements (Competency, PMS, Tenure, Qualification, Certification).
    """
    _name = 'hr.career.aspiration'
    _description = 'Employee Career Aspiration & Gap Analysis'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'hr.career.notification.mixin']
    _order = 'id desc'
    _rec_name = 'name'

    active = fields.Boolean(string='Active', default=True, tracking=True)
    name = fields.Char(string='Reference', readonly=True, copy=False)

    # --- Core fields ---
    employee_id = fields.Many2one(
        'hr.employee', string='Employee', required=True, tracking=True,
        default=lambda self: self.env.user.employee_id)
    current_job_id = fields.Many2one(
        'hr.job', string='Current Role', related='employee_id.job_id',
        store=True, readonly=True)
    current_department_id = fields.Many2one(
        'hr.department', string='Current Department', related='employee_id.department_id',
        store=True, readonly=True)
    current_grade_id = fields.Many2one(
        'employee.grade', string='Current Grade', compute='_compute_current_grade_id',
        store=True, readonly=True)

    target_job_id = fields.Many2one(
        'hr.job', string='Target Job Position', required=True, tracking=True,
        help='The specific role you are aspiring to reach.')
    target_department_id = fields.Many2one(
        'hr.department', string='Target Department', related='target_job_id.department_id',
        store=True, readonly=True)
    target_job_family = fields.Char(
        string='Target Directorate', compute='_compute_target_job_family',
        store=True, readonly=True)
    required_competency_ids = fields.One2many(
        'hr.career.aspiration.competency', 'aspiration_id',
        string='Required Competencies', readonly=True)
    is_path_matched = fields.Boolean(
        string='Path Matched',
        compute='_compute_is_path_matched',
        store=True,
        index=True,
        help="Indicates whether this aspiration aligns with an approved career path connecting the employee's current role to the target role."
    )

    career_interest_type = fields.Selection([
        ('promotion', 'Promotion (Leadership / Higher Grade)'),
        ('lateral', 'Lateral Move (Cross-Functional / Skill Expansion)'),
        ('specialist', 'Technical Specialist / Dual Career Track'),
    ], string='Aspiration Track', default='promotion', required=False, tracking=True)

    target_timeframe = fields.Selection([
        ('short', 'Short-Term (Within 1 Year)'),
        ('medium', 'Medium-Term (1 – 2 Years)'),
        ('long', 'Long-Term (3 – 5 Years)'),
    ], string='Target Time Horizon', default='medium', required=False, tracking=True,
    help='Expected timeframe to prepare for and achieve this career transition (BRD FR-CAR-003).')

    preferred_location = fields.Char(
        string='Preferred Work Location / District',
        help='Preferred geographical location, district, or work location (BRD FR-CAR-003).')
    state = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Submitted for Review'),
        ('manager_review', 'Manager Review'),
        ('approved', 'Approved / Active'),
        ('cancelled', 'Cancelled'),
        ('achieved', 'Achieved'),
        ('withdrawn', 'Withdrawn'),
    ], string='Status', default='draft', tracking=True)
    submission_date = fields.Date(string='Submission Date')
    manager_id = fields.Many2one(
        'hr.employee', string='Reviewing Manager',
        related='employee_id.parent_id', store=True, readonly=True)
    notes = fields.Text(string='Career Motivation & Goals', required=True)
    company_id = fields.Many2one('res.company', string='Company',
                                  default=lambda self: self.env.company)

    # --- Career Discussion Template (FR-CDP-004) ---
    career_discussion_date = fields.Date(string='Discussion Date')
    career_discussion_summary = fields.Text(string='Discussion Summary')

    # --- On Hold Tracking (Legacy - kept for data compatibility) ---
    hold_reason = fields.Text(string='Reason for Hold', tracking=True)
    hold_reason_category = fields.Selection([
        ('tenure', 'Tenure / Experience Requirement Not Met'),
        ('performance', 'Performance Improvement Needed (PMS)'),
        ('reorg', 'Organizational Restructuring / Department Readiness'),
        ('project', 'Priority Project Commitment in Current Role'),
        ('other', 'Other Reason'),
    ], string='Hold Category', tracking=True)
    hold_date = fields.Date(string='Date Placed on Hold', tracking=True)
    hold_by_user_id = fields.Many2one('res.users', string='Placed on Hold By', tracking=True)

    # --- Cancellation Tracking ---
    cancel_reason = fields.Selection([
        ('tenure', 'Tenure / Experience Requirement Not Met'),
        ('performance', 'Performance Improvement Needed (PMS)'),
        ('reorg', 'Organizational Restructuring / Department Readiness'),
        ('project', 'Priority Project Commitment in Current Role'),
        ('not_aligned', 'Career Goal No Longer Aligned with Organizational Needs'),
        ('other', 'Other Reason'),
    ], string='Cancellation Reason', tracking=True)
    cancel_justification = fields.Text(string='Cancellation Justification', tracking=True)
    cancel_date = fields.Date(string='Cancellation Date', tracking=True)
    cancel_by_user_id = fields.Many2one('res.users', string='Cancelled By', tracking=True)

    idp_count = fields.Integer(string='IDPs', compute='_compute_idp_count')

    # Computed fields to control form access
    is_owner = fields.Boolean(compute='_compute_is_owner', string='Is Owner')
    is_manager_user = fields.Boolean(compute='_compute_is_manager_user', string='Is Manager User')
    is_ppdd_user = fields.Boolean(compute='_compute_is_ppdd_user', string='Is PPDD User')

    @api.depends('employee_id')
    @api.depends_context('uid')
    def _compute_is_ppdd_user(self):
        is_ppdd = bool(
            self.env.is_superuser() or
            self.env.user._is_admin() or
            self.env.user.id in (1, 2) or
            self.env.user.has_group('hr_employee_custom.group_career_path_officer') or
            self.env.user.has_group('hr_employee_custom.group_career_path_admin') or
            self.env.user.has_group('base.group_system')
        )
        for rec in self:
            current_emp = self.env.user.employee_id
            is_self = bool(
                (rec.employee_id and rec.sudo().employee_id.user_id == self.env.user) or
                (rec.employee_id and current_emp and rec.employee_id.id == current_emp.id)
            )
            # An employee viewing their own aspiration can NEVER mark it achieved
            rec.is_ppdd_user = bool(is_ppdd and not is_self)

    @api.depends('employee_id')
    @api.depends_context('uid')
    def _compute_is_owner(self):
        for rec in self:
            current_emp = self.env.user.employee_id
            rec.is_owner = bool(
                (rec.employee_id and rec.sudo().employee_id.user_id == self.env.user) or
                (rec.employee_id and current_emp and rec.employee_id.id == current_emp.id) or
                (not rec.employee_id and not rec.id)
            )

    @api.depends('manager_id', 'employee_id')
    @api.depends_context('uid')
    def _compute_is_manager_user(self):
        is_admin = self.env.is_superuser() or self.env.user._is_admin() or self.env.user.id in (1, 2)
        is_hr = (
            self.env.user.has_group('hr_employee_custom.group_career_path_admin') or
            self.env.user.has_group('hr_employee_custom.group_career_path_officer') or
            self.env.user.has_group('hr.group_hr_manager')
        )
        for rec in self:
            current_emp = self.env.user.employee_id
            # An employee viewing or creating their own aspiration is ALWAYS self
            is_self = bool(
                (rec.employee_id and rec.sudo().employee_id.user_id == self.env.user) or
                (rec.employee_id and current_emp and rec.employee_id.id == current_emp.id) or
                (not rec.employee_id and not rec.id)
            )
            if is_self:
                # An employee can NEVER see or edit the career discussion on their own aspiration
                rec.is_manager_user = False
                continue

            mgr_emp = rec.sudo().manager_id or (rec.employee_id and rec.sudo().employee_id.parent_id)
            is_mgr = bool(mgr_emp and mgr_emp.user_id == self.env.user)
            is_coach = bool(rec.employee_id and rec.sudo().employee_id.coach_id and rec.sudo().employee_id.coach_id.user_id == self.env.user)
            is_dept_mgr = bool(rec.employee_id and rec.sudo().employee_id.department_id and rec.sudo().employee_id.department_id.manager_id and rec.sudo().employee_id.department_id.manager_id.user_id == self.env.user)
            is_line_mgr_group = self.env.user.has_group('hr_employee_custom.group_career_path_manager')

            rec.is_manager_user = bool(is_mgr or is_coach or is_dept_mgr or is_hr or is_admin or is_line_mgr_group)

    def _compute_idp_count(self):
        IDP = self.env['hr.career.idp'].sudo()
        for rec in self:
            if rec.id and isinstance(rec.id, int):
                rec.idp_count = IDP.search_count([('aspiration_id', '=', rec.id)])
            else:
                rec.idp_count = 0

    def action_view_idp(self):
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('hr_employee_custom.action_hr_career_idp')
        action['domain'] = [('aspiration_id', '=', self.id)]
        action['context'] = {'default_aspiration_id': self.id, 'default_employee_id': self.sudo().employee_id.id}
        return action

    # =========================================================================
    # GAP ANALYSIS ENGINE
    # Automatically pulls from competency_management and hr_employee_custom
    # to compute the full eligibility status of the employee for the target node.
    # =========================================================================

    # --- 1. Competency Gap Lines (computed from role mapping) ---
    # competency_gap_ids = fields.One2many(
    #     'hr.career.aspiration.competency.gap', 'aspiration_id',
    #     string='Competency Gap Analysis',
    #     help='Auto-computed comparison: Employee current skill vs. required skill for target role.')

    # --- 2. Tenure Check ---
    current_tenure_years = fields.Float(
        string='Current Experience (Years)', compute='_compute_tenure', store=True, aggregator='avg')
    required_tenure_years = fields.Float(
        string='Required Experience (Years)', compute='_compute_transition_requirements', store=True)
    tenure_gap = fields.Float(
        string='Experience Gap (Years)', compute='_compute_eligibility_flags', store=True)
    tenure_eligible = fields.Selection([
        ('yes', 'Yes'),
        ('no', 'No'),
    ], string='Experience Meets Requirement', compute='_compute_eligibility_flags', store=True)

    # --- 3. PMS Score Check ---
    latest_pms_score = fields.Float(
        string='Latest PMS Score', compute='_compute_pms_score', store=True, aggregator='avg',
        help='Fetched from the PMS module (hr_version).')
    required_pms_score = fields.Float(
        string='Required PMS', compute='_compute_transition_requirements', store=True)
    pms_eligible = fields.Selection([
        ('yes', 'Yes'),
        ('no', 'No'),
    ], string='PMS Meets Requirement', compute='_compute_eligibility_flags', store=True)

    # --- 4. Qualification & Certification Check ---
    required_qualification = fields.Char(
        string='Required Qualification', compute='_compute_transition_requirements', store=True)
    employee_qualification = fields.Char(
        string='Employee Qualification', compute='_compute_employee_profile', store=True)
    qualification_eligible = fields.Selection([
        ('yes', 'Meets'),
        ('no', 'Missing'),
        ('na', 'N/A (Not Required)'),
    ], string='Qualification Status', compute='_compute_eligibility_flags', store=True)

    # --- 5. Competency Summary ---
    # competency_gap_count = fields.Integer(
    #     string='Competency Gaps', compute='_compute_competency_summary', store=True)
    # competency_eligible = fields.Boolean(
    #     string='Competency Eligible', compute='_compute_competency_summary', store=True)
    # competency_match_percent = fields.Float(
    #     string='Competency Match (%)', compute='_compute_competency_summary', store=True)

    # --- 6. Overall Eligibility ---
    overall_eligible = fields.Selection([
        ('pending', 'Pending Evaluation'),
        ('eligible', 'Eligible'),
        ('not_eligible', 'Not Yet Eligible'),
        ('conditionally_eligible', 'Conditionally Eligible'),
    ], string='Overall Career Eligibility',
       compute='_compute_overall_eligibility', store=True, tracking=True)
    eligibility_summary = fields.Text(
        string='Eligibility Summary', compute='_compute_overall_eligibility', store=True)

    # =========================================================================
    # COMPUTE METHODS
    # =========================================================================

    @api.depends('employee_id')
    def _compute_current_grade_id(self):
        for rec in self:
            emp = rec.sudo().employee_id
            grade = False
            if emp:
                if hasattr(emp, 'job_grade') and emp.job_grade:
                    grade = emp.job_grade
                elif hasattr(emp, 'grade_id') and emp.grade_id:
                    if getattr(emp.grade_id, '_name', '') == 'employee.grade':
                        grade = emp.grade_id
                    else:
                        g_name = getattr(emp.grade_id, 'name', '') or getattr(emp.grade_id, 'display_name', '')
                        if g_name:
                            grade = self.env['employee.grade'].sudo().search([('grade_name', '=', g_name)], limit=1)
            rec.current_grade_id = grade

    @api.depends('target_job_id', 'target_department_id')
    def _compute_target_job_family(self):
        for rec in self:
            rec_sudo = rec.sudo()
            rec.target_job_family = (rec_sudo.target_department_id and rec_sudo.target_department_id.name) or (rec_sudo.target_job_id and rec_sudo.target_job_id.department_id and rec_sudo.target_job_id.department_id.name) or ''

    @api.depends('current_job_id', 'target_job_id', 'employee_id')
    def _compute_is_path_matched(self):
        Node = self.env['hr.career.path.node'].sudo()
        Path = self.env['hr.career.path'].sudo()
        for rec in self:
            rec_sudo = rec.sudo()
            c_job = rec_sudo.current_job_id or (rec_sudo.employee_id and (rec_sudo.employee_id.job_id or getattr(rec_sudo.employee_id, 'job_position', False)))
            t_job = rec_sudo.target_job_id
            if not c_job or not t_job:
                rec.is_path_matched = False
                continue

            # Check 1: Direct transition in any active career path node
            matched_node = Node.search([
                ('career_path_id.active', '=', True),
                ('target_job_id', '=', t_job.id),
                '|',
                ('parent_id.target_job_id', '=', c_job.id),
                ('career_path_id.anchor_job_id', '=', c_job.id),
            ], limit=1)
            if matched_node:
                rec.is_path_matched = True
                continue

            # Check 2: Both jobs belong to the same active career path
            paths_with_c = Path.search([
                ('active', '=', True),
                '|',
                ('anchor_job_id', '=', c_job.id),
                ('node_ids.target_job_id', '=', c_job.id),
            ])
            if paths_with_c:
                matched_in_path = paths_with_c.filtered(
                    lambda p: p.anchor_job_id.id == t_job.id or any(n.target_job_id.id == t_job.id for n in p.node_ids)
                )
                rec.is_path_matched = bool(matched_in_path)
            else:
                rec.is_path_matched = False

    @api.depends('target_job_id')
    def _compute_transition_requirements(self):
        for rec in self:
            job = rec.sudo().target_job_id
            if job:
                total_exp = 0.0
                if hasattr(job, 'experiance_id') and job.experiance_id:
                    import re
                    for exp in job.experiance_id:
                        req_num = getattr(exp, 'requirement', 0.0)
                        if req_num > 0:
                            total_exp += req_num
                        else:
                            exp_text = exp.experience.experience if hasattr(exp, 'experience') and hasattr(exp.experience, 'experience') and exp.experience.experience else ''
                            if exp_text:
                                match = re.search(r'\d+(\.\d+)?', str(exp_text))
                                if match:
                                    total_exp += float(match.group())
                rec.required_tenure_years = total_exp
                rec.required_pms_score = job.minimum_pms_score if hasattr(job, 'minimum_pms_score') else 0.0
                
                if hasattr(job, 'qualification_id') and job.qualification_id:
                    quals = job.qualification_id.filtered('qualification')
                    if quals and hasattr(quals[0].qualification, 'qualification'):
                        # The name field in recruitment.qualification is actually "qualification"
                        rec.required_qualification = quals[0].qualification.qualification
                    elif quals and hasattr(quals[0].qualification, 'name'):
                        rec.required_qualification = quals[0].qualification.name
                    elif quals:
                        rec.required_qualification = str(quals[0].qualification)
                    else:
                        rec.required_qualification = False
                else:
                    rec.required_qualification = False
            else:
                rec.required_tenure_years = 0.0
                rec.required_pms_score = 0.0
                rec.required_qualification = False

    # =========================================================================

    @api.depends('employee_id')
    def _compute_tenure(self):
        from dateutil.relativedelta import relativedelta
        from odoo.fields import Date
        Version = self.env['hr.version'].sudo() if 'hr.version' in self.env else False
        for rec in self:
            emp = rec.sudo().employee_id
            start_date = False
            
            if emp:
                if Version is not False:
                    # Fetch the very first contract/version to get the true start date
                    contract = Version.search([
                        ('employee_id', '=', emp.id),
                        ('state', 'in', ['open', 'draft', 'close'])
                    ], order='create_date asc', limit=1)
                    if contract:
                        if hasattr(contract, 'date_start') and contract.date_start:
                            start_date = contract.date_start
                        elif hasattr(contract, 'contract_date_start') and contract.contract_date_start:
                            start_date = contract.contract_date_start

                if not start_date and hasattr(emp, 'service_start_date') and emp.service_start_date:
                    start_date = emp.service_start_date
                    
            if emp and start_date:
                end_date = emp.service_termination_date if hasattr(emp, 'service_termination_date') and emp.service_termination_date else Date.today()
                delta = relativedelta(end_date, start_date)
                rec.current_tenure_years = delta.years + (delta.months / 12.0)
            else:
                rec.current_tenure_years = 0.0

    @api.depends('employee_id')
    def _compute_pms_score(self):
        """
        Fetch the latest PMS score from hr.version (contract).
        """
        Version = self.env['hr.version'].sudo() if 'hr.version' in self.env else False
        for rec in self:
            pms_score = 0.0
            emp = rec.sudo().employee_id
            if emp:
                if Version is not False:
                    contract = Version.search([
                        ('employee_id', '=', emp.id),
                        ('state', 'in', ['open', 'draft', 'close'])
                    ], order='create_date desc', limit=1)
                    if contract and hasattr(contract, 'pms_score'):
                        pms_score = contract.pms_score or 0.0
                if not pms_score and hasattr(emp, 'pms_score'):
                    pms_score = emp.pms_score or 0.0
            rec.latest_pms_score = pms_score


    @api.depends('employee_id', 'employee_id.qualification_id')
    def _compute_employee_profile(self):
        for rec in self:
            emp = rec.sudo().employee_id
            # Pull the highest qualification from the employee's education records
            if emp and emp.qualification_id:
                qualifications = emp.qualification_id.filtered('qualification')
                if qualifications and qualifications[0].qualification:
                    q = qualifications[0].qualification
                    rec.employee_qualification = getattr(q, 'qualification', False) or getattr(q, 'name', False) or q.display_name or str(q)
                else:
                    rec.employee_qualification = False
            else:
                rec.employee_qualification = False

    @api.depends('target_job_id', 'current_tenure_years', 'required_tenure_years',
                 'latest_pms_score', 'required_pms_score',
                 'required_qualification', 'employee_qualification')
    def _compute_eligibility_flags(self):
        for rec in self:
            # Tenure
            req_tenure = rec.required_tenure_years or 0.0
            curr_tenure = rec.current_tenure_years or 0.0
            rec.tenure_gap = max(0.0, req_tenure - curr_tenure)
            rec.tenure_eligible = 'yes' if curr_tenure >= req_tenure else 'no'

            # PMS
            rec.pms_eligible = 'yes' if (rec.latest_pms_score or 0.0) >= (rec.required_pms_score or 0.0) else 'no'

            # Qualification
            if not rec.required_qualification:
                rec.qualification_eligible = 'na'
            elif rec.employee_qualification:
                # Basic check: if employee has any qualification recorded, mark as 'yes'
                # HR/admin can review manually for exactness
                rec.qualification_eligible = 'yes'
            else:
                rec.qualification_eligible = 'no'

    @api.depends('competency_gap_ids', 'competency_gap_ids.gap',
                 'competency_gap_ids.achievement_status')
    def _compute_competency_summary(self):
        for rec in self:
            gaps = rec.competency_gap_ids
            if not gaps:
                rec.competency_gap_count = 0
                rec.competency_eligible = False
                rec.competency_match_percent = 0.0
                continue
            total = len(gaps)
            gap_count = len(gaps.filtered(lambda g: g.achievement_status == 'below'))
            rec.competency_gap_count = gap_count
            rec.competency_eligible = gap_count == 0
            met = total - gap_count
            rec.competency_match_percent = round((met / total) * 100, 1) if total else 0.0

    @api.depends('tenure_eligible', 'pms_eligible', 'qualification_eligible',
                 'target_job_id')
    def _compute_overall_eligibility(self):
        for rec in self:
            if not rec.target_job_id:
                rec.overall_eligible = 'pending'
                rec.eligibility_summary = _('Please select a Target Job Position to evaluate eligibility.')
                continue

            issues = []
            if rec.tenure_eligible == 'no':
                issues.append(_('Experience: %.1f years remaining') % (rec.tenure_gap or 0.0))
            if rec.pms_eligible == 'no':
                issues.append(_('Performance (PMS): Score %.1f < Required %.1f') % (
                    rec.latest_pms_score, rec.required_pms_score))
            if rec.qualification_eligible == 'no':
                issues.append(_('Qualification: Missing required qualification'))
            # if not rec.competency_eligible:
            #     issues.append(_('Competencies: %d gap(s) identified') % rec.competency_gap_count)

            if not issues:
                rec.overall_eligible = 'eligible'
                rec.eligibility_summary = _('Employee meets all eligibility requirements for this role.')
            elif len(issues) == 1 and rec.tenure_eligible == 'no' and (rec.tenure_gap or 0.0) <= 1.0:
                rec.overall_eligible = 'conditionally_eligible'
                rec.eligibility_summary = _('Conditionally eligible: %s') % '; '.join(issues)
            else:
                rec.overall_eligible = 'not_eligible'
                rec.eligibility_summary = _('Gaps to close: %s') % '; '.join(issues)


    # =========================================================================
    # SUDO OVERRIDES — allow all employees to read Career Aspiration records
    # without being blocked by hr.employee record rules on related fields.
    # =========================================================================

    def read(self, fields=None, load='_classic_read'):
        return super(HrCareerAspiration, self.sudo()).read(fields, load)

    @api.model
    def search_read(self, domain=None, fields=None, offset=0, limit=None, order=None, **kwargs):
        return super(HrCareerAspiration, self.sudo()).search_read(
            domain=domain, fields=fields, offset=offset, limit=limit, order=order, **kwargs)

    @api.model
    def web_search_read(self, domain, specification, offset=0, limit=None, order=None, count_limit=None):
        return super(HrCareerAspiration, self.sudo()).web_search_read(
            domain=domain, specification=specification,
            offset=offset, limit=limit, order=order, count_limit=count_limit)

    # =========================================================================
    # TARGET ROLE COMPETENCIES
    # =========================================================================

    @api.model
    def _get_target_role_competency_vals(self, target_job):
        """Fetch required competencies for target_job from competency.role.mapping safely."""
        if not target_job or 'competency.role.mapping' not in self.env:
            return []

        Mapping = self.env['competency.role.mapping'].sudo()
        # 1. Position-specific mapping (approved preferred, then active non-archived)
        mapping = Mapping.search([
            ('job_position_id', '=', target_job.id),
            ('state', '=', 'approved'),
        ], order='effective_date desc, version desc, id desc', limit=1)
        if not mapping:
            mapping = Mapping.search([
                ('job_position_id', '=', target_job.id),
                ('state', '!=', 'archived'),
            ], order='effective_date desc, version desc, id desc', limit=1)

        # 2. Fallback to Job Grade mapping if no position-specific mapping exists
        if not mapping and hasattr(Mapping, '_resolve_job_grade'):
            grade_obj = Mapping._resolve_job_grade(target_job.sudo())
            if grade_obj and grade_obj.exists():
                mapping = Mapping.search([
                    ('grade_id', '=', grade_obj.id),
                    ('state', '=', 'approved'),
                ], order='effective_date desc, version desc, id desc', limit=1)
                if not mapping:
                    mapping = Mapping.search([
                        ('grade_id', '=', grade_obj.id),
                        ('state', '!=', 'archived'),
                    ], order='effective_date desc, version desc, id desc', limit=1)

        if not mapping or not mapping.line_ids:
            return []

        vals_list = []
        for idx, line in enumerate(mapping.line_ids.sorted('id'), start=1):
            comp = line.competency_id
            if not comp:
                continue
            vals_list.append({
                'sequence': idx * 10,
                'competency_name': comp.display_name or comp.name or '',
                'pillar': line.pillar or comp.pillar or False,
                'required_proficiency': line.required_proficiency or False,
                'weight': line.weight if line.weight is not None else 1.0,
            })
        return vals_list

    def _sync_required_competencies(self):
        """Persist target role required competencies snapshot for the aspiration."""
        for rec in self:
            comp_vals = rec._get_target_role_competency_vals(rec.target_job_id)
            commands = [Command.clear()] + [Command.create(v) for v in comp_vals]
            rec.sudo().with_context(skip_comp_sync=True).write({
                'required_competency_ids': commands,
            })

    @api.model
    def _sync_all_required_competencies(self):
        """Backfill target role required competencies for existing Career Aspirations."""
        aspirations = self.sudo().search([('target_job_id', '!=', False)])
        if aspirations:
            aspirations._sync_required_competencies()
        return True

    @api.onchange('target_job_id')
    def _onchange_target_job_id_competencies(self):
        for rec in self:
            comp_vals = rec._get_target_role_competency_vals(rec.target_job_id)
            rec.required_competency_ids = [Command.clear()] + [Command.create(v) for v in comp_vals]

    # =========================================================================
    # WORKFLOW ACTIONS
    # =========================================================================

    def _get_aspiration_approver_users(self, exclude_actor=True):
        """Return Reviewing Manager users, falling back to PPDD officers if no manager is linked."""
        self.ensure_one()
        mgr_users = self._get_career_manager_users()
        if not mgr_users:
            emp_user = self._get_career_employee_user()
            exclude = emp_user | self.env.user if exclude_actor else emp_user
            mgr_users = self._get_career_ppdd_users(exclude_users=exclude)
        elif exclude_actor and self.env.user in mgr_users:
            other = mgr_users.filtered(lambda u: u != self.env.user)
            if other:
                mgr_users = other
        return mgr_users

    def _notify_aspiration_event(
        self,
        title,
        notify_users,
        greeting_name=None,
        intro='',
        highlight_label=None,
        highlight_text=None,
        highlight_tone='warning',
        toast_title=None,
        toast_message=None,
        toast_type='info',
        subject=None,
    ):
        """Send short, general Career Aspiration notification."""
        self.ensure_one()
        html_body = self._build_career_notification_html(
            title=title,
            greeting_name=greeting_name,
            intro=intro,
            details=None,
            highlight_label=highlight_label,
            highlight_text=highlight_text,
            highlight_tone=highlight_tone,
            next_step=None,
        )
        self._send_career_notification(
            html_body,
            notify_users=notify_users,
            button_label=_('Open Career Aspiration'),
            toast_title=toast_title or title,
            toast_message=toast_message,
            toast_type=toast_type,
            subject=subject or title,
        )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('name'):
                vals['name'] = self.env['ir.sequence'].sudo().next_by_code('hr.career.aspiration') or '/'
        records = super().create(vals_list)
        for rec in records:
            if not rec.name or rec.name == '/':
                year = fields.Date.today().year
                rec.name = f"BB-CASP-{year}-{rec.id:04d}"
            # Do not send notifications while the record is in Draft.
            if rec.state == 'draft':
                continue
            rec_sudo = rec.sudo()
            emp_user = rec._get_career_employee_user()
            mgr_users = rec._get_aspiration_approver_users(exclude_actor=True)
            state_label = dict(rec_sudo._fields['state'].selection).get(rec_sudo.state, rec_sudo.state)
            recipients = (emp_user | mgr_users).filtered(lambda u: u != self.env.user)
            rec._notify_aspiration_event(
                title=_('Career Aspiration (%s)') % state_label,
                notify_users=recipients,
                greeting_name=None,
                intro=Markup(
                    _('Career Aspiration (<b>%s</b>) has been created (%s). Please open the record below to review.')
                ) % (escape(rec.name or ''), escape(state_label)),
                toast_title=_('Career Aspiration (%s)') % state_label,
                toast_message=_('Career Aspiration (%s) has been created.') % rec.name,
                toast_type='info',
            )
        records.filtered('target_job_id')._sync_required_competencies()
        return records

    def write(self, vals):
        if 'employee_id' in vals and not self.env.su:
            for rec in self:
                if rec.employee_id and rec.employee_id.id != vals.get('employee_id'):
                    raise ValidationError(_("The Employee on a Career Aspiration cannot be changed."))
        if 'notes' in vals and not self.env.su and not self.env.context.get('force_write'):
            for rec in self:
                if rec.state != 'draft':
                    raise ValidationError(_("Career Motivation & Goals cannot be modified after the aspiration has been submitted."))
        discussion_fields = {'career_discussion_date', 'career_discussion_summary'}
        if discussion_fields & set(vals.keys()) and not self.env.su:
            is_admin = self.env.is_superuser() or self.env.user._is_admin() or self.env.user.id in (1, 2)
            if not is_admin:
                for rec in self:
                    if not rec.is_manager_user:
                        raise ValidationError(_("Only reviewing managers and HR administrators can record or update Career Discussion details."))
        res = super().write(vals)
        if 'target_job_id' in vals and not self.env.context.get('skip_comp_sync'):
            self._sync_required_competencies()
        return res

    def action_submit(self):
        """Employee submits career aspiration for manager review."""
        for rec in self:
            rec_sudo = rec.sudo()
            if not rec_sudo.target_job_id:
                raise UserError(_('Please select a target role before submitting.'))
            if not rec.notes or not rec.notes.strip():
                raise UserError(_('Career Motivation & Goals is mandatory. Please provide your career motivation and goals before submitting.'))
            rec.with_context(force_write=True).write({
                'state': 'submitted',
                'submission_date': fields.Date.today(),
            })
            rec._complete_career_activities(all_users=True)
            mgr_users = rec._get_aspiration_approver_users(exclude_actor=True)
            rec._notify_aspiration_event(
                title=_('Career Aspiration Submitted for Approval'),
                notify_users=mgr_users,
                greeting_name=None,
                intro=Markup(
                    _('Career Aspiration (<b>%s</b>) has been submitted for review and approval. '
                      'Please open the record below to review and take action.')
                ) % escape(rec.name or ''),
                toast_title=_('Career Aspiration Submitted'),
                toast_message=_('Career Aspiration (%s) has been submitted for approval.') % rec.name,
                toast_type='info',
            )
            rec._schedule_career_activity(
                mgr_users,
                summary=_('Career Aspiration Approval: %s') % rec.name,
                note=_('Career Aspiration (%s) has been submitted for review and approval.') % rec.name,
            )
        if len(self) == 1:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Submitted Successfully'),
                    'message': _('Career Aspiration "%s" has been submitted for manager review.') % self.name,
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

    def action_manager_review(self):
        self.with_context(force_write=True).write({'state': 'manager_review'})
        for rec in self:
            emp_user = rec._get_career_employee_user()
            rec._notify_aspiration_event(
                title=_('Career Aspiration Under Review'),
                notify_users=emp_user,
                greeting_name=None,
                intro=Markup(
                    _('Career Aspiration (<b>%s</b>) is currently under review. '
                      'You will be notified once a decision is recorded.')
                ) % escape(rec.name or ''),
                toast_title=_('Career Aspiration Under Review'),
                toast_message=_('Career Aspiration (%s) is currently under review.') % rec.name,
                toast_type='info',
            )
        if len(self) == 1:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Review Started'),
                    'message': _('Career Aspiration "%s" is now under Manager Review.') % self.name,
                    'type': 'info',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

    def action_approve(self):
        """Manager/HR approves the career aspiration and notifies the requester."""
        is_admin = self.env.is_superuser() or self.env.user._is_admin() or self.env.user.id in (1, 2)
        current_emp = self.env.user.employee_id
        for rec in self:
            rec_sudo = rec.sudo()
            emp = rec_sudo.employee_id
            # Maker-Checker Rule: Employee cannot approve their own aspiration
            is_self = bool(
                (emp and emp.user_id == self.env.user) or
                (emp and current_emp and emp.id == current_emp.id)
            )
            if is_self and not is_admin:
                raise ValidationError(_("Maker-Checker Violation: You cannot approve your own Career Aspiration. It must be reviewed and approved by your Direct Supervisor / Line Manager or HR."))
            rec.with_context(force_write=True).write({'state': 'approved'})
            rec._complete_career_activities(all_users=True)

            emp_user = rec._get_career_employee_user()
            recipients = emp_user
            mgr_users = rec._get_career_manager_users().filtered(lambda u: u != self.env.user)
            recipients |= mgr_users
            rec._notify_aspiration_event(
                title=_('Career Aspiration Approved'),
                notify_users=recipients,
                greeting_name=None,
                intro=Markup(
                    _('Your Career Aspiration (<b>%s</b>) has been approved and is now active. '
                      'Please open the record below for details.')
                ) % escape(rec.name or ''),
                toast_title=_('Career Aspiration Approved'),
                toast_message=_('Career Aspiration (%s) has been approved and is now active.') % rec.name,
                toast_type='success',
            )
            rec._schedule_career_activity(
                emp_user,
                summary=_('Career Aspiration Approved: %s') % rec.name,
                note=_('Career Aspiration (%s) has been approved and is now active.') % rec.name,
            )
        if len(self) == 1:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Approved Successfully'),
                    'message': _('Career Aspiration "%s" has been approved successfully.') % self.name,
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

    def action_cancel_aspiration(self):
        """Manager cancels the career aspiration with justification (via wizard)."""
        self.ensure_one()
        return {
            'name': _('Cancel Career Aspiration'),
            'type': 'ir.actions.act_window',
            'res_model': 'hr.career.aspiration.cancel.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_aspiration_id': self.id,
            }
        }

    def action_resume(self):
        """Resume aspiration from On Hold back to Submitted for review."""
        for rec in self:
            rec.with_context(force_write=True).write({'state': 'submitted'})
            rec._complete_career_activities(all_users=True)
            emp_user = rec._get_career_employee_user()
            mgr_users = rec._get_aspiration_approver_users(exclude_actor=True)
            recipients = mgr_users if (emp_user and self.env.user == emp_user) else (emp_user | mgr_users)
            rec._notify_aspiration_event(
                title=_('Career Aspiration Submitted for Review'),
                notify_users=recipients,
                greeting_name=None,
                intro=Markup(
                    _('Career Aspiration (<b>%s</b>) has been resumed for review. Please open the record below to continue.')
                ) % escape(rec.name or ''),
                toast_title=_('Career Aspiration Resumed'),
                toast_message=_('Career Aspiration (%s) has been resumed for review.') % rec.name,
                toast_type='info',
            )
            if emp_user and self.env.user == emp_user:
                rec._schedule_career_activity(
                    mgr_users,
                    summary=_('Career Aspiration Review: %s') % rec.name,
                    note=_('Career Aspiration (%s) has been resumed for review.') % rec.name,
                )
        if len(self) == 1:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Resumed Successfully'),
                    'message': _('Career Aspiration "%s" has been resumed back to Submitted for Review.') % self.name,
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

    def action_withdraw(self):
        prev_states = {rec.id: rec.state for rec in self}
        self.with_context(force_write=True).write({'state': 'withdrawn'})
        for rec in self:
            rec._complete_career_activities(all_users=True)
            prev_state = prev_states.get(rec.id)
            # Do not send notifications when withdrawing a Draft aspiration.
            if prev_state == 'draft':
                continue
            emp_user = rec._get_career_employee_user()
            mgr_users = rec._get_aspiration_approver_users(exclude_actor=True)
            recipients = mgr_users
            if emp_user and emp_user != self.env.user:
                recipients |= emp_user
            rec._notify_aspiration_event(
                title=_('Career Aspiration Withdrawn'),
                notify_users=recipients,
                greeting_name=None,
                intro=Markup(
                    _('Career Aspiration (<b>%s</b>) has been withdrawn.')
                ) % escape(rec.name or ''),
                toast_title=_('Career Aspiration Withdrawn'),
                toast_message=_('Career Aspiration (%s) has been withdrawn.') % rec.name,
                toast_type='warning',
            )
        if len(self) == 1:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Withdrawn'),
                    'message': _('Career Aspiration "%s" has been withdrawn.') % self.name,
                    'type': 'warning',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

    def action_mark_achieved(self):
        """Mark career aspiration as achieved when employee reaches the target role."""
        is_ppdd = bool(
            self.env.is_superuser() or
            self.env.user._is_admin() or
            self.env.user.id in (1, 2) or
            self.env.user.has_group('hr_employee_custom.group_career_path_officer') or
            self.env.user.has_group('hr_employee_custom.group_career_path_admin') or
            self.env.user.has_group('base.group_system')
        )
        if not is_ppdd:
            raise UserError(_("Only PPDD Officers and PPDD Managers can mark a career aspiration as achieved."))
        for rec in self:
            rec_sudo = rec.sudo()
            current_emp = self.env.user.employee_id
            if (rec_sudo.employee_id and rec_sudo.employee_id.user_id == self.env.user) or (rec_sudo.employee_id and current_emp and rec_sudo.employee_id.id == current_emp.id):
                raise UserError(_("Employees cannot mark their own career aspiration as achieved."))
            rec.with_context(force_write=True).write({'state': 'achieved'})
            rec._complete_career_activities(all_users=True)
        if len(self) == 1:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Marked as Achieved!'),
                    'message': _('Career Aspiration "%s" has been marked as Achieved.') % self.name,
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

    def action_compute_gap_analysis(self):
        """Competency gap analysis placeholder."""
        return True

    def unlink(self):
        is_admin = self.env.is_admin() or self.env.user.has_group('base.group_system') or self.env.user.has_group('hr.group_hr_manager')
        for rec in self:
            rec_sudo = rec.sudo()
            if rec_sudo.state == 'draft':
                if not (rec_sudo.create_uid == self.env.user or is_admin):
                    raise UserError(_(
                        "Draft career aspiration '%s' can only be deleted by its creator (%s) or an HR Administrator."
                    ) % (rec_sudo.name, rec_sudo.create_uid.name or 'unknown'))
            else:
                state_label = dict(rec_sudo._fields['state'].selection).get(rec_sudo.state, rec_sudo.state)
                raise UserError(_(
                    "Career aspiration '%s' in state '%s' cannot be permanently deleted. "
                    "Please archive this record (Action > Archive) to maintain career history and audit compliance."
                ) % (rec_sudo.name, state_label))
        return super(HrCareerAspiration, self.sudo()).unlink()

    @api.model
    def action_export_excel(self, domain=None, include_summary=None):
        """Export filtered aspirations to a styled Bunna Bank Excel report."""
        from .hr_career_excel_export import export_aspiration_excel_file
        return export_aspiration_excel_file(self.env, domain=domain, include_summary=include_summary)

# class HrCareerAspirationCompetencyGap(models.Model):
#     """
#     Competency Gap Line for a Career Aspiration (FR-TCA-004, FR-CAR-004).
#     Stores the side-by-side comparison of Current vs Required proficiency
#     for each competency required by the target career node.
#     """
#     _name = 'hr.career.aspiration.competency.gap'
#     _description = 'Career Aspiration Competency Gap Line'
#     _order = 'achievement_status desc, competency_id'
#
#     aspiration_id = fields.Many2one(
#         'hr.career.aspiration', string='Career Aspiration',
#         required=True, ondelete='cascade')
#     competency_id = fields.Many2one(
#         'competency.competency', string='Competency', required=True, ondelete='restrict')
#     competency_pillar = fields.Selection(
#         related='competency_id.pillar', string='Pillar', store=True, readonly=True)
#     required_proficiency = fields.Selection([
#         ('1', 'Level 1 - Basic'),
#         ('2', 'Level 2 - Intermediate'),
#         ('3', 'Level 3 - Advanced'),
#         ('4', 'Level 4 - Expert'),
#     ], string='Required Level', required=True)
#     current_proficiency = fields.Selection([
#         ('0', 'Not Assessed'),
#         ('1', 'Level 1 - Basic'),
#         ('2', 'Level 2 - Intermediate'),
#         ('3', 'Level 3 - Advanced'),
#         ('4', 'Level 4 - Expert'),
#     ], string='Current Level')
#     gap = fields.Integer(
#         string='Gap',
#         help='Required minus Current proficiency. Positive value = development gap.')
#     achievement_status = fields.Selection([
#         ('exceeds', 'Exceeds'),
#         ('meets', 'Meets'),
#         ('below', 'Gap / Below Required'),
#     ], string='Status')
#     achievement_badge = fields.Char(
#         string='Status Badge', compute='_compute_badge')
#
#     @api.depends('achievement_status')
#     def _compute_badge(self):
#         map_ = {
#             'exceeds': '✓ Exceeds',
#             'meets': '✓ Meets',
#             'below': '✗ Gap',
#         }
#         for rec in self:
#             rec.achievement_badge = map_.get(rec.achievement_status, '?')


class HrCareerAspirationCompetency(models.Model):
    """Read-only required competencies for the Target Role on a Career Aspiration."""
    _name = 'hr.career.aspiration.competency'
    _description = 'Career Aspiration Target Role Competency'
    _order = 'sequence, id'
    _rec_name = 'competency_name'

    aspiration_id = fields.Many2one(
        'hr.career.aspiration', string='Career Aspiration',
        required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(string='Sequence', default=10)
    competency_name = fields.Char(string='Competency', required=True, readonly=True)
    pillar = fields.Selection([
        ('core', 'Core Competencies'),
        ('leadership', 'Leadership Competencies'),
        ('technical', 'Technical Competencies'),
    ], string='Pillar', readonly=True)
    required_proficiency = fields.Selection([
        ('1', 'Level 1 - Basic'),
        ('2', 'Level 2 - Intermediate'),
        ('3', 'Level 3 - Advanced'),
        ('4', 'Level 4 - Expert'),
    ], string='Required Proficiency', readonly=True)
    weight = fields.Float(string='Weight', digits=(16, 2), default=1.0, readonly=True)




