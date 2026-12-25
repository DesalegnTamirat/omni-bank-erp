# -*- coding: utf-8 -*-
from urllib.parse import quote
from markupsafe import Markup, escape
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError, UserError

class HrCareerIdp(models.Model):
    """
    Individual Career Development Plan (ICDP).
    Automatically generated when a career aspiration is approved (FR-IDP-001).
    """
    _name = 'hr.career.idp'
    _description = 'Individual Career Development Plan'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'hr.career.notification.mixin']
    _order = 'id desc'

    active = fields.Boolean(string='Active', default=True, tracking=True)
    is_succession_idp = fields.Boolean(
        string='Is Succession IDP',
        default=False,
        index=True,
        copy=False,
        help='Indicates whether this Individual Development Plan belongs to Succession Planning.')
    def _default_target_job_id(self):
        emp = self.env.user.employee_id or self.env['hr.employee'].search([('user_id', '=', self.env.uid)], limit=1)
        if emp:
            job = emp.job_id or emp.job_position
            return job.id if job else False
        return False

    def _default_work_unit_id(self):
        emp = self.env.user.employee_id or self.env['hr.employee'].search([('user_id', '=', self.env.uid)], limit=1)
        if emp:
            ou = False
            if getattr(emp, 'default_operating_unit_id', False):
                ou = emp.default_operating_unit_id
            elif getattr(emp, 'operating_unit_id', False):
                ou = emp.operating_unit_id
            elif emp.department_id and getattr(emp.department_id, 'operating_unit_id', False):
                ou = emp.department_id.operating_unit_id
            if ou and getattr(ou, '_name', '') == 'operating.unit':
                return ou.id
        return False

    def _default_job_grade_id(self):
        emp = self.env.user.employee_id or self.env['hr.employee'].search([('user_id', '=', self.env.uid)], limit=1)
        if emp:
            if hasattr(emp, 'job_grade') and emp.job_grade:
                return emp.job_grade.id
            elif hasattr(emp, 'grade_id') and emp.grade_id:
                if getattr(emp.grade_id, '_name', '') == 'employee.grade':
                    return emp.grade_id.id
                g_name = getattr(emp.grade_id, 'name', '') or getattr(emp.grade_id, 'display_name', '')
                if g_name:
                    grade = self.env['employee.grade'].search([('grade_name', '=', g_name)], limit=1)
                    return grade.id if grade else False
        return False

    name = fields.Char(string='IDP Reference', required=True, copy=False, readonly=True, default='New')
    employee_id = fields.Many2one(
        'hr.employee', string='Employee', required=True, tracking=True,
        default=lambda self: self.env.user.employee_id or self.env['hr.employee'].search([('user_id', '=', self.env.uid)], limit=1))
        
    aspiration_id = fields.Many2one('hr.career.aspiration', string='Source Aspiration', domain="[('employee_id', '=', employee_id)]")
    target_job_id = fields.Many2one(
        'hr.job', string='Current Role',
        related='employee_id.job_id', store=True, readonly=True, index=True
    )
    work_unit_id = fields.Many2one(
        'operating.unit', string='Work Unit',
        compute='_compute_work_unit_id', store=True, readonly=True,
        default=_default_work_unit_id,
        tracking=True, precompute=True,
    )
    job_grade_id = fields.Many2one(
        'employee.grade', string='Job Grade',
        compute='_compute_job_grade_id', store=True, readonly=False,
        default=_default_job_grade_id,
        tracking=True,
    )
    department_id = fields.Many2one(
        'hr.department', string='Department / Directorate',
        related='employee_id.department_id', store=True, readonly=True, index=True
    )

    @api.depends('employee_id')
    def _compute_work_unit_id(self):
        for rec in self:
            emp = rec.sudo().employee_id
            ou = False
            if emp:
                if getattr(emp, 'default_operating_unit_id', False):
                    ou = emp.default_operating_unit_id
                elif getattr(emp, 'operating_unit_id', False):
                    ou = emp.operating_unit_id
                elif emp.department_id and getattr(emp.department_id, 'operating_unit_id', False):
                    ou = emp.department_id.operating_unit_id
            rec.work_unit_id = ou if (ou and getattr(ou, '_name', '') == 'operating.unit') else False

    @api.depends('employee_id', 'target_job_id')
    def _compute_job_grade_id(self):
        for rec in self:
            rec_sudo = rec.sudo()
            emp = rec_sudo.employee_id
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
            if not grade and rec_sudo.target_job_id:
                job = rec_sudo.target_job_id
                if hasattr(job, 'required_grade_id') and job.required_grade_id:
                    grade = job.required_grade_id
                elif hasattr(job, 'grade_id') and job.grade_id:
                    grade = job.grade_id
                elif hasattr(job, 'grade') and job.grade:
                    grade = job.grade
            rec.job_grade_id = grade if (grade and getattr(grade, '_name', '') == 'employee.grade') else False
    
    @api.onchange('employee_id')
    def _onchange_employee_id(self):
        if self.employee_id:
            if self.employee_id.job_id:
                self.target_job_id = self.employee_id.job_id.id
            self._compute_work_unit_id()
            self._compute_job_grade_id()
        else:
            self.aspiration_id = False
            self.target_job_id = False
            self.work_unit_id = False
            self.job_grade_id = False

    state = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Submitted to Manager'),
        ('ppdd_review', 'Pending Approval'),
        ('active', 'Active / In Progress'),
        ('extension_requested', 'Extension - Manager Review'),
        ('extension_ppdd_review', 'Extension - Pending Approval'),
        ('completed', 'Completed'),
    ], string='Status', default='draft', tracking=True)
    
    start_date = fields.Date(string='Start Date', required=True, default=fields.Date.context_today)
    target_completion_date = fields.Date(string='Target Completion Date')

    # --- Extension Governance ---
    extension_count = fields.Integer(string='Extensions Granted', default=0, readonly=True, tracking=True)
    proposed_completion_date = fields.Date(string='Proposed Completion Date', readonly=True, copy=False, tracking=True)
    extension_reason = fields.Text(string='Extension Justification', readonly=True, copy=False)
    extension_request_date = fields.Date(string='Extension Request Date', readonly=True, copy=False)
    extension_history_ids = fields.One2many(
        'hr.career.idp.extension.log', 'idp_id', string='Extension History'
    )

    # --- Dual Approval Governance (Initial Plan) ---
    manager_approved_by_id = fields.Many2one(
        'res.users', string='Manager Approved By', readonly=True, copy=False, tracking=True)
    manager_approval_date = fields.Date(
        string='Manager Approval Date', readonly=True, copy=False, tracking=True)
    ppdd_comments = fields.Text(
        string='PPDD Comments / Review Notes', tracking=True,
        help="PPDD review notes, recommendations, and strategic development alignment comments.")
    ppdd_estimated_budget = fields.Monetary(
        string='Estimated Budget', currency_field='ppdd_currency_id',
        tracking=True, copy=False,
        help='Estimated development budget allocated by PPDD for this plan.')
    ppdd_currency_id = fields.Many2one(
        'res.currency', string='Currency',
        default=lambda self: self.env.company.currency_id,
        readonly=True)
    ppdd_attachment_ref = fields.Char(
        string='Attachment Reference',
        tracking=True,
        help='Reference code, document ID, memo number, or link.')
    ppdd_attachment_ids = fields.Many2many(
        'ir.attachment', 'hr_career_idp_ppdd_attachment_rel',
        'idp_id', 'attachment_id',
        string='Attachment Files',
        help='Supporting documents, budget approvals, or reference files from PPDD.')
    ppdd_approved_by_id = fields.Many2one(
        'res.users', string='PPDD Approved By', readonly=True, copy=False, tracking=True)
    ppdd_approval_date = fields.Date(
        string='PPDD Approval Date', readonly=True, copy=False, tracking=True)

    # --- Dual Approval Governance (Extension) ---
    extension_manager_feedback = fields.Text(
        string='Manager Extension Remarks', tracking=True,
        help="Manager evaluation remarks and recommendation regarding the proposed date extension.")
    extension_manager_approved_by_id = fields.Many2one(
        'res.users', string='Extension Endorsed By (Manager)', readonly=True, copy=False, tracking=True)
    extension_manager_approval_date = fields.Datetime(
        string='Extension Endorsement Date', readonly=True, copy=False, tracking=True)
    extension_ppdd_comments = fields.Text(
        string='PPDD Extension Comments', tracking=True,
        help="PPDD review comments and observations regarding the proposed date extension.")
    extension_ppdd_approved_by_id = fields.Many2one(
        'res.users', string='Extension Approved By (PPDD)', readonly=True, copy=False, tracking=True)
    extension_ppdd_approval_date = fields.Datetime(
        string='Extension PPDD Approval Date', readonly=True, copy=False, tracking=True)
    
    line_ids = fields.One2many('hr.career.idp.line', 'idp_id', string='Development Activities')
    
    # --- Progress & Overdue Monitoring (Analytics) ---
    total_activities = fields.Integer(
        string='Total Activities',
        compute='_compute_progress_stats',
        store=True,
    )
    completed_activities = fields.Integer(
        string='Completed Activities',
        compute='_compute_progress_stats',
        store=True,
    )
    progress_percent = fields.Float(
        string='Progress %',
        compute='_compute_progress_stats',
        store=True,
        aggregator='avg',
    )
    has_overdue = fields.Boolean(
        string='Has Overdue Activities',
        compute='_compute_progress_stats',
        store=True,
        index=True,
    )

    @api.depends('line_ids.status', 'line_ids.is_overdue')
    def _compute_progress_stats(self):
        for rec in self:
            lines = rec.line_ids
            total = len(lines)
            completed = len(lines.filtered(lambda l: l.status == 'completed'))
            rec.total_activities = total
            rec.completed_activities = completed
            rec.progress_percent = round((completed / total * 100.0), 2) if total > 0 else 0.0
            rec.has_overdue = any(l.is_overdue for l in lines)

    # --- Competency Gap Monitoring & Evaluation ---
    gap_line_ids = fields.One2many(
        'hr.career.idp.gap', 'idp_id', string='Competency Gap & Progress Tracking'
    )
    initial_gap_count = fields.Integer(
        string='Initial Gaps Identified',
        compute='_compute_gap_summary',
        store=False,
    )
    closed_gap_count = fields.Integer(
        string='Gaps Closed',
        compute='_compute_gap_summary',
        store=False,
    )
    remaining_gap_count = fields.Integer(
        string='Remaining Gaps',
        compute='_compute_gap_summary',
        store=False,
    )
    gap_closure_rate = fields.Float(
        string='Gap Closure Rate %',
        compute='_compute_gap_summary',
        store=False,
    )

    @api.depends('gap_line_ids', 'gap_line_ids.status', 'gap_line_ids.remaining_gap', 'line_ids.status', 'state')
    def _compute_gap_summary(self):
        for rec in self:
            total = len(rec.gap_line_ids)
            closed = len(rec.gap_line_ids.filtered(lambda g: g.status == 'closed'))
            rec.initial_gap_count = total
            rec.closed_gap_count = closed
            rec.remaining_gap_count = max(0, total - closed)
            # widget="percentage" in XML multiplies by 100, so store ratio (0.0 to 1.0)
            rec.gap_closure_rate = (closed / total) if total > 0 else 0.0
    
    manager_id = fields.Many2one('hr.employee', string='Approving Manager', related='employee_id.parent_id', readonly=True)
    notes = fields.Text(string='General Notes')

    # --- Employee Commitment (FR-IDP-003) ---
    employee_commitment = fields.Text(
        string='Employee Commitment Statement', tracking=True,
        help='Statement confirming employee dedication to achieving the milestones set in this development plan.')
    employee_commitment_date = fields.Date(string='Commitment Sign-Off Date', tracking=True)

    # --- Supervisor Review & Feedback (FR-IDP-004) ---
    supervisor_feedback = fields.Text(
        string='Supervisor Review & Feedback', tracking=True,
        help="Manager's overall review, developmental recommendations, and feedback for the employee.")
    supervisor_feedback_date = fields.Date(string='Supervisor Review Date', readonly=True, tracking=True)

    # Computed fields to control form access
    is_owner = fields.Boolean(compute='_compute_is_owner', string='Is Owner')
    is_manager_user = fields.Boolean(compute='_compute_is_manager_user', string='Is Manager User')
    is_ppdd_user = fields.Boolean(compute='_compute_is_ppdd_user', string='Is PPDD User')
    show_ppdd_review = fields.Boolean(compute='_compute_show_ppdd_review', string='Show PPDD Review Section')

    @api.depends('employee_id', 'manager_id', 'manager_approved_by_id')
    @api.depends_context('uid', 'is_team_idp')
    def _compute_is_ppdd_user(self):
        is_ppdd_officer = self.env.user.has_group('hr_employee_custom.group_career_path_officer')
        is_ppdd_admin = self.env.user.has_group('hr_employee_custom.group_career_path_admin')
        is_ppdd_group = bool(is_ppdd_officer or is_ppdd_admin)
        is_team_view = bool(self.env.context.get('is_team_idp'))

        for rec in self:
            current_emp = self.env.user.employee_id
            is_self = bool(
                (rec.employee_id and rec.sudo().employee_id.user_id == self.env.user) or
                (rec.employee_id and current_emp and rec.employee_id.id == current_emp.id)
            )
            # Maker-Checker: Line Manager who endorsed or supervises this IDP acts as Manager, not PPDD reviewer
            is_line_manager = bool(
                (rec.manager_id and rec.sudo().manager_id.user_id == self.env.user) or
                (rec.employee_id and rec.sudo().employee_id.parent_id and rec.sudo().employee_id.parent_id.user_id == self.env.user) or
                (rec.manager_approved_by_id and rec.manager_approved_by_id == self.env.user)
            )
            # When viewing in team management workspace, or user is employee, or user is the endorsing manager:
            # Cannot act as PPDD reviewer for this record
            if is_team_view or is_self or is_line_manager or not is_ppdd_group:
                rec.is_ppdd_user = False
            else:
                rec.is_ppdd_user = True

    @api.depends('state', 'is_ppdd_user', 'ppdd_comments', 'ppdd_attachment_ref', 'ppdd_estimated_budget', 'ppdd_approved_by_id')
    @api.depends_context('uid', 'is_team_idp')
    def _compute_show_ppdd_review(self):
        is_team_view = bool(self.env.context.get('is_team_idp'))
        for rec in self:
            # PPDD Directorate Review & Comments is strictly for PPDD users; never displayed for managers or in team view
            if is_team_view or not rec.is_ppdd_user:
                rec.show_ppdd_review = False
            elif rec.state in ('draft', 'submitted') or not rec.state:
                rec.show_ppdd_review = False
            else:
                rec.show_ppdd_review = bool(rec.is_ppdd_user)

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
            is_self = bool(
                (rec.employee_id and rec.sudo().employee_id.user_id == self.env.user) or
                (rec.employee_id and current_emp and rec.employee_id.id == current_emp.id) or
                (not rec.employee_id and not rec.id)
            )
            if is_self:
                rec.is_manager_user = False
                continue

            mgr_emp = rec.sudo().manager_id or (rec.employee_id and rec.sudo().employee_id.parent_id)
            is_mgr = bool(mgr_emp and mgr_emp.user_id == self.env.user)
            is_coach = bool(rec.employee_id and rec.sudo().employee_id.coach_id and rec.sudo().employee_id.coach_id.user_id == self.env.user)
            is_line_mgr_group = self.env.user.has_group('hr_employee_custom.group_career_path_manager')
            rec.is_manager_user = bool(is_mgr or is_coach or is_hr or is_admin or is_line_mgr_group)

    def _get_latest_rated_assessment(self, emp):
        """Return latest submitted competency.assessment for employee with rated lines (self preferred)."""
        if not emp or 'competency.assessment' not in self.env:
            return self.env['competency.assessment'].browse() if 'competency.assessment' in self.env else False
        assessments = self.env['competency.assessment'].sudo().search([
            ('employee_id', '=', emp.id),
            ('state', 'in', ['submitted', 'approved', 'locked']),
        ], order='id desc')
        if not assessments:
            return assessments
        has_ratings = lambda a: any(
            l.current_level or l.weighted_current_level or l.current_level_num
            for l in a.line_ids
        )
        for atype in ('self', 'supervisor', 'team'):
            for a in assessments:
                if a.assessment_type == atype and has_ratings(a):
                    return a
        for a in assessments:
            if has_ratings(a):
                return a
        return assessments.filtered(lambda a: a.assessment_type == 'self')[:1] or assessments[:1]

    @api.model
    def _extract_assessment_line_metrics(self, aline):
        """Return (curr_score, req_lvl, is_gap, gap_val, exceeds) consistent with competency.assessment.line."""
        req_lvl = float(
            aline.required_level_num
            or (int(aline.required_level) if aline.required_level and str(aline.required_level).isdigit() else 0)
        )
        curr_num = float(
            aline.current_level_num
            or (int(aline.current_level) if aline.current_level and str(aline.current_level).isdigit() else 0)
        )
        curr_score = float(aline.weighted_current_level or curr_num or 0.0)
        if not curr_num and curr_score:
            curr_num = float(round(curr_score))

        if aline.tna_measure:
            is_gap = (aline.tna_measure == 'below')
            exceeds = (aline.tna_measure == 'exceeds')
        elif aline.gap is not False and aline.gap != 0:
            is_gap = (aline.gap < 0)
            exceeds = (aline.gap > 0)
        else:
            is_gap = bool(req_lvl and curr_num < req_lvl)
            exceeds = bool(req_lvl and curr_num > req_lvl)

        if is_gap:
            gap_val = max(0.0, req_lvl - curr_score) if req_lvl > curr_score else float(abs(aline.gap or 0.0))
        else:
            gap_val = 0.0
        return curr_score, req_lvl, is_gap, gap_val, exceeds

    competency_gap_html = fields.Html(string='Competency Gap Analysis', compute='_compute_competency_gap_html')

    @api.depends('employee_id', 'state', 'line_ids.competency_id', 'line_ids.status')
    def _compute_competency_gap_html(self):
        for rec in self:
            html = '<div class="text-muted p-4 text-center">Please select an Employee to generate gap analysis.</div>'
            if not rec.employee_id:
                rec.competency_gap_html = html
                continue

            emp = rec.employee_id
            self_assessment = rec._get_latest_rated_assessment(emp)

            if not self_assessment:
                html = '<div class="alert alert-warning" role="alert"><i class="fa fa-exclamation-triangle me-2"></i>No submitted competency assessment found for this employee. Please ensure the employee has submitted their competency assessment first.</div>'
                rec.competency_gap_html = html
                continue

            # --- Build gap data directly from assessment lines where evaluation shows a gap ---
            this_comp_statuses = {}
            for l in rec.line_ids:
                if l.competency_id:
                    this_comp_statuses.setdefault(l.competency_id.id, []).append(l.status or 'pending')

            rec_db_id = rec._origin.id if rec._origin else (rec.id if isinstance(rec.id, int) else 0)
            other_domain = [
                ('idp_id.employee_id', '=', emp.id),
                ('idp_id.active', '=', True),
                ('competency_id', '!=', False),
            ]
            if rec_db_id:
                other_domain.append(('idp_id', '!=', rec_db_id))
            other_idp_lines = self.env['hr.career.idp.line'].sudo().search(other_domain)

            other_comp_idps = {}
            for oline in other_idp_lines:
                cid = oline.competency_id.id
                iid = oline.idp_id.id
                idp_entry = other_comp_idps.setdefault(cid, {}).setdefault(iid, {
                    'name': oline.idp_id.name or 'IDP',
                    'idp_state': oline.idp_id.state,
                    'statuses': [],
                })
                idp_entry['statuses'].append(oline.status or 'pending')

            gap_lines_data = []
            met_lines_data = []

            for aline in self_assessment.line_ids:
                comp = aline.competency_id
                if not comp:
                    continue

                curr_lvl, req_lvl, is_gap, gap_val, exceeds = rec._extract_assessment_line_metrics(aline)
                if not req_lvl:
                    continue

                pillar_str = dict(comp._fields['pillar'].selection).get(comp.pillar, '') if hasattr(comp, 'pillar') and comp.pillar else ''
                c_display = getattr(comp, 'display_name', False) or getattr(comp, 'competency', '') or str(comp.id)
                weight_val = getattr(aline, 'weight', None) or 1.0

                if is_gap:
                    this_statuses = this_comp_statuses.get(comp.id, [])
                    other_entries = list(other_comp_idps.get(comp.id, {}).values())
                    other_open_names = [
                        e['name'] for e in other_entries
                        if e['idp_state'] != 'completed' and not all(s == 'completed' for s in e['statuses'])
                    ]
                    other_done_names = [
                        e['name'] for e in other_entries
                        if e['idp_state'] == 'completed' or all(s == 'completed' for s in e['statuses'])
                    ]
                    gap_lines_data.append({
                        'comp': comp,
                        'display_name': c_display,
                        'pillar': pillar_str,
                        'weight': weight_val,
                        'curr_lvl': curr_lvl,
                        'req_lvl': req_lvl,
                        'gap': gap_val,
                        'this_statuses': this_statuses,
                        'other_open_names': other_open_names,
                        'other_done_names': other_done_names,
                    })
                else:
                    met_lines_data.append({
                        'comp': comp,
                        'display_name': c_display,
                        'pillar': pillar_str,
                        'weight': weight_val,
                        'curr_lvl': curr_lvl,
                        'req_lvl': req_lvl,
                        'exceeds': exceeds,
                    })

            cycle_name = self_assessment.cycle_id.name if self_assessment.cycle_id else ''
            source_note = f'<div class="text-muted small mb-2"><i class="fa fa-info-circle me-1"></i>Gaps derived from assessment: <strong>{self_assessment.name}</strong>{(" — " + cycle_name) if cycle_name else ""}</div>'

            if not gap_lines_data and not met_lines_data:
                html = '<div class="alert alert-warning" role="alert"><i class="fa fa-exclamation-triangle me-2"></i>No competency assessment lines found with required proficiency levels set.</div>'
            elif not gap_lines_data:
                html = source_note + f'''
                <div class="alert alert-success d-flex align-items-center p-3 mb-2" style="border-radius: 8px; border-left: 5px solid #28a745; background-color: #f0fff4;">
                    <i class="fa fa-check-circle fa-2x me-3 text-success"></i>
                    <div>
                        <h6 class="alert-heading mb-1 fw-bold text-success">No Competency Gaps Found</h6>
                        <div class="text-muted small">
                            The employee meets or exceeds all <strong>{len(met_lines_data)}</strong> competency benchmarks in their latest assessment.
                        </div>
                    </div>
                </div>
                '''
                if met_lines_data:
                    html += '<div class="table-responsive mt-1"><table class="table table-sm table-hover mb-0">'
                    html += '<thead><tr style="border-bottom: 2px solid #dee2e6;"><th>Competency</th><th>Pillar</th><th class="text-end">Assessment Score</th><th class="text-end">Required Score</th><th class="text-center">Status</th></tr></thead><tbody>'
                    for m in met_lines_data:
                        status_txt = 'Exceeds' if m['exceeds'] else 'Meets'
                        html += f'<tr class="table-success"><td><span class="text-primary">{m["display_name"]}</span></td><td>{m["pillar"]}</td><td class="text-end">{m["curr_lvl"]:.2f}</td><td class="text-end">{m["req_lvl"]:.2f}</td><td class="text-center"><span class="badge rounded-pill text-bg-success">{status_txt}</span></td></tr>'
                    html += '</tbody></table></div>'
            else:
                html = source_note
                html += '<div class="table-responsive"><table class="table table-sm table-hover mb-0">'
                html += '<thead><tr style="border-bottom: 2px solid #dee2e6;">'
                html += '<th>Competency Gap</th>'
                html += '<th>Pillar</th>'
                html += '<th class="text-end">Assessment Score</th>'
                html += '<th class="text-end">Required Score</th>'
                html += '<th class="text-end">Gap Size</th>'
                html += '<th class="text-center">IDP Coverage Status</th>'
                html += '</tr></thead><tbody>'

                for g in gap_lines_data:
                    this_statuses = g['this_statuses']
                    if this_statuses:
                        if rec.state == 'completed' or all(s == 'completed' for s in this_statuses):
                            row_class = 'table-success'
                            badge_html = '<span class="badge rounded-pill text-bg-success"><i class="fa fa-check-circle me-1"></i>Completed in This IDP</span>'
                        elif rec.state in ('active', 'extension_requested', 'extension_ppdd_review') or any(s == 'in_progress' for s in this_statuses):
                            row_class = 'table-light'
                            badge_html = '<span class="badge rounded-pill text-bg-primary"><i class="fa fa-spinner me-1"></i>In Progress in This IDP</span>'
                        else:
                            row_class = 'table-light'
                            badge_html = '<span class="badge rounded-pill text-bg-primary"><i class="fa fa-check me-1"></i>Covered in This IDP</span>'
                    elif g['other_open_names']:
                        row_class = 'table-light'
                        idp_list = ", ".join(g['other_open_names'])
                        badge_html = f'<span class="badge rounded-pill text-bg-warning text-dark"><i class="fa fa-clock-o me-1"></i>Covered in {idp_list}</span>'
                    elif g['other_done_names']:
                        row_class = 'table-success'
                        idp_list = ", ".join(g['other_done_names'])
                        badge_html = f'<span class="badge rounded-pill text-bg-success"><i class="fa fa-check-circle me-1"></i>Completed in {idp_list}</span>'
                    else:
                        row_class = 'table-danger'
                        badge_html = '<span class="badge rounded-pill text-bg-danger"><i class="fa fa-exclamation-circle me-1"></i>No IDP Created</span>'

                    html += f'<tr class="{row_class}">'
                    html += f'<td><span class="text-primary fw-semibold">{g["display_name"]}</span></td>'
                    html += f'<td>{g["pillar"]}</td>'
                    html += f'<td class="text-end">{g["curr_lvl"]:.2f}</td>'
                    html += f'<td class="text-end">{g["req_lvl"]:.2f}</td>'
                    html += f'<td class="text-end text-danger fw-bold">-{g["gap"]:.2f}</td>'
                    html += f'<td class="text-center">{badge_html}</td>'
                    html += '</tr>'

                html += '</tbody></table></div>'

                if met_lines_data:
                    html += f'<div class="mt-4">'
                    html += f'<h6 class="text-muted fw-bold small mb-2"><i class="fa fa-check-circle text-success me-1"></i>Competencies Already at Required Level ({len(met_lines_data)})</h6>'
                    html += '<div class="table-responsive mt-1"><table class="table table-sm table-hover mb-0">'
                    html += '<thead><tr style="border-bottom: 2px solid #dee2e6;"><th>Competency</th><th>Pillar</th><th class="text-end">Assessment Score</th><th class="text-end">Required Score</th><th class="text-center">Status</th></tr></thead><tbody>'
                    for m in met_lines_data:
                        status_txt = 'Exceeds' if m['exceeds'] else 'Meets'
                        html += f'<tr class="table-success"><td><span class="text-primary">{m["display_name"]}</span></td><td>{m["pillar"]}</td><td class="text-end">{m["curr_lvl"]:.2f}</td><td class="text-end">{m["req_lvl"]:.2f}</td><td class="text-center"><span class="badge rounded-pill text-bg-success">{status_txt}</span></td></tr>'
                    html += '</tbody></table></div></div>'

            rec.competency_gap_html = html

    def init(self):
        super().init()
        # Ensure all existing IDP records are synchronized with the employee's exact current role
        records = self.search([('employee_id', '!=', False)])
        for rec in records:
            emp_job = rec.employee_id.job_id
            if emp_job and rec.target_job_id != emp_job:
                rec.with_context(force_write=True).write({'target_job_id': emp_job.id})

    def _get_idp_approver_users(self, exclude_actor=True):
        """Return Approving Manager users, falling back to PPDD officers if no manager is linked."""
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

    def _notify_idp_event(
        self,
        title,
        notify_users,
        greeting_name=None,
        intro='',
        highlight_label=None,
        highlight_text=None,
        highlight_tone='info',
        toast_title=None,
        toast_message=None,
        toast_type='info',
        subject=None,
    ):
        """Send short, general IDP notification via Discuss DM, toast, and chatter."""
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
            button_label=_('Open Development Plan'),
            toast_title=toast_title or title,
            toast_message=toast_message,
            toast_type=toast_type,
            subject=subject or title,
        )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') in ('New', 'IDP-New', False, ''):
                vals['name'] = self.env['ir.sequence'].sudo().next_by_code('hr.career.idp') or ('BB-IDP-%05d' % (self.sudo().search_count([]) + 1))
            emp_id = vals.get('employee_id')
            if emp_id:
                emp = self.env['hr.employee'].sudo().browse(emp_id)
                if emp and emp.job_id:
                    vals['target_job_id'] = emp.job_id.id
            else:
                emp = self.env.user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.uid)], limit=1)
                if emp and emp.job_id:
                    vals['target_job_id'] = emp.job_id.id
        records = super().create(vals_list)
        for rec in records:
            # Do not send notifications while the record is in Draft.
            if rec.state == 'draft':
                continue
            rec_sudo = rec.sudo()
            emp_user = rec._get_career_employee_user()
            mgr_users = rec._get_idp_approver_users(exclude_actor=True)
            state_label = dict(rec_sudo._fields['state'].selection).get(rec.state, rec.state)
            recipients = (emp_user | mgr_users).filtered(lambda u: u != self.env.user)
            rec._notify_idp_event(
                title=_('Individual Development Plan (%s)') % state_label,
                notify_users=recipients,
                greeting_name=None,
                intro=Markup(
                    _('Individual Development Plan (<b>%s</b>) has been created (%s). Please open the record below to review.')
                ) % (escape(rec.name or ''), escape(state_label)),
                toast_title=_('Development Plan (%s)') % state_label,
                toast_message=_('Individual Development Plan (%s) has been created.') % rec.name,
                toast_type='info',
            )
        return records

    # =========================================================================
    # SUDO OVERRIDES â€” allow all employees to read IDP records
    # without being blocked by hr.employee record rules on related fields.
    # =========================================================================

    def read(self, fields=None, load='_classic_read'):
        return super(HrCareerIdp, self.sudo()).read(fields, load)

    @api.model
    def search_read(self, domain=None, fields=None, offset=0, limit=None, order=None, **kwargs):
        return super(HrCareerIdp, self.sudo()).search_read(
            domain=domain, fields=fields, offset=offset, limit=limit, order=order, **kwargs)

    @api.model
    def web_search_read(self, domain, specification, offset=0, limit=None, order=None, count_limit=None):
        return super(HrCareerIdp, self.sudo()).web_search_read(
            domain=domain, specification=specification,
            offset=offset, limit=limit, order=order, count_limit=count_limit)

    def write(self, vals):
        self._check_career_archive_access(vals, _('Individual Development Plan'))
        if not self.env.su and not self.env.context.get('force_write'):
            if ('supervisor_feedback' in vals or 'supervisor_feedback_date' in vals):
                is_admin = self.env.is_superuser() or self.env.user._is_admin() or self.env.user.id in (1, 2)
                if not is_admin:
                    for rec in self:
                        if not rec.is_manager_user:
                            raise ValidationError(_("Only reviewing managers and HR administrators can record or update Supervisor Feedback."))
            ppdd_fields = ['ppdd_comments', 'extension_ppdd_comments', 'ppdd_estimated_budget', 'ppdd_attachment_ref', 'ppdd_attachment_ids']
            if any(vals.get(f) for f in ppdd_fields):
                is_admin = self.env.is_superuser() or self.env.user._is_admin() or self.env.user.id in (1, 2)
                is_ppdd = (
                    self.env.user.has_group('hr_employee_custom.group_career_path_admin') or
                    self.env.user.has_group('hr_employee_custom.group_career_path_officer') or
                    is_admin
                )
                if not is_ppdd:
                    raise ValidationError(_("Only PPDD Officers and Administrators can record or update PPDD Comments."))
        return super().write(vals)

    def _get_plan_date_error(self):
        """Return validation message if plan Start/Target Completion dates are inconsistent."""
        self.ensure_one()
        if self.start_date and self.target_completion_date and self.target_completion_date < self.start_date:
            return _(
                "Target Completion Date (%(end)s) cannot be earlier than Start Date (%(start)s)."
            ) % {'end': self.target_completion_date, 'start': self.start_date}
        return False

    def _get_line_timeline_error(self, line):
        """Return validation message if an activity line's Timeline violates plan bounds."""
        self.ensure_one()
        if not line.target_date:
            return False
        activity_label = line.name or _('New Activity')
        if not self.start_date or not self.target_completion_date:
            return _(
                "Please set both Start Date and Target Completion Date on the Development Plan "
                "before setting a Timeline for '%(activity)s'."
            ) % {'activity': activity_label}
        if line.target_date < self.start_date:
            return _(
                "Timeline (%(timeline)s) for '%(activity)s' cannot be backdated before the Plan Start Date (%(start)s)."
            ) % {
                'timeline': line.target_date,
                'activity': activity_label,
                'start': self.start_date,
            }
        if line.target_date > self.target_completion_date:
            return _(
                "Timeline (%(timeline)s) for '%(activity)s' must be between Start Date (%(start)s) "
                "and Target Completion Date (%(end)s)."
            ) % {
                'timeline': line.target_date,
                'activity': activity_label,
                'start': self.start_date,
                'end': self.target_completion_date,
            }
        return False

    def _validate_timeline_dates(self, require_dates=False):
        """Validate IDP header date bounds and all activity line timelines."""
        for rec in self:
            if require_dates:
                if not rec.start_date:
                    raise ValidationError(_("Start Date is mandatory on the Development Plan."))
                if not rec.target_completion_date:
                    raise ValidationError(_("Target Completion Date is mandatory on the Development Plan."))
            plan_err = rec._get_plan_date_error()
            if plan_err:
                raise ValidationError(plan_err)
            for line in rec.line_ids:
                if not line.target_date:
                    if require_dates:
                        raise ValidationError(_(
                            "Timeline is mandatory for all Development Activities (missing on '%s')."
                        ) % (line.name or _('New Activity')))
                    continue
                line_err = rec._get_line_timeline_error(line)
                if line_err:
                    raise ValidationError(line_err)

    @api.onchange('start_date', 'target_completion_date')
    def _onchange_plan_dates(self):
        for rec in self:
            err = rec._get_plan_date_error()
            if err:
                rec.target_completion_date = False
                return {
                    'warning': {
                        'title': _('Invalid Plan Date Range'),
                        'message': err,
                    }
                }

    @api.constrains('start_date', 'target_completion_date', 'line_ids')
    def _check_timeline_dates(self):
        self._validate_timeline_dates(require_dates=False)

    def _validate_unique_line_competencies(self):
        for rec in self:
            seen = set()
            for line in rec.line_ids:
                if not line.competency_id:
                    continue
                cid = line.competency_id.id
                if cid in seen:
                    comp_name = line.competency_id.display_name or line.competency_id.name
                    raise ValidationError(_(
                        "Duplicate Goal / Competency: '%s' is already selected in another Development Activity on IDP '%s'. "
                        "Each competency can only appear once per Development Plan."
                    ) % (comp_name, rec.name or _('New')))
                seen.add(cid)

    @api.constrains('line_ids', 'state')
    def _check_development_activities(self):
        for rec in self:
            if rec.state != 'draft' and not rec.line_ids:
                raise ValidationError(_("Development Activities are mandatory. Please add at least one Development Activity to the Individual Career Development Plan."))

    def action_generate_gaps(self):
        """Automatically identify competency gaps and recommend development lines (FR-IDP-002).
        Uses the employee's latest submitted competency assessment lines as the source of truth.
        """
        for rec in self:
            if not rec.employee_id:
                raise ValidationError(_("Please ensure an Employee is selected."))

            emp = rec.employee_id
            self_assessment = rec._get_latest_rated_assessment(emp)

            if not self_assessment:
                raise ValidationError(_(
                    "No submitted competency assessment found for %s. "
                    "Please ensure the employee has submitted their competency assessment first."
                ) % emp.name)

            # Competencies already covered in other active/open IDPs
            other_idp_lines = self.env['hr.career.idp.line'].sudo().search([
                ('idp_id.employee_id', '=', emp.id),
                ('idp_id.active', '=', True),
                ('idp_id.state', 'in', ['draft', 'submitted', 'ppdd_review', 'active', 'extension_requested', 'extension_ppdd_review']),
                ('idp_id', '!=', rec.id),
            ])
            covered_in_other_idps = set(other_idp_lines.mapped('competency_id.id'))

            # Competencies already in THIS IDP
            existing_comp_ids = set(rec.line_ids.mapped('competency_id.id'))

            new_lines = []
            for aline in self_assessment.line_ids:
                comp = aline.competency_id
                if not comp:
                    continue
                if comp.id in covered_in_other_idps or comp.id in existing_comp_ids:
                    continue

                curr_lvl, req_lvl, is_gap, gap_val, _exceeds = rec._extract_assessment_line_metrics(aline)
                if req_lvl and is_gap:
                    c_name = getattr(comp, 'display_name', False) or getattr(comp, 'competency', '') or str(comp.id)
                    new_lines.append((0, 0, {
                        'competency_id': comp.id,
                        'target_gap': c_name,
                        'name': f"Improve {c_name}",
                        'activity_type': 'training_program',
                        'target_outcome': f"Achieve required proficiency level {req_lvl:.0f} (current: {curr_lvl:.2f}, gap: -{gap_val:.2f})",
                        'resource_support': 'Internal Training / Mentorship / LMS',
                    }))

            if new_lines:
                rec.with_context(skip_timeline_required_check=True).write({'line_ids': new_lines})
                rec.message_post(body=_(
                    "Gap Analysis generated %d recommended development activities from assessment %s."
                ) % (len(new_lines), self_assessment.name))
            else:
                rec.message_post(body=_("No unaddressed competency gaps found in the latest competency assessment."))
        if len(self) == 1:
            rec = self[0]
            count = len(rec.line_ids)
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Gap Analysis Completed'),
                    'message': _('Competency gap analysis evaluated successfully. %d development activities on this IDP.') % count,
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

    def action_snapshot_gaps(self):
        """
        Take a competency gap snapshot for this IDP directly from the employee's
        latest submitted competency assessment, preserving initial baseline levels.
        """
        for rec in self:
            if not rec.employee_id:
                raise UserError(_("Please ensure an Employee is selected."))

            emp = rec.employee_id
            assessment = rec._get_latest_rated_assessment(emp)
            if not assessment or not assessment.line_ids:
                rec.message_post(body=_("No submitted competency assessment found for this employee; gap snapshot skipped."))
                continue

            targeted_comp_ids = set(rec.line_ids.mapped('competency_id').ids)
            existing_gap_map = {
                g.competency_id.id: g for g in rec.gap_line_ids if g.competency_id
            }
            today = fields.Date.today()
            new_gap_vals = []
            seen_comp_ids = set()

            for aline in assessment.line_ids:
                comp = aline.competency_id
                if not comp or comp.id in seen_comp_ids:
                    continue
                if targeted_comp_ids and comp.id not in targeted_comp_ids:
                    continue
                seen_comp_ids.add(comp.id)
                curr_lvl, req_lvl, is_gap, _gap_val, _exceeds = rec._extract_assessment_line_metrics(aline)
                if not req_lvl:
                    continue
                existing = existing_gap_map.get(comp.id)
                if existing:
                    new_gap_vals.append((0, 0, {
                        'competency_id': comp.id,
                        'required_level': req_lvl,
                        'initial_level': existing.initial_level,
                        'snapshot_date': existing.snapshot_date or today,
                    }))
                elif is_gap:
                    new_gap_vals.append((0, 0, {
                        'competency_id': comp.id,
                        'required_level': req_lvl,
                        'initial_level': curr_lvl,
                        'snapshot_date': today,
                    }))

            # Clear old snapshot lines and write new ones
            rec.write({'gap_line_ids': [(5, 0, 0)] + new_gap_vals})
            count = len(new_gap_vals)
            rec.message_post(
                body=_("Competency gap snapshot updated from assessment %s: %d targeted gap(s) tracked as of %s.") % (assessment.name, count, today)
            )

    def action_submit(self):
        for rec in self:
            if not rec.line_ids:
                raise ValidationError(_("Development Activities are mandatory. Please add at least one Development Activity before submitting your Development Plan to your manager."))
            rec._validate_unique_line_competencies()
            rec._validate_timeline_dates(require_dates=True)
            for line in rec.line_ids:
                if not (line.resource_support or '').strip():
                    raise ValidationError(_(
                        "Resource / Support is mandatory for all Development Activities (missing on '%s')."
                    ) % (line.name or _('New Activity')))
            if not rec.employee_commitment_date:
                rec.employee_commitment_date = fields.Date.today()
        self.write({'state': 'submitted'})
        for rec in self:
            rec._complete_career_activities(all_users=True)
            mgr_users = rec._get_idp_approver_users(exclude_actor=True)
            rec._notify_idp_event(
                title=_('IDP Submitted for Approval'),
                notify_users=mgr_users,
                greeting_name=None,
                intro=Markup(
                    _('Individual Development Plan (<b>%s</b>) has been submitted for review and approval. '
                      'Please open it below to review and take action.')
                ) % escape(rec.name or ''),
                toast_title=_('IDP Submitted'),
                toast_message=_('Individual Development Plan (%s) has been submitted for approval.') % rec.name,
                toast_type='info',
            )
            rec._schedule_career_activity(
                mgr_users,
                summary=_('IDP Approval: %s') % rec.name,
                note=_('Individual Development Plan (%s) has been submitted for review and approval.') % rec.name,
            )
        if len(self) == 1:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Submitted Successfully'),
                    'message': _('Individual Development Plan "%s" has been submitted to your manager for review.') % self.name,
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

    def action_manager_approve(self):
        """Immediate Manager reviews and approves the plan directly, activating it."""
        is_admin = self.env.is_superuser() or self.env.user._is_admin() or self.env.user.id in (1, 2)
        current_emp = self.env.user.employee_id
        for rec in self:
            is_self = bool(
                (rec.employee_id and rec.sudo().employee_id.user_id == self.env.user) or
                (rec.employee_id and current_emp and rec.employee_id.id == current_emp.id)
            )
            if is_self and not is_admin:
                raise ValidationError(_("Maker-Checker Violation: You cannot approve your own Individual Development Plan. It must be reviewed and approved by your Direct Supervisor / Line Manager."))
            if not rec.line_ids:
                raise ValidationError(_("Development Activities are mandatory. An Individual Career Development Plan must have at least one Development Activity before approval."))
            if not rec.supervisor_feedback or not rec.supervisor_feedback.strip():
                raise ValidationError(_("Supervisor Review & Feedback is mandatory. Please provide your review and development feedback before approving this plan."))
            if not rec.supervisor_feedback_date:
                rec.supervisor_feedback_date = fields.Date.today()

            rec.write({
                'state': 'active',
                'manager_approved_by_id': self.env.user.id,
                'manager_approval_date': fields.Date.today(),
            })
            rec.line_ids.filtered(lambda l: l.status in ('pending', False)).with_context(force_write=True).write({'status': 'in_progress'})

            # Auto-snapshot competency gaps at the moment of IDP activation
            try:
                rec.action_snapshot_gaps()
            except Exception:
                pass

            rec._complete_career_activities(all_users=True)
            emp_user = rec._get_career_employee_user()
            mgr_users = rec._get_career_manager_users().filtered(lambda u: u != self.env.user)
            recipients = emp_user | mgr_users
            rec._notify_idp_event(
                title=_('IDP Approved & Active'),
                notify_users=recipients,
                greeting_name=None,
                intro=Markup(
                    _('Individual Development Plan (<b>%s</b>) has been approved and is now active. '
                      'Please open it below to track your activities.')
                ) % escape(rec.name or ''),
                highlight_label=_('Feedback:') if rec.supervisor_feedback else None,
                highlight_text=rec.supervisor_feedback if rec.supervisor_feedback else None,
                highlight_tone='success',
                toast_title=_('IDP Approved & Active'),
                toast_message=_('Individual Development Plan (%s) has been approved and is now active.') % rec.name,
                toast_type='success',
            )
            rec._schedule_career_activity(
                emp_user,
                summary=_('IDP Active: %s') % rec.name,
                note=_('Individual Development Plan (%s) has been approved and is now active.') % rec.name,
            )
        if len(self) == 1:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Approved Successfully'),
                    'message': _('Individual Development Plan "%s" has been approved and activated.') % self.name,
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

    def action_manager_return_to_draft(self):
        """Manager returns plan to draft for employee revision."""
        for rec in self:
            prev_state = rec.state
            rec.write({'state': 'draft', 'proof_submitted': False})
            rec._complete_career_activities(all_users=True)
            # Do not send notifications if the IDP was already in Draft.
            if prev_state == 'draft':
                continue
            emp_user = rec._get_career_employee_user()
            rec._notify_idp_event(
                title=_('IDP Returned for Revision'),
                notify_users=emp_user,
                greeting_name=None,
                intro=Markup(
                    _('Submitted Individual Development Plan (<b>%s</b>) has been returned for updates. '
                      'Please revise and resubmit when ready.')
                ) % escape(rec.name or ''),
                highlight_label=_('Feedback:') if rec.supervisor_feedback else None,
                highlight_text=rec.supervisor_feedback if rec.supervisor_feedback else None,
                highlight_tone='warning',
                toast_title=_('IDP Returned for Revision'),
                toast_message=_('Individual Development Plan (%s) has been returned for updates.') % rec.name,
                toast_type='warning',
            )
            rec._schedule_career_activity(
                emp_user,
                summary=_('IDP Revision Needed: %s') % rec.name,
                note=_('Individual Development Plan (%s) was returned for revision.%s') % (
                    rec.name,
                    f"\nFeedback: {rec.supervisor_feedback}" if rec.supervisor_feedback else ""),
            )
        if len(self) == 1:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Returned to Draft'),
                    'message': _('Individual Development Plan "%s" has been returned to draft for revision.') % self.name,
                    'type': 'warning',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

    def action_ppdd_approve(self):
        """PPDD Officer / Manager gives final approval and activates the plan."""
        is_admin = self.env.is_superuser() or self.env.user._is_admin() or self.env.user.id in (1, 2)
        current_emp = self.env.user.employee_id
        is_ppdd_group = (
            self.env.user.has_group('hr_employee_custom.group_career_path_officer') or
            self.env.user.has_group('hr_employee_custom.group_career_path_admin') or
            is_admin
        )
        if not is_ppdd_group:
            raise ValidationError(_("Security Restriction: Only PPDD Officers or PPDD Managers can give final approval and activate this plan."))

        for rec in self:
            is_self = bool(
                (rec.employee_id and rec.sudo().employee_id.user_id == self.env.user) or
                (rec.employee_id and current_emp and rec.employee_id.id == current_emp.id)
            )
            if is_self and not is_admin:
                raise ValidationError(_("Maker-Checker Violation: You cannot give final PPDD approval to your own Development Plan."))

            # Maker-Checker Violation: Line Manager who endorsed or supervises the plan cannot activate it as PPDD
            is_endorsing_mgr = bool(
                (rec.manager_approved_by_id and rec.manager_approved_by_id == self.env.user) or
                (rec.manager_id and rec.sudo().manager_id.user_id == self.env.user) or
                (rec.employee_id and rec.sudo().employee_id.parent_id and rec.sudo().employee_id.parent_id.user_id == self.env.user)
            )
            if is_endorsing_mgr and not is_admin:
                raise ValidationError(_("Maker-Checker Violation: As the Line Manager who endorsed this plan, you cannot also activate it as PPDD. Final activation must be performed by an independent PPDD reviewer."))

            rec.write({
                'state': 'active',
                'ppdd_approved_by_id': self.env.user.id,
                'ppdd_approval_date': fields.Date.today(),
            })
            rec.line_ids.filtered(lambda l: l.status in ('pending', False)).with_context(force_write=True).write({'status': 'in_progress'})

            # Auto-snapshot competency gaps at the moment of IDP activation
            try:
                rec.action_snapshot_gaps()
            except Exception:
                pass  # Non-blocking: snapshot failure must not block approval

            rec._complete_career_activities(all_users=True)
            emp_user = rec._get_career_employee_user()
            mgr_users = rec._get_career_manager_users().filtered(lambda u: u != self.env.user)
            recipients = emp_user | mgr_users
            rec._notify_idp_event(
                title=_('IDP Approved & Active'),
                notify_users=recipients,
                greeting_name=None,
                intro=Markup(
                    _('Individual Development Plan (<b>%s</b>) has received final approval and is now active.')
                ) % escape(rec.name or ''),
                highlight_label=_('Comments:') if rec.ppdd_comments else None,
                highlight_text=rec.ppdd_comments if rec.ppdd_comments else None,
                highlight_tone='success',
                toast_title=_('IDP Approved'),
                toast_message=_('Individual Development Plan (%s) has received final approval and is now active.') % rec.name,
                toast_type='success',
            )
            rec._schedule_career_activity(
                emp_user,
                summary=_('IDP Active: %s') % rec.name,
                note=_('Individual Development Plan (%s) has been approved and is now active.') % rec.name,
            )
        if len(self) == 1:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('PPDD Approved Successfully'),
                    'message': _('Individual Development Plan "%s" has received final PPDD approval and is now active.') % self.name,
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

    def action_ppdd_return_to_manager(self):
        """PPDD returns plan for manager review / revision."""
        is_admin = self.env.is_superuser() or self.env.user._is_admin() or self.env.user.id in (1, 2)
        is_ppdd_group = (
            self.env.user.has_group('hr_employee_custom.group_career_path_officer') or
            self.env.user.has_group('hr_employee_custom.group_career_path_admin') or
            is_admin
        )
        if not is_ppdd_group:
            raise ValidationError(_("Security Restriction: Only PPDD Officers or PPDD Managers can return plans to the manager."))

        for rec in self:
            is_self = bool(
                (rec.employee_id and rec.sudo().employee_id.user_id == self.env.user) or
                (rec.employee_id and self.env.user.employee_id and rec.employee_id.id == self.env.user.employee_id.id)
            )
            if is_self and not is_admin:
                raise ValidationError(_("Maker-Checker Violation: You cannot return your own Development Plan."))

            rec.write({'state': 'submitted'})
            rec._complete_career_activities(all_users=True)
            emp_user = rec._get_career_employee_user()
            mgr_users = rec._get_idp_approver_users(exclude_actor=True)
            recipients = mgr_users | emp_user
            rec._notify_idp_event(
                title=_('IDP Returned for Review'),
                notify_users=recipients,
                greeting_name=None,
                intro=Markup(
                    _('Individual Development Plan (<b>%s</b>) has been returned by PPDD for manager review and updates.')
                ) % escape(rec.name or ''),
                highlight_label=_('Comments:') if rec.ppdd_comments else None,
                highlight_text=rec.ppdd_comments if rec.ppdd_comments else None,
                highlight_tone='warning',
                toast_title=_('IDP Returned for Review'),
                toast_message=_('Individual Development Plan (%s) has been returned for manager review.') % rec.name,
                toast_type='warning',
            )
            rec._schedule_career_activity(
                mgr_users,
                summary=_('IDP Returned for Review: %s') % rec.name,
                note=_('Individual Development Plan (%s) was returned for manager review.%s') % (
                    rec.name,
                    f"\nComments: {rec.ppdd_comments}" if rec.ppdd_comments else ""),
            )
        if len(self) == 1:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Returned for Review'),
                    'message': _('Individual Development Plan "%s" has been returned for manager review.') % self.name,
                    'type': 'warning',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

    def action_activate(self):
        """Backward compatibility wrapper: routes to manager endorsement or PPDD final approval."""
        for rec in self:
            if rec.state == 'submitted':
                return rec.action_manager_approve()
            elif rec.state == 'ppdd_review':
                return rec.action_ppdd_approve()

    # LMS/KMS / Other External Training & Certificate helpers
    has_other_training = fields.Boolean(
        compute='_compute_has_other_training',
        string='Has Other Training',
    )
    has_award_proof = fields.Boolean(
        compute='_compute_has_award_proof',
        string='Has Award / Certificate Proof',
    )
    proof_submitted = fields.Boolean(
        string='Proof Submitted to Manager',
        default=False,
        copy=False,
        readonly=True,
        tracking=True,
    )

    @api.depends('line_ids.activity_type', 'line_ids.is_other_resource')
    def _compute_has_other_training(self):
        for rec in self:
            rec.has_other_training = any(
                l.activity_type == 'training_program' and l.is_other_resource
                for l in rec.line_ids
            )

    @api.depends('line_ids.activity_type', 'line_ids.is_other_resource', 'line_ids.award_id')
    def _compute_has_award_proof(self):
        for rec in self:
            rec.has_award_proof = any(
                l.award_id or (l.activity_type == 'training_program' and l.is_other_resource)
                for l in rec.line_ids
            )

    def action_submit_proof_to_manager(self):
        """Employee notifies their manager that Awards Received certificates have been linked."""
        for rec in self:
            if rec.state != 'active':
                raise ValidationError(_("Proof can only be submitted while the Development Plan is Active / In Progress."))
            other_lines = rec.line_ids.filtered(
                lambda l: l.activity_type == 'training_program' and l.is_other_resource
            )
            for line in other_lines:
                line_label = line.name or line.resource_support or _('Other Training')
                if not line.award_id:
                    raise ValidationError(_(
                        "Please select your Award / Certificate record for '%s' before submitting to your manager."
                    ) % line_label)
                if not getattr(line.award_id, 'certificate_document', False):
                    raise ValidationError(_(
                        "The selected Award / Certificate '%(award)s' for '%(activity)s' has no attached certificate file yet."
                    ) % {'award': line.award_id.display_name, 'activity': line_label})

            award_lines = rec.line_ids.filtered(lambda l: l.award_id)
            if not other_lines and not award_lines:
                raise ValidationError(_(
                    "Please select at least one Award / Certificate record before submitting proof to your manager."
                ))
            for line in award_lines:
                if not getattr(line.award_id, 'certificate_document', False):
                    line_label = line.name or line.resource_support or _('Activity')
                    raise ValidationError(_(
                        "The selected Award / Certificate '%(award)s' for '%(activity)s' has no attached certificate file yet."
                    ) % {'award': line.award_id.display_name, 'activity': line_label})

            rec.sudo().write({'proof_submitted': True})
            mgr_users = rec._get_career_manager_users()
            if mgr_users:
                rec._notify_idp_event(
                    title=_('IDP Certificate Submitted for Review'),
                    notify_users=mgr_users,
                    greeting_name=None,
                    intro=Markup(
                        _('%(emp)s has linked completion certificate(s) from Awards Received on IDP (<b>%(idp)s</b>). '
                          'Please review the attached file(s) and mark as Completed when verified.')
                    ) % {'emp': escape(rec.employee_id.name or ''), 'idp': escape(rec.name or '')},
                    toast_title=_('Proof Submitted'),
                    toast_message=_('Certificate proof submitted to manager for IDP %s.') % rec.name,
                    toast_type='success',
                )
        if len(self) == 1:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Submitted to Manager'),
                    'message': _('Your linked certificate(s) have been submitted for manager verification.'),
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                },
            }
        return True

    def action_complete(self):
        is_admin = self.env.is_superuser() or self.env.user._is_admin() or self.env.user.id in (1, 2)
        current_emp = self.env.user.employee_id
        for rec in self:
            # Maker-Checker Rule: Employee cannot self-complete their own IDP
            is_self = bool(
                (rec.employee_id and rec.sudo().employee_id.user_id == self.env.user) or
                (rec.employee_id and current_emp and rec.employee_id.id == current_emp.id)
            )
            if is_self and not is_admin:
                raise ValidationError(_("Maker-Checker Violation: You cannot mark your own Individual Development Plan as Completed. Only your Direct Supervisor / Line Manager or HR can verify and complete your IDP."))
            if not rec.target_completion_date:
                raise ValidationError(_("Target Completion Date is required before marking this Individual Development Plan as Completed."))
            today = fields.Date.context_today(rec)
            if today < rec.target_completion_date:
                raise ValidationError(_(
                    "Individual Development Plan '%(name)s' cannot be marked as Completed before its Target Completion Date (%(end_date)s). Today is %(today)s."
                ) % {
                    'name': rec.name,
                    'end_date': rec.target_completion_date,
                    'today': today,
                })
            if not rec.supervisor_feedback or not rec.supervisor_feedback.strip():
                raise ValidationError(_("Supervisor Review & Feedback is mandatory. Please provide supervisor feedback before completing this development plan."))
            for line in rec.line_ids.filtered(lambda l: l.activity_type == 'training_program' and l.is_other_resource):
                line._check_other_training_proof()
            rec.line_ids.filtered(lambda l: l.status != 'completed').with_context(force_write=True).write({
                'status': 'completed',
                'completion_date': fields.Date.context_today(self)
            })
            rec.write({'state': 'completed'})
            targeted_comp_ids = set(rec.line_ids.mapped('competency_id').ids)
            if not rec.gap_line_ids or (targeted_comp_ids and set(rec.gap_line_ids.mapped('competency_id').ids) != targeted_comp_ids):
                try:
                    rec.action_snapshot_gaps()
                except Exception:
                    pass

            rec._complete_career_activities(all_users=True)
            emp_user = rec._get_career_employee_user()
            mgr_users = rec._get_career_manager_users().filtered(lambda u: u != self.env.user)
            recipients = emp_user | mgr_users
            rec._notify_idp_event(
                title=_('IDP Completed'),
                notify_users=recipients,
                greeting_name=None,
                intro=Markup(
                    _('Individual Development Plan (<b>%s</b>) has been verified and marked as completed.')
                ) % escape(rec.name or ''),
                highlight_label=_('Feedback:') if rec.supervisor_feedback else None,
                highlight_text=rec.supervisor_feedback if rec.supervisor_feedback else None,
                highlight_tone='success',
                toast_title=_('IDP Completed'),
                toast_message=_('Individual Development Plan (%s) has been marked as completed.') % rec.name,
                toast_type='success',
            )
            rec._schedule_career_activity(
                emp_user,
                summary=_('IDP Completed: %s') % rec.name,
                note=_('Individual Development Plan (%s) has been marked as completed.') % rec.name,
            )
        if len(self) == 1:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Completed Successfully'),
                    'message': _('Individual Development Plan "%s" has been marked as Completed.') % self.name,
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }
        
    def action_cancel(self):
        """Deprecated: IDP cancellation is not part of the career development workflow."""
        raise UserError(_("Individual Development Plans cannot be cancelled."))

    def action_request_extension_wizard(self):
        """Open the extension request wizard for the employee."""
        self.ensure_one()
        return {
            'name': _('Request Completion Date Extension'),
            'type': 'ir.actions.act_window',
            'res_model': 'hr.career.idp.extension.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_idp_id': self.id,
            }
        }

    def action_manager_approve_extension(self):
        """Immediate Manager reviews and approves the proposed completion date extension directly."""
        is_admin = self.env.is_superuser() or self.env.user._is_admin() or self.env.user.id in (1, 2)
        current_emp = self.env.user.employee_id
        for rec in self:
            is_self = bool(
                (rec.employee_id and rec.sudo().employee_id.user_id == self.env.user) or
                (rec.employee_id and current_emp and rec.employee_id.id == current_emp.id)
            )
            if is_self and not is_admin:
                raise ValidationError(_("Maker-Checker Violation: You cannot approve your own completion date extension request."))

            if not rec.proposed_completion_date:
                raise ValidationError(_("No proposed completion date found to approve."))

            old_date = rec.target_completion_date
            new_date = rec.proposed_completion_date
            days_added = (new_date - (old_date or fields.Date.today())).days
            new_count = rec.extension_count + 1
            ext_reason = rec.extension_reason or ''

            rec_sudo = rec.sudo()
            emp = rec_sudo.employee_id
            # Log to extension history
            self.env['hr.career.idp.extension.log'].create({
                'idp_id': rec.id,
                'previous_date': old_date,
                'new_date': new_date,
                'days_added': days_added,
                'reason': ext_reason,
                'requested_by_id': emp.user_id.id if emp and emp.user_id else self.env.user.id,
                'manager_approved_by_id': self.env.user.id,
                'manager_approval_date': fields.Datetime.now(),
                'manager_feedback': rec.extension_manager_feedback or '',
                'approved_by_id': self.env.user.id,
                'approval_date': fields.Datetime.now(),
            })

            rec.write({
                'target_completion_date': new_date,
                'proposed_completion_date': False,
                'extension_reason': False,
                'extension_count': new_count,
                'extension_manager_approved_by_id': self.env.user.id,
                'extension_manager_approval_date': fields.Datetime.now(),
                'state': 'active',
            })

            rec._complete_career_activities(all_users=True)
            emp_user = rec._get_career_employee_user()
            mgr_users = rec._get_career_manager_users().filtered(lambda u: u != self.env.user)
            recipients = emp_user | mgr_users
            rec._notify_idp_event(
                title=_('IDP Extension Approved'),
                notify_users=recipients,
                greeting_name=None,
                intro=Markup(
                    _('Your completion date extension request on Individual Development Plan (<b>%s</b>) has been approved (new date: <b>%s</b>).')
                ) % (escape(rec.name or ''), escape(str(new_date))),
                highlight_label=_('Remarks:') if rec.extension_manager_feedback else None,
                highlight_text=rec.extension_manager_feedback if rec.extension_manager_feedback else None,
                highlight_tone='success',
                toast_title=_('IDP Extension Approved'),
                toast_message=_('Completion date extension on IDP (%s) has been approved.') % rec.name,
                toast_type='success',
            )
            rec._schedule_career_activity(
                emp_user,
                summary=_('IDP Extension Approved: %s') % rec.name,
                note=_('Completion date extension on IDP (%s) approved. New Target Date: %s.') % (
                    rec.name, new_date),
            )
        if len(self) == 1:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Extension Approved'),
                    'message': _('Completion date extension approved for IDP "%s". New target date: %s.') % (self.name, self.target_completion_date),
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

    def action_ppdd_approve_extension(self):
        """PPDD reviews comments and grants final approval for the completion date extension."""
        is_admin = self.env.is_superuser() or self.env.user._is_admin() or self.env.user.id in (1, 2)
        current_emp = self.env.user.employee_id
        is_ppdd_group = (
            self.env.user.has_group('hr_employee_custom.group_career_path_officer') or
            self.env.user.has_group('hr_employee_custom.group_career_path_admin') or
            is_admin
        )
        if not is_ppdd_group:
            raise ValidationError(_("Security Restriction: Only PPDD Officers or PPDD Managers can grant final extension approval."))

        for rec in self:
            is_self = bool(
                (rec.employee_id and rec.sudo().employee_id.user_id == self.env.user) or
                (rec.employee_id and current_emp and rec.employee_id.id == current_emp.id)
            )
            if is_self and not is_admin:
                raise ValidationError(_("Maker-Checker Violation: You cannot approve your own completion date extension request."))

            # Maker-Checker: Line Manager who endorsed extension cannot approve as PPDD
            is_endorsing_mgr = bool(
                (rec.extension_manager_approved_by_id and rec.extension_manager_approved_by_id == self.env.user) or
                (rec.manager_id and rec.sudo().manager_id.user_id == self.env.user) or
                (rec.employee_id and rec.sudo().employee_id.parent_id and rec.sudo().employee_id.parent_id.user_id == self.env.user)
            )
            if is_endorsing_mgr and not is_admin:
                raise ValidationError(_("Maker-Checker Violation: As the Line Manager who endorsed this extension, you cannot also give final PPDD approval."))

            if not rec.proposed_completion_date:
                raise ValidationError(_("No proposed completion date found to approve."))

            old_date = rec.target_completion_date
            new_date = rec.proposed_completion_date
            days_added = (new_date - (old_date or fields.Date.today())).days
            new_count = rec.extension_count + 1
            ext_reason = rec.extension_reason or ''

            rec_sudo = rec.sudo()
            emp = rec_sudo.employee_id
            # Log to extension history with dual approval details
            self.env['hr.career.idp.extension.log'].create({
                'idp_id': rec.id,
                'previous_date': old_date,
                'new_date': new_date,
                'days_added': days_added,
                'reason': ext_reason,
                'requested_by_id': emp.user_id.id if emp and emp.user_id else self.env.user.id,
                'manager_approved_by_id': rec.extension_manager_approved_by_id.id or self.env.user.id,
                'manager_approval_date': rec.extension_manager_approval_date or fields.Datetime.now(),
                'manager_feedback': rec.extension_manager_feedback or '',
                'ppdd_approved_by_id': self.env.user.id,
                'ppdd_approval_date': fields.Datetime.now(),
                'ppdd_comments': rec.extension_ppdd_comments or '',
                'approved_by_id': self.env.user.id,
                'approval_date': fields.Datetime.now(),
            })

            rec.write({
                'target_completion_date': new_date,
                'proposed_completion_date': False,
                'extension_reason': False,
                'extension_count': new_count,
                'extension_ppdd_approved_by_id': self.env.user.id,
                'extension_ppdd_approval_date': fields.Datetime.now(),
                'state': 'active',
            })

            rec._complete_career_activities(all_users=True)
            emp_user = rec._get_career_employee_user()
            mgr_users = rec._get_career_manager_users().filtered(lambda u: u != self.env.user)
            recipients = emp_user | mgr_users
            rec._notify_idp_event(
                title=_('IDP Extension Approved'),
                notify_users=recipients,
                greeting_name=None,
                intro=Markup(
                    _('Your completion date extension request on Individual Development Plan (<b>%s</b>) has received final approval (new date: <b>%s</b>).')
                ) % (escape(rec.name or ''), escape(str(new_date))),
                highlight_label=_('Comments:') if rec.extension_ppdd_comments else None,
                highlight_text=rec.extension_ppdd_comments if rec.extension_ppdd_comments else None,
                highlight_tone='success',
                toast_title=_('IDP Extension Approved'),
                toast_message=_('Completion date extension on IDP (%s) has been approved.') % rec.name,
                toast_type='success',
            )
            rec._schedule_career_activity(
                emp_user,
                summary=_('IDP Extension Approved: %s') % rec.name,
                note=_('Completion date extension on IDP (%s) approved. New Target Date: %s.') % (
                    rec.name, new_date),
            )
        if len(self) == 1:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('PPDD Extension Approved'),
                    'message': _('Completion date extension approved by PPDD for IDP "%s". New target date: %s.') % (self.name, self.target_completion_date),
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                }
            }

    def action_ppdd_reject_extension_wizard(self):
        """Open the extension rejection wizard for PPDD."""
        return self.action_reject_extension_wizard()

    def action_approve_extension(self):
        """Backward compatibility wrapper: routes to manager endorsement or PPDD final approval."""
        for rec in self:
            if rec.state == 'extension_requested':
                rec.action_manager_approve_extension()
            elif rec.state == 'extension_ppdd_review':
                rec.action_ppdd_approve_extension()

    def action_reject_extension_wizard(self):
        """Open the extension rejection wizard for the reviewing manager or PPDD."""
        self.ensure_one()
        return {
            'name': _('Decline Extension Request'),
            'type': 'ir.actions.act_window',
            'res_model': 'hr.career.idp.extension.reject.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_idp_id': self.id,
            }
        }

    def unlink(self):
        return self._career_soft_delete_or_unlink(
            _('Individual Development Plan'),
            lambda recs: super(HrCareerIdp, recs.sudo()).unlink(),
        )

    @api.model
    def action_export_excel(self, domain=None, visible_fields=None, include_summary=None):
        """Export filtered IDP records to a styled Bunna Bank Excel report."""
        from .hr_career_excel_export import export_idp_excel_file
        return export_idp_excel_file(
            self.env,
            domain=domain,
            visible_fields=visible_fields,
            include_summary=include_summary,
        )

    @api.model
    def action_open_employees_without_idp(self):
        """Open the list of active employees who do not have an Individual Development Plan."""
        idp_emp_ids = self.sudo().search([]).mapped('employee_id.id')
        v_list = self.env.ref('hr_employee_custom.view_employee_without_idp_list', raise_if_not_found=False)
        v_search = self.env.ref('hr_employee_custom.view_employee_without_idp_search', raise_if_not_found=False)
        v_list_id = v_list.id if v_list else False
        v_search_id = v_search.id if v_search else False

        return {
            'name': _('Employees Without Development Plan'),
            'type': 'ir.actions.act_window',
            'res_model': 'hr.employee',
            'view_mode': 'list,form',
            'views': [[v_list_id, 'list'], [False, 'form']],
            'view_id': v_list_id,
            'search_view_id': [v_search_id, 'hr.employee.without.idp.search'] if v_search_id else False,
            'domain': [('active', '=', True), ('id', 'not in', idp_emp_ids)],
            'target': 'current',
            'context': {
                'create': False,
                'search_view_id': v_search_id,
                'search_default_filter_active': 1,
            },
        }

    @api.model
    def action_open_all_idps(self):
        """Navigate back to All Development Plans."""
        return self.action_open_all_idps_with_filter('all')

    @api.model
    def action_open_all_idps_with_filter(self, filter_name='all'):
        """Navigate back to All Development Plans with a specific filter."""
        try:
            action = self.env["ir.actions.actions"]._for_xml_id("hr_employee_custom.action_all_career_idp")
        except Exception:
            action = self.env.ref('hr_employee_custom.action_all_career_idp').read()[0]
        ctx = dict(self.env.context or {})
        raw_ctx = action.get('context')
        if isinstance(raw_ctx, str):
            try:
                from odoo.tools.safe_eval import safe_eval
                raw_ctx = safe_eval(raw_ctx)
            except Exception:
                raw_ctx = {}
        if isinstance(raw_ctx, dict):
            ctx.update(raw_ctx)
        for k in list(ctx.keys()):
            if k.startswith('search_default_idp_'):
                del ctx[k]
        if filter_name and filter_name != 'all':
            ctx[f'search_default_{filter_name}'] = 1
        action['context'] = ctx
        action['target'] = 'current'
        return action



class HrCareerIdpLine(models.Model):
    """
    A specific development activity within an IDP to close a competency gap.
    """
    _name = 'hr.career.idp.line'
    _description = 'IDP Activity Line'

    idp_id = fields.Many2one('hr.career.idp', string='IDP Reference', required=True, ondelete='cascade')
    target_gap = fields.Char(string='Target Gap / Competency')
    
    # 1. Goal/Competency
    #competency_id = fields.Many2one('recruitment.competency', string='Goal / Competency')
    # 1. Goal/Competency
    competency_id = fields.Many2one('competency.competency', string='Goal / Competency', ondelete='set null')
    # 2. Development Methods
    activity_type = fields.Selection([
        ('coaching', 'Coaching'),
        ('mentoring', 'Mentoring'),
        ('job_rotation', 'Job Rotation'),
        ('acting_assignment', 'Acting Assignment'),
        ('stretch_assignment', 'Stretch Assignment'),
        ('training_program', 'Formal Training Program'),
        ('certification', 'Certification'),
        ('learning_activity', 'General Learning Activity'),
    ], string='Development Method', required=True, default='training_program')
    
    # 3. Milestone / Activity
    name = fields.Char(string='Milestone / Activity', required=True)
    
    # 4. Target
    target_outcome = fields.Char(string='Target', help='Target outcome, objective, or measure of success')
    
    # 5. Timeline
    target_date = fields.Date(string='Timeline')
    
    # 6. Resource / Support
    resource_support = fields.Char(string='Resource / Support', help='Resources, budget, systems, or mentor support required')
    is_other_resource = fields.Boolean(
        string='Other',
        default=False,
        help='When checked under Formal Training Program, Resource / Support accepts custom text instead of an LMS Course.',
    )

    idp_employee_id = fields.Many2one(
        'hr.employee',
        related='idp_id.employee_id',
        string='IDP Employee',
    )
    award_id = fields.Many2one(
        'hr.awards',
        string='Award / Certificate',
        domain="['|', ('employee_id', '=', idp_employee_id), ('employee_name', '=', idp_employee_id)]",
        ondelete='set null',
        help='Certificate or award record uploaded under Employee Master -> Awards Received.',
    )
    award_attachment = fields.Binary(
        compute='_compute_award_attachment_fields',
        string='Certificate File',
        attachment=False,
        readonly=True,
    )
    award_attachment_filename = fields.Char(
        compute='_compute_award_attachment_fields',
        string='Certificate Filename',
        readonly=True,
    )

    @api.depends('award_id')
    def _compute_award_attachment_fields(self):
        for rec in self:
            award = rec.sudo().award_id if rec.award_id else False
            rec.award_attachment = getattr(award, 'certificate_document', False) if award else False
            rec.award_attachment_filename = getattr(award, 'certificate_filename', False) if award else False
    award_institution = fields.Char(
        related='award_id.institution_name',
        string='Institution',
        readonly=True,
    )
    award_date = fields.Date(
        related='award_id.date_awarded',
        string='Award Date',
        readonly=True,
    )

    _OTHER_RESOURCE_TYPES = ('training_program', 'mentoring', 'document_sop', 'digital_library')
    _REL_RESOURCE_FIELDS = ('lms_course_id', 'mentoring_id', 'kms_document_id', 'digital_library_id')

    @api.onchange('activity_type')
    def _onchange_activity_type_other_resource(self):
        for rec in self:
            if rec.activity_type not in self._OTHER_RESOURCE_TYPES:
                rec.is_other_resource = False

    @api.onchange('is_other_resource')
    def _onchange_is_other_resource(self):
        for rec in self:
            if rec.activity_type not in self._OTHER_RESOURCE_TYPES:
                rec.is_other_resource = False
                continue
            if rec.is_other_resource:
                had_rel = False
                for rel_field in self._REL_RESOURCE_FIELDS:
                    if rel_field in rec._fields and rec[rel_field]:
                        rec[rel_field] = False
                        had_rel = True
                if had_rel:
                    rec.resource_support = False
                if 'lms_kms_progress' in rec._fields:
                    rec.lms_kms_progress = 0.0
                if 'lms_kms_sync_status' in rec._fields:
                    rec.lms_kms_sync_status = False
            else:
                rec.resource_support = False
                if 'lms_kms_progress' in rec._fields:
                    rec.lms_kms_progress = 0.0
                if 'lms_kms_sync_status' in rec._fields:
                    rec.lms_kms_sync_status = False

    @api.model_create_multi
    def create(self, vals_list):
        rel_fields = [f for f in self._REL_RESOURCE_FIELDS if f in self._fields]
        is_admin = (
            self.env.su
            or self.env.is_superuser()
            or self.env.user._is_admin()
            or self.env.user.id in (1, 2)
            or self.env.user.has_group('hr.group_hr_manager')
            or self.env.user.has_group('hr_employee_custom.group_career_path_admin')
        )
        for vals in vals_list:
            if not is_admin and vals.get('idp_id'):
                idp = self.env['hr.career.idp'].sudo().browse(vals['idp_id'])
                if idp.exists():
                    if idp.state == 'completed':
                        raise ValidationError(_("Cannot add development activities to a Completed Development Plan."))
                    if idp.state != 'draft' and not idp.is_manager_user:
                        raise ValidationError(_("Employees cannot add new development activities after the IDP has been submitted or approved."))
            if vals.get('activity_type', 'training_program') not in self._OTHER_RESOURCE_TYPES:
                vals['is_other_resource'] = False
            if vals.get('is_other_resource'):
                for rel_field in rel_fields:
                    vals[rel_field] = False
        return super().create(vals_list)

    def write(self, vals):
        rel_fields = [f for f in self._REL_RESOURCE_FIELDS if f in self._fields]
        vals_to_write = dict(vals)

        if 'activity_type' in vals_to_write:
            if vals_to_write['activity_type'] not in self._OTHER_RESOURCE_TYPES:
                vals_to_write['is_other_resource'] = False

        if vals_to_write.get('is_other_resource'):
            for rel_field in rel_fields:
                vals_to_write[rel_field] = False

        is_admin = (
            self.env.su
            or self.env.is_superuser()
            or self.env.user._is_admin()
            or self.env.user.id in (1, 2)
            or self.env.user.has_group('hr.group_hr_manager')
            or self.env.user.has_group('hr_employee_custom.group_career_path_admin')
        )
        if not is_admin and not self.env.context.get('force_write'):
            plan_fields = {
                'competency_id', 'activity_type', 'name', 'target_outcome',
                'target_date', 'resource_support', 'is_other_resource', 'target_gap',
            }
            changed_plan = plan_fields.intersection(vals_to_write)
            for rec in self:
                idp = rec.idp_id
                if not idp:
                    continue
                if idp.state == 'completed':
                    raise ValidationError(_("Completed Development Plan activities cannot be modified."))
                if changed_plan and idp.state != 'draft':
                    raise ValidationError(_(
                        "Approved or submitted development activity plan details cannot be edited. Only certificate selection or feedback is allowed."
                    ))
                if 'award_id' in vals_to_write:
                    if idp.state != 'active':
                        raise ValidationError(_("Award / Certificate can only be linked while the IDP is Active / In Progress."))
                    if not idp.is_owner:
                        raise ValidationError(_("Only the employee can select and submit the Award / Certificate for verification."))
                    if idp.proof_submitted:
                        raise ValidationError(_("Proof has already been submitted to your manager and can no longer be edited."))
                if ('supervisor_feedback' in vals_to_write or 'status' in vals_to_write or 'completion_date' in vals_to_write) and not idp.is_manager_user:
                    raise ValidationError(_("Only your reviewing manager can update Supervisor Feedback or line completion status."))

        prev_awards = {rec.id: rec.award_id.id for rec in self} if 'award_id' in vals_to_write else {}
        res = super().write(vals_to_write)
        if prev_awards:
            changed_idps = (
                self.filtered(lambda r: r.award_id.id != prev_awards.get(r.id))
                .mapped('idp_id')
                .filtered('proof_submitted')
            )
            if changed_idps:
                changed_idps.sudo().write({'proof_submitted': False})
        return res

    def unlink(self):
        is_admin = (
            self.env.su
            or self.env.is_superuser()
            or self.env.user._is_admin()
            or self.env.user.id in (1, 2)
            or self.env.user.has_group('hr.group_hr_manager')
            or self.env.user.has_group('hr_employee_custom.group_career_path_admin')
        )
        if not is_admin:
            for rec in self:
                if rec.idp_id and rec.idp_id.state != 'draft':
                    raise ValidationError(_("Development activity lines cannot be deleted after the IDP has been submitted or approved."))
        return super().unlink()
    
    # 7. Progress / Status
    status = fields.Selection([
        ('pending', 'Pending'),
        ('in_progress', 'In Progress'),
        ('completed', 'Completed')
    ], string='Progress / Status', default='pending')
    
    is_overdue = fields.Boolean(
        string='Overdue',
        compute='_compute_is_overdue',
        store=True,
        index=True,
        help="Indicates whether this milestone is past its target date and not yet completed."
    )

    @api.depends('target_date', 'status')
    def _compute_is_overdue(self):
        today = fields.Date.today()
        for rec in self:
            rec.is_overdue = bool(rec.target_date and rec.target_date < today and rec.status != 'completed')
    
    # 8. Employee Commitment
    employee_commitment = fields.Text(string='Employee Commitment', help='Employee personal commitment, planned approach, and reflections')
    
    # 9. Supervisor Feedback
    supervisor_feedback = fields.Text(string='Supervisor Feedback', help="Manager's evaluation and milestone feedback")
    
    completion_date = fields.Date(string='Completion Date')
    notes = fields.Text(string='Notes/Details')

    idp_state = fields.Selection(related='idp_id.state', string="IDP Status")
    idp_proof_submitted = fields.Boolean(related='idp_id.proof_submitted', string="Proof Submitted", readonly=True)
    is_manager = fields.Boolean(compute='_compute_is_manager', string="Is Manager")
    is_owner = fields.Boolean(related='idp_id.is_owner', string="Is Owner")

    # IDs of competencies where the employee has a gap vs the target role â€”
    # used as a domain on competency_id so the dropdown only shows gap items.
    gap_competency_ids = fields.Many2many(
        'competency.competency',
        compute='_compute_gap_competency_ids',
        string='Gap Competencies',
    )

    @api.depends('idp_id.employee_id', 'idp_id.line_ids.competency_id')
    def _compute_gap_competency_ids(self):
        for rec in self:
            gap_ids = []
            idp = rec.idp_id
            if idp and idp.employee_id and 'competency.assessment' in self.env:
                assessment = idp._get_latest_rated_assessment(idp.employee_id)
                if assessment and assessment.line_ids:
                    # Find competencies already covered by OTHER active/open IDPs for this employee
                    idp_db_id = idp._origin.id if idp._origin else (idp.id if isinstance(idp.id, int) else 0)
                    other_domain = [
                        ('idp_id.employee_id', '=', idp.employee_id.id),
                        ('idp_id.active', '=', True),
                        ('idp_id.state', 'in', ['draft', 'submitted', 'ppdd_review', 'active', 'extension_requested', 'extension_ppdd_review']),
                    ]
                    if idp_db_id:
                        other_domain.append(('idp_id', '!=', idp_db_id))
                    other_idp_lines = self.env['hr.career.idp.line'].sudo().search(other_domain)
                    covered_in_other_idps = set(other_idp_lines.mapped('competency_id.id'))

                    # Also exclude competencies already chosen on other lines of THIS IDP
                    rec_key = rec._origin.id if rec._origin else rec.id
                    used_in_this_idp = set()
                    for other_line in idp.line_ids:
                        if not other_line.competency_id:
                            continue
                        other_key = other_line._origin.id if other_line._origin else other_line.id
                        if (rec_key and other_key == rec_key) or other_line == rec:
                            continue
                        used_in_this_idp.add(other_line.competency_id.id)

                    for aline in assessment.line_ids:
                        comp = aline.competency_id
                        if not comp or comp.id in covered_in_other_idps or comp.id in used_in_this_idp:
                            continue
                        _curr_lvl, req_lvl, is_gap, _gap_val, _exceeds = idp._extract_assessment_line_metrics(aline)
                        if req_lvl and is_gap:
                            gap_ids.append(comp.id)
            rec.gap_competency_ids = [(6, 0, gap_ids)]

    @api.onchange('competency_id')
    def _onchange_unique_competency_id(self):
        for rec in self:
            if not rec.competency_id or not rec.idp_id:
                continue
            rec_key = rec._origin.id if rec._origin else rec.id
            comp_id = rec.competency_id.id
            comp_name = rec.competency_id.display_name or rec.competency_id.name
            for other_line in rec.idp_id.line_ids:
                if not other_line.competency_id:
                    continue
                other_key = other_line._origin.id if other_line._origin else other_line.id
                if (rec_key and other_key == rec_key) or other_line == rec:
                    continue
                if other_line.competency_id.id == comp_id:
                    rec.competency_id = False
                    if not rec.is_other_resource:
                        rec.resource_support = False
                    for rel_field in self._REL_RESOURCE_FIELDS:
                        if rel_field in rec._fields:
                            rec[rel_field] = False
                    return {
                        'warning': {
                            'title': _('Duplicate Goal / Competency'),
                            'message': _(
                                "Competency '%s' is already selected in another Development Activity on this plan. "
                                "Each competency can only appear once per Development Plan."
                            ) % comp_name,
                        }
                    }

    @api.constrains('competency_id', 'idp_id')
    def _check_unique_competency_per_idp(self):
        self.mapped('idp_id')._validate_unique_line_competencies()

    @api.depends('idp_id.is_manager_user')
    def _compute_is_manager(self):
        for rec in self:
            rec.is_manager = bool(rec.idp_id and rec.idp_id.is_manager_user)

    @api.onchange('target_date')
    def _onchange_target_date(self):
        for rec in self:
            if not rec.target_date or not rec.idp_id:
                continue
            err = rec.idp_id._get_line_timeline_error(rec)
            if err:
                rec.target_date = False
                return {
                    'warning': {
                        'title': _('Invalid Timeline Date'),
                        'message': err,
                    }
                }

    @api.constrains('target_date', 'idp_id')
    def _check_target_date(self):
        skip_required = self.env.context.get('skip_timeline_required_check')
        for rec in self:
            if not rec.target_date:
                if skip_required:
                    continue
                raise ValidationError(_(
                    "Timeline is mandatory for Development Activity '%s'."
                ) % (rec.name or _('New Activity')))
            if rec.idp_id:
                err = rec.idp_id._get_line_timeline_error(rec)
                if err:
                    raise ValidationError(err)

    @api.constrains('resource_support')
    def _check_resource_support(self):
        if self.env.context.get('skip_resource_required_check'):
            return
        for rec in self:
            if not (rec.resource_support or '').strip():
                raise ValidationError(_(
                    "Resource / Support is mandatory for Development Activity '%s'."
                ) % (rec.name or _('New Activity')))

    def _check_other_training_proof(self):
        self.ensure_one()
        line_label = self.name or self.resource_support or _('Other Training')
        if not self.award_id:
            raise ValidationError(_(
                "Activity '%s' is marked as Other. Please wait for the employee to select the matching Award / Certificate before marking as Completed."
            ) % line_label)
        if not getattr(self.award_id, 'certificate_document', False):
            raise ValidationError(_(
                "The selected Award / Certificate '%(award)s' for '%(activity)s' does not have an attached certificate file yet."
            ) % {'award': self.award_id.display_name, 'activity': line_label})

    def action_preview_certificate(self):
        self.ensure_one()
        if not self.award_id or not getattr(self.award_id, 'certificate_document', False):
            raise UserError(_("No certificate file is attached to this activity."))
        fn = getattr(self.award_id, 'certificate_filename', False) or 'Certificate.pdf'
        return {
            'type': 'ir.actions.act_url',
            'url': f'/web/content/hr.awards/{self.award_id.id}/certificate_document?filename={quote(fn)}&download=false#toolbar=0',
            'target': 'new',
        }


class HrCareerIdpExtensionLog(models.Model):
    """
    Audit log tracking all approved date extensions on an Individual Development Plan.
    Tracks both Manager endorsement (Level 1) and PPDD final approval (Level 2).
    """
    _name = 'hr.career.idp.extension.log'
    _description = 'IDP Extension Audit Log'
    _order = 'approval_date desc, id desc'

    idp_id = fields.Many2one(
        'hr.career.idp', string='Development Plan',
        required=True, ondelete='cascade', index=True
    )
    previous_date = fields.Date(string='Previous Target Date', readonly=True)
    new_date = fields.Date(string='Extended Target Date', readonly=True)
    days_added = fields.Integer(string='Days Added', readonly=True)
    reason = fields.Text(string='Justification', readonly=True)
    requested_by_id = fields.Many2one('res.users', string='Requested By', readonly=True)

    # Level 1 Endorsement: Immediate Manager
    manager_approved_by_id = fields.Many2one('res.users', string='Manager Endorsed By', readonly=True)
    manager_approval_date = fields.Datetime(string='Manager Endorsement Date', readonly=True)
    manager_feedback = fields.Text(string='Manager Remarks', readonly=True)

    # Level 2 Approval: PPDD
    ppdd_approved_by_id = fields.Many2one('res.users', string='PPDD Approved By', readonly=True)
    ppdd_approval_date = fields.Datetime(string='PPDD Approval Date', readonly=True)
    ppdd_comments = fields.Text(string='PPDD Comments', readonly=True)

    approved_by_id = fields.Many2one('res.users', string='Approved By', readonly=True)
    approval_date = fields.Datetime(string='Approval Date', readonly=True)


class HrCareerIdpGap(models.Model):
    """
    Competency Gap Snapshot for an Individual Development Plan.
    Created/refreshed when an IDP is activated. Tracks initial gap,
    current competency level, and whether the gap has been closed.
    """
    _name = 'hr.career.idp.gap'
    _description = 'IDP Competency Gap Tracking'
    _order = 'competency_id asc, id desc'

    idp_id = fields.Many2one(
        'hr.career.idp', string='Development Plan',
        required=True, ondelete='cascade', index=True
    )
    employee_id = fields.Many2one(
        'hr.employee', related='idp_id.employee_id', store=True, readonly=True
    )
    competency_id = fields.Many2one(
        'competency.competency', string='Competency',
        required=True, ondelete='cascade'
    )
    pillar = fields.Char(
        string='Pillar',
        compute='_compute_pillar', store=True
    )
    required_level = fields.Float(string='Required Level', readonly=True)
    initial_level = fields.Float(
        string='Level at Start (Snapshot)',
        readonly=True,
        help='Employee proficiency level when this gap was first recorded.'
    )
    current_level = fields.Float(
        string='Current Level',
        compute='_compute_current_level', store=False,
        help='Latest competency level from the most recent approved/locked assessment.'
    )
    initial_gap = fields.Float(
        string='Initial Gap',
        compute='_compute_gaps', store=True,
    )
    remaining_gap = fields.Float(
        string='Remaining Gap',
        compute='_compute_current_level', store=False,
        help='Gap remaining based on the latest assessment.'
    )
    status = fields.Selection([
        ('open', 'Gap Open'),
        ('in_progress', 'In Progress'),
        ('closed', 'Gap Closed'),
    ], string='Status', compute='_compute_current_level', store=False,
        help='Open = no activity / gap open; In Progress = targeted in IDP; Closed = met via assessment or IDP completion.')
    resolution_basis = fields.Char(
        string='Progress / Verification',
        compute='_compute_current_level', store=False,
    )
    snapshot_date = fields.Date(string='Snapshot Date', readonly=True)

    @api.depends('competency_id')
    def _compute_pillar(self):
        for rec in self:
            comp = rec.competency_id
            if comp and hasattr(comp, 'pillar') and comp.pillar:
                rec.pillar = dict(comp._fields['pillar'].selection).get(comp.pillar, '') or ''
            else:
                rec.pillar = ''

    @api.depends('required_level', 'initial_level')
    def _compute_gaps(self):
        for rec in self:
            rec.initial_gap = max(0.0, rec.required_level - rec.initial_level)

    @api.depends(
        'competency_id', 'employee_id', 'required_level',
        'idp_id.state', 'idp_id.line_ids.competency_id', 'idp_id.line_ids.status',
    )
    def _compute_current_level(self):
        # Cache assessments per employee to avoid repeated searches
        emp_assessment_cache = {}
        for rec in self:
            emp = rec.employee_id
            if not emp or not rec.competency_id:
                rec.current_level = 0.0
                rec.remaining_gap = rec.required_level
                rec.status = 'open'
                rec.resolution_basis = ''
                continue
            if emp.id not in emp_assessment_cache:
                emp_assessment_cache[emp.id] = (
                    rec.idp_id._get_latest_rated_assessment(emp)
                    if rec.idp_id
                    else self.env['competency.assessment'].sudo().search([
                        ('employee_id', '=', emp.id),
                        ('state', 'in', ['submitted', 'approved', 'locked']),
                    ], order='id desc', limit=1)
                )
            assessment = emp_assessment_cache[emp.id]
            curr = 0.0
            match = False
            is_gap_still_open = True
            if assessment:
                match = assessment.line_ids.filtered(
                    lambda c: c.competency_id.id == rec.competency_id.id
                )
                if match:
                    curr, _req, is_gap_still_open, _gval, _exc = self.env['hr.career.idp']._extract_assessment_line_metrics(match[0])
            rec.current_level = curr

            matching_lines = rec.idp_id.line_ids.filtered(
                lambda l: l.competency_id.id == rec.competency_id.id
            ) if rec.idp_id else self.env['hr.career.idp.line']

            if (match and not is_gap_still_open) or curr >= rec.required_level:
                rec.remaining_gap = 0.0
                rec.status = 'closed'
                rec.resolution_basis = _('Verified by Assessment')
            elif (rec.idp_id and rec.idp_id.state == 'completed') or (
                matching_lines and all(l.status == 'completed' for l in matching_lines)
            ):
                rec.remaining_gap = 0.0
                rec.status = 'closed'
                rec.resolution_basis = _('Closed via IDP Completion')
            elif matching_lines:
                rec.remaining_gap = max(0.0, rec.required_level - curr)
                rec.status = 'in_progress'
                if any(l.status == 'in_progress' for l in matching_lines):
                    rec.resolution_basis = _('IDP Activity In Progress')
                elif any(l.status == 'completed' for l in matching_lines):
                    rec.resolution_basis = _('Partially Completed')
                else:
                    rec.resolution_basis = _('Planned in This IDP')
            else:
                rec.remaining_gap = max(0.0, rec.required_level - curr)
                rec.status = 'open'
                rec.resolution_basis = _('No Activity in This IDP')


class HrEmployeeIdpExtension(models.Model):
    """
    Extends hr.employee to provide export and reporting capabilities for IDP tracking.
    """
    _inherit = 'hr.employee'

    @api.model
    def action_export_employees_without_idp_excel(self, domain=None, visible_fields=None):
        """Export filtered active employees without IDP to Excel with dynamic visible fields."""
        from .hr_career_excel_export import export_employees_without_idp_excel
        return export_employees_without_idp_excel(self.env, domain=domain, visible_fields=visible_fields)

    def action_export_employees_without_idp_excel_server(self):
        """Export selected or filtered active employees without IDP to Excel."""
        from .hr_career_excel_export import export_employees_without_idp_excel
        if self:
            domain = [('id', 'in', self.ids)]
        else:
            domain = []
        return export_employees_without_idp_excel(self.env, domain=domain)



