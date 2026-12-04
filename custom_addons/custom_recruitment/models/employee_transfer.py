# -*- coding: utf-8 -*-

from datetime import date, timedelta

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError
from markupsafe import Markup, escape
from .clean_utils import get_employee_rejection_cooling_status

DISCIPLINE_SELECTION = [
    ("none", "No Active Warning"),
    ("first_warning", "First Warning"),
    ("second_warning", "Second Warning"),
    ("last_written_warning", "Active Last Written Warning"),
]

DISCIPLINE_DEDUCTION = {
    "none": 0.0,
    "first_warning": 5.0,
    "second_warning": 10.0,
    "last_written_warning": 0.0,
}

MIN_SERVICE_YEARS = 1.0
MIN_PMS_SCORE = 75.0


class EmployeeTransferRequest(models.Model):
    _name = "employee.transfer.request"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _description = "Employee-Initiated Transfer Request"
    _rec_name = "name"
    active = fields.Boolean(default=True)

    def unlink(self):
        for rec in self:
            rec.write({'active': False})
        return True

    _order = "request_date desc"

    name = fields.Char(string="Reference", copy=False, readonly=True, default=lambda self: _("New"))

    employee_id = fields.Many2one(
        "hr.employee", string="Requesting Employee", required=True, tracking=True,
        default=lambda self: self.env['hr.employee'].search([('user_id', '=', self.env.uid)], limit=1),
    )
    request_date = fields.Date(string="Request Date", default=fields.Date.context_today, required=True, readonly=True)

    current_job_position_id = fields.Many2one(
        "hr.job", string="Current Job Position", compute="_compute_current_info",
        store=True, readonly=False,
    )
    current_job_grade_id = fields.Many2one(
        "employee.grade", string="Current Grade", compute="_compute_current_info",
        store=True, readonly=False,
    )

    current_job_level = fields.Selection(
        related='current_job_grade_id.grade_level',
        string='Job Level', store=True, readonly=True,
        help="Mirrors Current Grade's Job Level (Junior/Senior), set on the "
             "employee.grade record itself. Required by job.vacancy when the "
             "vacancy's Employee Category is Non Managerial.",
    )

    target_job_level = fields.Selection(
        related='target_job_grade_id.grade_level',
        string='Target Job Level', store=True, readonly=True,
    )

    current_operating_unit_id = fields.Many2one(
        "operating.unit", string="Current Location", compute="_compute_current_info",
        store=True, readonly=False,
    )
    date_in_current_position = fields.Date(
        string="Date Joined Current Position",
        compute="_compute_current_info", store=True, readonly=True,
    )
    date_in_current_location = fields.Date(
        string="Date Joined Current Location",
        compute="_compute_current_info", store=True, readonly=True,
    )

    target_vacancy_id = fields.Many2one(
        "job.vacancy", string="Target Vacancy",
        domain="[('vacancy_status', '=', 'published')]",
    )
    target_job_grade_id = fields.Many2one(
        "employee.grade", string="Target Grade", compute="_compute_target_info", store=True,
    )
    target_job_position_id = fields.Many2one(
        "hr.job", string="Target Position", compute="_compute_target_info",
        inverse="_inverse_target_job_position", store=True, readonly=False,
    )
    allowed_target_job_position_ids = fields.Many2many(
        "hr.job",
        compute="_compute_allowed_target_job_positions",
        string="Allowed Target Job Positions",
    )

    target_operating_unit_id = fields.Many2one(
        "operating.unit", string="Target Branch/Unit",
        compute="_compute_target_info", store=True,
    )

    requested_operating_unit_id = fields.Many2one(
        "operating.unit", string="Requested Operating Unit",
    )
    alternate_location_preference_id = fields.Many2one(
        "operating.unit", string="Alternate Location Preference (Optional)",
    )
    reason_for_transfer = fields.Text(string="Reason for Transfer")
    additional_remarks = fields.Text(string="Additional Remarks (Optional)")

    employee_name = fields.Char(related="employee_id.name", string="Employee Name", store=True, readonly=True)
    department_id = fields.Many2one(
        related="employee_id.department_id", string="Department", store=True, readonly=True,
    )
    current_job_category = fields.Selection(
        [("Managerial", "Managerial"), ("Non Managerial", "Non Managerial")],
        string="Job Category",
        compute="_compute_current_info",
        store=True,
        readonly=True,
    )
    employment_type = fields.Selection(
        related="employee_id.employee_type", string="Employment Type", store=True, readonly=True,
    )
    contract_start_date = fields.Date(
        string="Contract Start Date", compute="_compute_current_info", store=True,
    )
    gender = fields.Selection(related="employee_id.gender", string="Gender", store=True, readonly=True)
    active_phone_number = fields.Char(
        related="employee_id.work_phone", string="Active Phone Number", store=True, readonly=True,
    )
    active_email_address = fields.Char(
        related="employee_id.work_email", string="Active Email Address", store=True, readonly=True,
    )

    final_assessment_score = fields.Float(
        string="Final Assessment Score", compute="_compute_final_assessment_score",
    )
    current_ranking = fields.Integer(
        string="Current Ranking", compute="_compute_final_assessment_score",
    )

    grade_restriction_ok = fields.Boolean(
        string="Grade Match OK", compute="_compute_eligibility", store=True,
    )

    service_years_current_position = fields.Float(
        string="Years in Current Position", compute="_compute_service_years", store=True
    )
    service_years_current_location = fields.Float(
        string="Years in Current Location", compute="_compute_service_years", store=True
    )
    service_rule_ok = fields.Boolean(string="Service Rule OK", compute="_compute_eligibility", store=True)

    disciplinary_status = fields.Selection(
        DISCIPLINE_SELECTION, string="Disciplinary Status", compute="_compute_disciplinary_status",
        store=True, readonly=True, tracking=True,
    )
    discipline_deduction_percent = fields.Float(
        string="Discipline Deduction (%)", compute="_compute_discipline_deduction", store=True
    )

    is_exchange_transfer = fields.Boolean(string="Exchange Transfer")
    allowed_exchange_partner_employee_ids = fields.Many2many(
        "hr.employee",
        compute="_compute_allowed_exchange_partner_employees",
        string="Allowed Exchange Partners",
    )
    exchange_partner_employee_id = fields.Many2one("hr.employee", string="Exchange Partner Employee")
    exchange_partner_request_id = fields.Many2one(
        "employee.transfer.request", string="Matched Exchange Request",
    )
    exchange_partner_job_grade_id = fields.Many2one(
        "employee.grade", string="Exchange Partner Grade",
        related="exchange_partner_employee_id.job_grade", readonly=True, store=True,
    )
    exchange_partner_operating_unit_id = fields.Many2one(
        "operating.unit", string="Exchange Partner Work Unit",
        related="exchange_partner_employee_id.default_operating_unit_id", readonly=True, store=True,
    )
    exchange_partner_service_years_location = fields.Float(
        string="Partner Years in Location", compute="_compute_exchange_partner_service_info", readonly=True, store=True,
    )
    exchange_partner_service_years_position = fields.Float(
        string="Partner Years in Position", compute="_compute_exchange_partner_service_info", readonly=True, store=True,
    )
    exchange_grade_match_ok = fields.Boolean(
        string="Same Grade Match", compute="_compute_exchange_grade_match", readonly=True, store=True,
    )
    exchange_partner_disciplinary_status = fields.Selection(
        DISCIPLINE_SELECTION, string="Exchange Partner Disciplinary Status",
        compute="_compute_exchange_partner_disciplinary_status", store=True, readonly=True,
    )
    exchange_transfer_ok = fields.Boolean(
        string="Exchange Transfer OK", compute="_compute_eligibility", store=True
    )

    ineligible_until_date = fields.Date(
        string="Ineligible Until Date",
    )

    eligibility_status = fields.Selection(
        [("eligible", "Eligible"), ("ineligible", "Ineligible")],
        string="Eligibility", compute="_compute_eligibility", store=True,
    )
    ineligibility_reason = fields.Text(string="Ineligibility Reason", compute="_compute_eligibility", store=True)

    pending_expiry_notified = fields.Boolean(
        string="1-Year Pending Expiry Notified", default=False, copy=False,
    )

    total_experience_years = fields.Float(
        string="Total Experience (Years)", compute="_compute_total_experience", store=True, readonly=True
    )
    pms_score = fields.Float(
        string="PMS Score", compute="_compute_pms_score", store=True, readonly=True,
    )
    supervisor_recommendation_score = fields.Float(
        string="Supervisor Recommendation Score (0-100)",
        default=0.0,
        readonly=True,
    )
    supervisor_remarks = fields.Text(
        string="Supervisor Remarks",
        readonly=True,
        copy=False,
    )
    supervisor_evaluation_date = fields.Date(
        string="Supervisor Evaluation Date",
        readonly=True,
        copy=False,
    )
    is_supervisor_evaluated = fields.Boolean(
        string="Supervisor Evaluated",
        compute="_compute_is_supervisor_evaluated",
        store=True,
        readonly=True,
        copy=False,
    )

    @api.depends("supervisor_recommendation_score", "supervisor_evaluation_date")
    def _compute_is_supervisor_evaluated(self):
        for rec in self:
            rec.is_supervisor_evaluated = bool(
                rec.supervisor_evaluation_date or (rec.supervisor_recommendation_score and rec.supervisor_recommendation_score > 0.0)
            )
    transfer_suitability_score = fields.Float(
        string="Transfer Suitability Score", readonly=True, copy=False,
    )

    reporting_manager_id = fields.Many2one(
        "hr.employee", string="Reporting Manager (New Position)",
        help="Manager the employee will report to after the transfer. "
             "Used in the Employee Transfer Selection Notification letter.",
    )
    effective_transfer_date = fields.Date(
        string="Effective Transfer Date",
        help="Date the employee is expected to report to the new position. "
             "Used in the Employee Transfer Selection Notification letter.",
    )

    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("submitted", "Submitted"),
            ("under_review", "Under Review"),
            ("approved", "Approved"),
            ("pending_release", "Pending Manager Release"),
            ("transferred", "Transfer Completed"),
            ("rejected", "Rejected"),
            ("withdrawn", "Withdrawn"),
            ("refused", "Refused by Employee"),
        ],
        string="Status", default="draft", tracking=True, copy=False,
    )

    is_flagged_for_hr = fields.Boolean(string="Flagged for HR", default=False, readonly=True, copy=False)
    releasing_manager_id = fields.Many2one("hr.employee", string="Releasing Manager")
    release_date = fields.Date(string="Release Date")
    handover_status = fields.Selection([
        ("completed", "Handover Completed"),
        ("pending", "Pending Handover"),
    ], string="Handover Clearance Status", default="completed")
    release_remarks = fields.Text(string="Release Remarks")
    status_group = fields.Selection(
        [("active", "Active"), ("inactive", "Inactive")],
        string="Status Group",
        default="active",
        index=True,
    )
    is_committee_selected = fields.Boolean(
        string="Is Committee Selected",
        default=False,
        index=True,
    )
    acceptance_status = fields.Selection(
        [("pending", "Pending"), ("accepted", "Accepted"), ("rejected", "Rejected")],
        string="Acceptance Status",
        default="pending",
    )
    acceptance_date = fields.Date(string="Acceptance Date")
    transfer_letter_id = fields.Many2one("transfer.letter", string="Transfer Letter", copy=False)
    refusal_reason = fields.Text(string="Refusal Reason")
    hr_notified_on_refusal = fields.Datetime(string="HR Notified On", readonly=True, copy=False)
    rejection_reason = fields.Text(
        string="Rejection Reason",
        readonly=True,
        tracking=True,
        copy=False,
        help="Reason provided by HR when rejecting this transfer request. Visible to the requesting employee.",
    )
    rejected_date = fields.Date(string="Rejected Date", readonly=True, copy=False)
    rejected_by_user_id = fields.Many2one("res.users", string="Rejected By User", readonly=True, copy=False, tracking=True)

    submitted_by_user_id = fields.Many2one("res.users", string="Submitted By User", readonly=True, copy=False)
    reviewed_by_user_id = fields.Many2one("res.users", string="Reviewer User (Started Review)", readonly=True, copy=False, tracking=True)
    approved_by_user_id = fields.Many2one("res.users", string="Approved By User", readonly=True, copy=False, tracking=True)

    is_requesting_employee = fields.Boolean(
        string="Is Requesting Employee",
        compute="_compute_user_roles",
    )
    is_hr_user = fields.Boolean(
        string="Is HR User",
        compute="_compute_user_roles",
    )
    is_supervisor = fields.Boolean(
        string="Is Direct Supervisor",
        compute="_compute_user_roles",
    )
    can_respond_to_offer = fields.Boolean(
        string="Can Respond to Offer",
        compute="_compute_can_respond_to_offer",
    )
    can_release_employee = fields.Boolean(
        string="Can Release Employee",
        compute="_compute_can_release_employee",
    )
    is_respective_coach_or_supervisor = fields.Boolean(
        string="Is Respective Coach or Supervisor",
        compute="_compute_is_respective_coach_or_supervisor",
    )

    @api.depends_context("uid")
    @api.depends("is_committee_selected", "acceptance_status", "employee_id")
    def _compute_can_respond_to_offer(self):
        user = self.env.user
        is_hr = (
            user.has_group("custom_recruitment.group_recruitment_administrator")
            or user.has_group("hr.group_hr_manager")
            or self.env.is_admin()
        )
        for rec in self:
            is_emp = bool(rec.employee_id and rec.employee_id.user_id and rec.employee_id.user_id.id == user.id)
            rec.can_respond_to_offer = bool(rec.is_committee_selected and rec.acceptance_status == 'pending' and (is_emp or is_hr))

    @api.depends_context("uid")
    @api.depends("employee_id", "employee_id.coach_id", "employee_id.parent_id", "releasing_manager_id")
    def _compute_is_respective_coach_or_supervisor(self):
        user = self.env.user
        user_emp = user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)
        is_admin = (
            user.has_group("custom_recruitment.group_recruitment_administrator")
            or user.has_group("base.group_system")
            or self.env.is_admin()
        )
        for rec in self:
            if is_admin:
                rec.is_respective_coach_or_supervisor = True
                continue
            emp = rec.sudo().employee_id
            is_coach_or_sup = False
            # Requesting employee themselves cannot be their own releasing coach/supervisor
            is_req_emp = bool(emp and emp.user_id and emp.user_id.id == user.id)
            if emp and not is_req_emp:
                coach = emp.sudo().coach_id
                supervisor = emp.sudo().parent_id
                rel_mgr = rec.sudo().releasing_manager_id
                ou_mgr = (rec.sudo().current_operating_unit_id.manager_id if rec.sudo().current_operating_unit_id else False) or (emp.sudo().default_operating_unit_id.manager_id if emp else False)
                dept_mgr = (rec.sudo().department_id.manager_id if rec.sudo().department_id else False) or (emp.sudo().department_id.manager_id if emp else False)

                if (coach and coach.user_id and coach.user_id.id == user.id) or \
                   (supervisor and supervisor.user_id and supervisor.user_id.id == user.id) or \
                   (rel_mgr and rel_mgr.user_id and rel_mgr.user_id.id == user.id) or \
                   (ou_mgr and ou_mgr.user_id and ou_mgr.user_id.id == user.id) or \
                   (dept_mgr and dept_mgr.user_id and dept_mgr.user_id.id == user.id):
                    is_coach_or_sup = True
                elif user_emp and (
                    (coach and coach.id == user_emp.id) or \
                    (supervisor and supervisor.id == user_emp.id) or \
                    (rel_mgr and rel_mgr.id == user_emp.id) or \
                    (ou_mgr and ou_mgr.id == user_emp.id) or \
                    (dept_mgr and dept_mgr.id == user_emp.id)
                ):
                    is_coach_or_sup = True

            rec.is_respective_coach_or_supervisor = is_coach_or_sup

    @api.depends_context("uid")
    @api.depends("state", "is_respective_coach_or_supervisor")
    def _compute_can_release_employee(self):
        for rec in self:
            rec.can_release_employee = bool(rec.state == 'pending_release' and rec.is_respective_coach_or_supervisor)

    @api.depends_context("uid")
    @api.depends("employee_id")
    def _compute_user_roles(self):
        user = self.env.user
        is_hr = (
            user.has_group("custom_recruitment.group_recruitment_officer")
            or user.has_group("custom_recruitment.group_recruitment_manager")
            or user.has_group("custom_recruitment.group_recruitment_administrator")
            or user.has_group("hr.group_hr_user")
            or user.has_group("hr.group_hr_manager")
            or self.env.is_admin()
        )
        user_emp = user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)
        for rec in self:
            rec.is_hr_user = is_hr
            emp = rec.sudo().employee_id
            is_req_emp = bool(emp and emp.user_id and emp.user_id.id == user.id)
            rec.is_requesting_employee = is_req_emp
            is_sup = False
            if emp and not is_req_emp:
                coach = emp.sudo().coach_id
                parent = emp.sudo().parent_id
                coach_user = coach.user_id if coach else False
                parent_user = parent.user_id if parent else False
                ou_mgr = (rec.sudo().current_operating_unit_id.manager_id if rec.sudo().current_operating_unit_id else False) or (emp.sudo().default_operating_unit_id.manager_id if emp else False)
                ou_mgr_user = ou_mgr.user_id if ou_mgr else False
                if (coach_user and coach_user.id == user.id) or (parent_user and parent_user.id == user.id) or (ou_mgr_user and ou_mgr_user.id == user.id):
                    is_sup = True
                elif user_emp and ((coach and coach.id == user_emp.id) or (parent and parent.id == user_emp.id) or (ou_mgr and ou_mgr.id == user_emp.id)):
                    is_sup = True
            rec.is_supervisor = is_sup or is_hr

    def _get_employee_active_discipline_cases(self, employee):
        case_names = []
        if not employee:
            return case_names

        # 1. Search discipline.case model (discipline_management module)
        if 'discipline.case' in self.env:
            cases = self.env['discipline.case'].search([
                ('employee_id', '=', employee.id),
                ('state', 'not in', ['revoked', 'closed']),
            ])
            for c in cases:
                sel = c._fields['punishment_type'].selection if 'punishment_type' in c._fields else False
                if callable(sel):
                    try:
                        sel = sel(c.env[c._name])
                    except Exception:
                        sel = False
                p_label = dict(sel).get(c.punishment_type, c.punishment_type or 'Active Offense') if sel and isinstance(sel, (list, tuple)) else (c.punishment_type or 'Active Offense')
                case_names.append("%s (%s - state: %s)" % (c.name or 'Case', p_label, c.state))

        # 2. Search discipline.action model (hr_employee_custom module)
        if 'discipline.action' in self.env:
            actions = self.env['discipline.action'].search([
                ('employee_name', '=', employee.id),
            ])
            for a in actions:
                a_name = getattr(a, 'ref_no', False) or getattr(a, 'name', False) or 'Disciplinary Action'
                case_names.append("Action: %s" % a_name)

        # 3. Search disciplinary.action model (hr_employee_custom module)
        if 'disciplinary.action' in self.env:
            d_actions = self.env['disciplinary.action'].search([
                ('employee_name', '=', employee.id),
            ])
            for da in d_actions:
                da_name = getattr(da, 'name', False) or 'Disciplinary Action'
                case_names.append("Disciplinary Action: %s" % da_name)

        return case_names

    @api.constrains("employee_id")
    def _check_employee_discipline_constraints(self):
        for rec in self:
            if rec.employee_id:
                active_cases = rec._get_employee_active_discipline_cases(rec.employee_id)
                if active_cases:
                    case_names = ", ".join(active_cases)
                    raise ValidationError(_(
                        "Cannot create or process transfer request for employee '%s'. "
                        "The employee has active disciplinary record(s): %s. "
                        "Employees with active disciplinary cases are strictly prohibited from requesting transfers."
                    ) % (rec.employee_id.name, case_names))

    @api.onchange("employee_id")
    def _onchange_employee_id_discipline_warning(self):
        if self.employee_id:
            active_cases = self._get_employee_active_discipline_cases(self.employee_id)
            if active_cases:
                case_names = ", ".join(active_cases)
                return {
                    "warning": {
                        "title": _("Active Disciplinary Record Detected"),
                        "message": _(
                            "Employee '%s' has active disciplinary case(s): %s. "
                            "Transfer requests are strictly prohibited for employees with active disciplinary records."
                        ) % (self.employee_id.name, case_names)
                    }
                }

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get("name") or vals.get("name") == _("New"):
                vals["name"] = self.env["ir.sequence"].next_by_code("employee.transfer.request") or _("New")
            emp_id = vals.get("employee_id")
            if emp_id:
                emp = self.env["hr.employee"].browse(emp_id)
                active_cases = self._get_employee_active_discipline_cases(emp)
                if active_cases:
                    case_names = ", ".join(active_cases)
                    raise ValidationError(_(
                        " You Cannot create transfer request for employee '%s'. "
                        "The employee has active disciplinary record(s): %s. "
                        "Employees with active disciplinary cases are strictly prohibited from applying for transfers."
                    ) % (emp.name, case_names))
        records = super().create(vals_list)
        records._compute_current_info()
        return records

    def write(self, vals):
        ALLOWED_POST_SUBMIT_FIELDS = {
            "state", "transfer_suitability_score", "is_flagged_for_hr",
            "refusal_reason", "hr_notified_on_refusal", "ineligible_until_date",
            "pending_expiry_notified", "exchange_partner_request_id",
            "message_ids", "message_follower_ids", "activity_ids", "active",
            "target_vacancy_id", "target_job_grade_id", "target_job_position_id",
            "target_job_level", "target_operating_unit_id",
            "supervisor_recommendation_score", "supervisor_remarks",
            "supervisor_evaluation_date", "is_supervisor_evaluated",
            "reporting_manager_id", "effective_transfer_date",
            "submitted_by_user_id", "reviewed_by_user_id", "approved_by_user_id",
            "releasing_manager_id", "release_date", "handover_status", "release_remarks",
            "transfer_letter_id", "acceptance_status", "acceptance_date", "is_committee_selected",
            "rejection_reason", "rejected_date", "rejected_by_user_id",
            "is_exchange_transfer", "exchange_partner_employee_id",
        }
        computed_fields = {
            fname for fname, field in self._fields.items() if field.compute
        }
        protected_fields = set(vals.keys()) - ALLOWED_POST_SUBMIT_FIELDS - computed_fields
        is_hr_or_su = (
            self.env.su
            or self.env.context.get("bypass_submit_lock")
            or self.env.context.get("skip_lock_check")
            or self.env.user.has_group("hr.group_hr_user")
            or self.env.user.has_group("hr.group_hr_manager")
            or self.env.user.has_group("hr_recruitment.group_hr_recruitment_user")
            or self.env.user.has_group("hr_recruitment.group_hr_recruitment_manager")
            or self.env.user.has_group("custom_recruitment.group_recruitment_user")
            or self.env.user.has_group("custom_recruitment.group_recruitment_officer")
            or self.env.user.has_group("custom_recruitment.group_recruitment_manager")
            or self.env.user.has_group("custom_recruitment.group_recruitment_administrator")
            or self.env.user.has_group("custom_recruitment.group_recruitment_approval_committee")
            or self.env.user.has_group("base.group_erp_manager")
            or self.env.user.has_group("base.group_system")
            or self.env.is_admin()
        )
        for rec in self:
            if rec.state != "draft" and not is_hr_or_su and protected_fields:
                raise UserError(_("Transfer request fields cannot be modified once submitted."))
        if "supervisor_recommendation_score" in vals and not self.env.su:
            for rec in self:
                if rec.is_requesting_employee:
                    raise UserError(_("You are not allowed to edit the Supervisor Recommendation Score on your own transfer request."))
                if not rec.is_supervisor:
                    raise UserError(_("Only the direct supervisor (coach/manager) or HR can provide the Supervisor Recommendation Score."))
        RELEASE_FIELDS = {"releasing_manager_id", "release_date", "handover_status", "release_remarks"}
        if (RELEASE_FIELDS & set(vals.keys())) and not self.env.su:
            for rec in self:
                if not rec.is_respective_coach_or_supervisor:
                    raise UserError(_("Only the respective coach or direct supervisor can modify the release and handover details."))
        return super().write(vals)

    @api.model
    def _get_employee_continuous_location_date(self, emp, ou_id=None):
        """Computes the earliest continuous start date at the employee's current operating unit,
        regardless of any position changes or promotions while at that location."""
        if not emp:
            return False
        if not ou_id:
            ou_id = emp.default_operating_unit_id.id if getattr(emp, 'default_operating_unit_id', False) else False
        elif hasattr(ou_id, 'id'):
            ou_id = ou_id.id

        loc_date = False
        if ou_id and 'hr.job.history' in self.env:
            jhs = self.env['hr.job.history'].sudo().search([
                ('employee_id', '=', emp.id),
                ('job_history_start_date', '!=', False),
            ], order='job_history_start_date desc, id desc')
            started_matching = False
            for h in jhs:
                h_ou = (h.to_operating_unit_id.id if h.to_operating_unit_id else False) or (h.operating_unit_id.id if h.operating_unit_id else False)
                if h_ou == ou_id:
                    loc_date = h.job_history_start_date
                    started_matching = True
                elif started_matching:
                    break

        if not loc_date and ou_id and 'hr.employee.transfer.history' in self.env:
            trans_hist = self.env['hr.employee.transfer.history'].sudo().search([
                ('employee_id', '=', emp.id),
                ('to_operating_unit_id', '=', ou_id),
            ], order='start_date desc, date desc, id desc', limit=1)
            if trans_hist and (trans_hist.start_date or trans_hist.date):
                loc_date = trans_hist.start_date or trans_hist.date

        if not loc_date:
            loc_date = (
                getattr(emp, 'service_start_date', False)
                or getattr(emp, 'service_hire_date', False)
                or getattr(emp, 'start_date', False)
                or getattr(emp, 'first_contract_date', False)
                or getattr(emp, 'joining_date', False)
                or (emp._get_first_contract_date() if hasattr(emp, '_get_first_contract_date') and callable(getattr(emp, '_get_first_contract_date')) else False)
            )
        return loc_date or False

    def _get_employee_movement_dates(self, emp):
        """Retrieve the date joined current position and current location from hr.job.history
        considering movements of type: Promotion, Lateral Transfer, Transfer, Assignment, Placement.
        Location start date tracks uninterrupted continuous service in the current operating unit.
        Falls back to joining_date or first_contract_date if no specific movement record exists."""
        if not emp:
            return False, False
        CONSIDERED_MOVEMENTS = ['promotion', 'lateral_transfer', 'transfer', 'assignment', 'placement']

        # 1. Position Start Date
        pos_id = emp.job_position.id if emp.job_position else (emp.job_id.id if getattr(emp, 'job_id', False) else False)
        pos_date = False
        if pos_id and 'hr.job.history' in self.env:
            pos_hist = self.env['hr.job.history'].sudo().search([
                ('employee_id', '=', emp.id),
                '|', ('to_job_id', '=', pos_id), ('job_id', '=', pos_id),
                '|', ('reason_for_movement', 'in', CONSIDERED_MOVEMENTS), ('reason_for_change', 'in', CONSIDERED_MOVEMENTS),
            ], order='job_history_start_date desc, id desc', limit=1)
            if pos_hist and pos_hist.job_history_start_date:
                pos_date = pos_hist.job_history_start_date

        if not pos_date and 'hr.job.history' in self.env:
            curr_hist = self.env['hr.job.history'].sudo().search([
                ('employee_id', '=', emp.id),
                ('is_current', '=', True),
                '|', ('reason_for_movement', 'in', CONSIDERED_MOVEMENTS), ('reason_for_change', 'in', CONSIDERED_MOVEMENTS),
            ], order='job_history_start_date desc, id desc', limit=1)
            if curr_hist and curr_hist.job_history_start_date:
                pos_date = curr_hist.job_history_start_date

        if not pos_date:
            pos_date = (
                getattr(emp, 'service_start_date', False)
                or getattr(emp, 'service_hire_date', False)
                or getattr(emp, 'start_date', False)
                or getattr(emp, 'joining_date', False)
                or getattr(emp, 'first_contract_date', False)
                or (emp._get_first_contract_date() if hasattr(emp, '_get_first_contract_date') and callable(getattr(emp, '_get_first_contract_date')) else False)
            )

        # 2. Location Start Date (continuous service in current location regardless of position)
        ou_id = emp.default_operating_unit_id.id if getattr(emp, 'default_operating_unit_id', False) else False
        loc_date = self._get_employee_continuous_location_date(emp, ou_id)

        return pos_date or False, loc_date or False

        return pos_date or False, loc_date or False

    @api.depends(
        "employee_id",
        "employee_id.job_position",
        "employee_id.job_position.employee_category",
        "employee_id.job_id",
        "employee_id.job_id.employee_category",
        "employee_id.job_grade",
        "employee_id.default_operating_unit_id",
        "employee_id.contract_id",
        "employee_id.contract_id.date_start",
    )
    def _compute_current_info(self):
        for rec in self:
            emp = rec.employee_id
            rec.current_job_position_id = emp.job_position if emp else False
            rec.current_job_grade_id = emp.job_grade if emp else False
            rec.current_operating_unit_id = emp.default_operating_unit_id if emp else False

            job = getattr(emp, "job_position", False) or getattr(emp, "job_id", False) if emp else False
            cat = False
            if job and hasattr(job, "employee_category") and job.employee_category:
                raw_cat = str(job.employee_category).strip()
                if "non" in raw_cat.lower():
                    cat = "Non Managerial"
                elif "manag" in raw_cat.lower():
                    cat = "Managerial"
                else:
                    cat = raw_cat
            elif emp and emp.job_grade and hasattr(emp.job_grade, "job_category") and emp.job_grade.job_category:
                cat = emp.job_grade.job_category

            rec.current_job_category = cat or False

            if emp:
                pos_d, loc_d = rec._get_employee_movement_dates(emp)
                rec.date_in_current_position = pos_d or False
                rec.date_in_current_location = loc_d or False
            else:
                rec.date_in_current_position = False
                rec.date_in_current_location = False

            contract = getattr(emp, 'contract_id', False) if emp else False
            rec.contract_start_date = getattr(contract, 'date_start', False) if contract else False

    @api.depends("employee_id")
    def _compute_total_experience(self):
        today = date.today()
        for rec in self:
            if rec.employee_id:
                emp = rec.employee_id
                hire_d = (
                    getattr(emp, 'service_start_date', False)
                    or getattr(emp, 'service_hire_date', False)
                    or getattr(emp, 'start_date', False)
                    or getattr(emp, 'first_contract_date', False)
                    or getattr(emp, 'joining_date', False)
                )
                if hire_d:
                    rec.total_experience_years = round((today - hire_d).days / 365.25, 2)
                elif getattr(emp, 'months_of_service', False):
                    rec.total_experience_years = round(emp.months_of_service / 12.0, 2)
                else:
                    rec.total_experience_years = 0.0
            else:
                rec.total_experience_years = 0.0

    @api.depends("employee_id")
    def _compute_pms_score(self):
        for rec in self:
            if rec.employee_id:
                ver = self.env["hr.version"].search([("employee_id", "=", rec.employee_id.id)], order="id desc", limit=1)
                if ver and ver.pms_score:
                    rec.pms_score = ver.pms_score
                elif rec.employee_id.contract_id and getattr(rec.employee_id.contract_id, "pms_score", False):
                    rec.pms_score = rec.employee_id.contract_id.pms_score
                else:
                    rec.pms_score = rec.pms_score or 0.0
            else:
                rec.pms_score = 0.0

    @api.depends("date_in_current_position", "date_in_current_location")
    def _compute_service_years(self):
        today = date.today()
        for rec in self:
            rec.service_years_current_position = (
                (today - rec.date_in_current_position).days / 365.25
                if rec.date_in_current_position else 0.0
            )
            rec.service_years_current_location = (
                (today - rec.date_in_current_location).days / 365.25
                if rec.date_in_current_location else 0.0
            )

    @api.depends(
        "disciplinary_status", "exchange_partner_disciplinary_status", "is_exchange_transfer",
        "current_job_grade_id",
        "target_job_grade_id", "target_job_position_id",
        "service_years_current_position", "service_years_current_location",
        "pms_score", "ineligible_until_date",
        "exchange_partner_employee_id", "exchange_partner_employee_id.job_grade",
        "exchange_partner_employee_id.default_operating_unit_id",
        "exchange_partner_request_id",
    )
    def _compute_eligibility(self):
        today = date.today()
        ICPSudo = self.env["ir.config_parameter"].sudo()
        block_first = ICPSudo.get_param("custom_recruitment.transfer_discipline_blocks_first_warning",
                                        "False") == "True"
        block_second = ICPSudo.get_param("custom_recruitment.transfer_discipline_blocks_second_warning",
                                         "False") == "True"

        try:
            min_pms = float(ICPSudo.get_param("custom_recruitment.transfer_min_pms_score", "75.0"))
        except ValueError:
            min_pms = 75.0

        try:
            min_service = float(ICPSudo.get_param("custom_recruitment.transfer_min_service_years", "1.0"))
        except ValueError:
            min_service = 1.0

        for rec in self:
            reasons = []

            is_cooling, until_date, cool_reason = get_employee_rejection_cooling_status(self.env, rec.employee_id)
            if is_cooling:
                rec.ineligible_until_date = until_date
                reasons.append(cool_reason)
            elif rec.ineligible_until_date and rec.ineligible_until_date >= today:
                reasons.append(
                    _("Employee is ineligible for transfers until %s due to a previous transfer refusal.")
                    % rec.ineligible_until_date
                )

            grade_match = (
                    bool(rec.current_job_grade_id)
                    and bool(rec.target_job_grade_id)
                    and rec.current_job_grade_id == rec.target_job_grade_id
            )
            rec.grade_restriction_ok = grade_match
            if not rec.grade_restriction_ok:
                reasons.append(
                    _("Target vacancy job grade (%s) does not match employee's current job grade (%s).")
                    % (
                        rec.target_job_grade_id.grade_name if rec.target_job_grade_id else _("Not Set"),
                        rec.current_job_grade_id.grade_name if rec.current_job_grade_id else _("Not Set"),
                    )
                )

            rec.service_rule_ok = (
                    rec.service_years_current_position >= min_service
                    and rec.service_years_current_location >= min_service
            )
            if not rec.service_rule_ok:
                reasons.append(
                    _("Employee has less than %.2f years of service in current position "
                      "(%.2f yr) and/or location (%.2f yr). Minimum %.2f years required in both ")
                    % (min_service, rec.service_years_current_position, rec.service_years_current_location, min_service)
                )

            if rec.pms_score < min_pms:
                reasons.append(
                    _("Employee PMS Score (%.1f%%) is below the mandatory minimum threshold of %.1f%% .")
                    % (rec.pms_score, min_pms)
                )

            if rec.disciplinary_status == "last_written_warning":
                reasons.append(
                    _("Employee has an active Last Written Warning. This blocks transfer eligibility.")
                )
            elif rec.disciplinary_status == "first_warning" and block_first:
                reasons.append(
                    _("Employee has an active First Warning, which is configured to block transfer eligibility.")
                )
            elif rec.disciplinary_status == "second_warning" and block_second:
                reasons.append(
                    _("Employee has an active Second Warning, which is configured to block transfer eligibility.")
                )

            if rec.is_exchange_transfer:
                exchange_ok = True
                if not rec.exchange_partner_employee_id:
                    reasons.append(_("Please select an Exchange Partner Employee from the requested branch."))
                    exchange_ok = False
                else:
                    partner = rec.exchange_partner_employee_id
                    partner_grade = getattr(partner, 'job_grade', False)

                    # 1. Exact same grade constraint
                    if rec.current_job_grade_id and partner_grade and rec.current_job_grade_id != partner_grade:
                        reasons.append(
                            _("Exchange Transfer is strictly limited to employees of the same job grade. "
                              "Your grade is '%s', but exchange partner '%s' has grade '%s'.")
                            % (
                                rec.current_job_grade_id.grade_name if rec.current_job_grade_id else _("Not Set"),
                                partner.name,
                                partner_grade.grade_name if partner_grade else _("Not Set"),
                            )
                        )
                        exchange_ok = False

                    # 2. Partner must belong to requested operating unit
                    partner_ou = getattr(partner, 'default_operating_unit_id', False) or getattr(partner, 'operating_unit_id', False)
                    if rec.requested_operating_unit_id and partner_ou and partner_ou != rec.requested_operating_unit_id:
                        reasons.append(
                            _("Exchange partner '%s' is in branch '%s', which does not match requested branch '%s'.")
                            % (partner.name, partner_ou.name, rec.requested_operating_unit_id.name)
                        )
                        exchange_ok = False

                    # 3. Disciplinary status check for both employees
                    if rec.disciplinary_status != "none" or rec.exchange_partner_disciplinary_status != "none":
                        reasons.append(
                            _("Exchange Transfer requires zero active disciplinary records for both employees.")
                        )
                        exchange_ok = False

                    # 4. Same baseline service criteria for partner (at least 1 year in location & position)
                    if rec.exchange_partner_request_id:
                        p_pos_s = rec.exchange_partner_request_id.service_years_current_position
                        p_loc_s = rec.exchange_partner_request_id.service_years_current_location
                    else:
                        p_pos_d, p_loc_d = rec._get_employee_movement_dates(partner)
                        p_pos_s = ((today - p_pos_d).days / 365.25) if p_pos_d else 0.0
                        p_loc_s = ((today - p_loc_d).days / 365.25) if p_loc_d else 0.0

                    if p_pos_s < min_service or p_loc_s < min_service:
                        reasons.append(
                            _("Exchange partner '%s' has less than %.2f years of service in current position "
                              "(%.2f yr) and/or location (%.2f yr). Minimum %.2f years required in both.")
                            % (partner.name, min_service, p_pos_s, p_loc_s, min_service)
                        )
                        exchange_ok = False

                    # 5. Cooling period check for exchange partner
                    if rec.exchange_partner_request_id and rec.exchange_partner_request_id.ineligible_until_date and rec.exchange_partner_request_id.ineligible_until_date >= today:
                        reasons.append(
                            _("Exchange partner '%s' is ineligible for transfers until %s due to a previous transfer refusal.")
                            % (partner.name, rec.exchange_partner_request_id.ineligible_until_date)
                        )
                        exchange_ok = False

                rec.exchange_transfer_ok = exchange_ok
            else:
                rec.exchange_transfer_ok = True

            rec.ineligibility_reason = "\n".join(reasons) if reasons else False
            rec.eligibility_status = "ineligible" if reasons else "eligible"

    @api.depends('employee_id')
    def _compute_disciplinary_status(self):
        for rec in self:
            if rec.employee_id and 'discipline.case' in self.env:
                active_cases = self.env['discipline.case'].search([
                    ('employee_id', '=', rec.employee_id.id),
                    ('state', 'not in', ['revoked', 'closed']),
                ])
                if active_cases:
                    severities = set(active_cases.mapped('severity_level'))
                    punishments = set(active_cases.mapped('punishment_type'))
                    if {'level_1', 'level_2'} & severities or {'dismissal', 'final_warning_penalty'} & punishments:
                        rec.disciplinary_status = 'last_written_warning'
                    elif 'level_3' in severities or 'second_warning_penalty' in punishments:
                        rec.disciplinary_status = 'second_warning'
                    elif 'level_4' in severities or 'first_warning_penalty' in punishments:
                        rec.disciplinary_status = 'first_warning'
                    else:
                        rec.disciplinary_status = 'last_written_warning'
                else:
                    rec.disciplinary_status = 'none'
            else:
                rec.disciplinary_status = 'none'

    @api.depends('exchange_partner_employee_id')
    def _compute_exchange_partner_disciplinary_status(self):
        for rec in self:
            if rec.exchange_partner_employee_id and 'discipline.case' in self.env:
                active_cases = self.env['discipline.case'].search([
                    ('employee_id', '=', rec.exchange_partner_employee_id.id),
                    ('state', 'not in', ['revoked', 'closed']),
                ])
                if active_cases:
                    severities = set(active_cases.mapped('severity_level'))
                    punishments = set(active_cases.mapped('punishment_type'))
                    if {'level_1', 'level_2'} & severities or {'dismissal', 'final_warning_penalty'} & punishments:
                        rec.exchange_partner_disciplinary_status = 'last_written_warning'
                    elif 'level_3' in severities or 'second_warning_penalty' in punishments:
                        rec.exchange_partner_disciplinary_status = 'second_warning'
                    elif 'level_4' in severities or 'first_warning_penalty' in punishments:
                        rec.exchange_partner_disciplinary_status = 'first_warning'
                    else:
                        rec.exchange_partner_disciplinary_status = 'last_written_warning'
                else:
                    rec.exchange_partner_disciplinary_status = 'none'
            else:
                rec.exchange_partner_disciplinary_status = 'none'

    @api.depends("is_exchange_transfer", "current_job_grade_id", "exchange_partner_employee_id", "exchange_partner_employee_id.job_grade")
    def _compute_exchange_grade_match(self):
        for rec in self:
            if rec.is_exchange_transfer and rec.exchange_partner_employee_id and rec.current_job_grade_id:
                partner_grade = getattr(rec.exchange_partner_employee_id, 'job_grade', False)
                rec.exchange_grade_match_ok = bool(partner_grade and partner_grade == rec.current_job_grade_id)
            else:
                rec.exchange_grade_match_ok = False

    @api.depends("is_exchange_transfer", "exchange_partner_employee_id", "exchange_partner_request_id")
    def _compute_exchange_partner_service_info(self):
        today = date.today()
        for rec in self:
            if rec.is_exchange_transfer and rec.exchange_partner_employee_id:
                if rec.exchange_partner_request_id:
                    rec.exchange_partner_service_years_location = rec.exchange_partner_request_id.service_years_current_location
                    rec.exchange_partner_service_years_position = rec.exchange_partner_request_id.service_years_current_position
                else:
                    p_pos_d, p_loc_d = rec._get_employee_movement_dates(rec.exchange_partner_employee_id)
                    rec.exchange_partner_service_years_position = round((today - p_pos_d).days / 365.25, 2) if p_pos_d else 0.0
                    rec.exchange_partner_service_years_location = round((today - p_loc_d).days / 365.25, 2) if p_loc_d else 0.0
            else:
                rec.exchange_partner_service_years_location = 0.0
                rec.exchange_partner_service_years_position = 0.0

    @api.depends("is_exchange_transfer", "requested_operating_unit_id", "target_operating_unit_id", "current_operating_unit_id", "current_job_grade_id", "employee_id")
    def _compute_allowed_exchange_partner_employees(self):
        for rec in self:
            if not rec.is_exchange_transfer:
                rec.allowed_exchange_partner_employee_ids = self.env["hr.employee"].browse()
                continue
            curr_ou = rec.current_operating_unit_id
            req_ou = rec.requested_operating_unit_id or rec.target_operating_unit_id
            if not req_ou:
                rec.allowed_exchange_partner_employee_ids = self.env["hr.employee"].browse()
                continue

            emp_domain = [
                ("default_operating_unit_id", "=", req_ou.id),
                ("active", "=", True),
            ]
            if rec.current_job_grade_id:
                emp_domain.append(("job_grade", "=", rec.current_job_grade_id.id))
            if rec.employee_id:
                emp_domain.append(("id", "!=", rec.employee_id.id))

            allowed_emps = self.env["hr.employee"].search(emp_domain)

            if curr_ou:
                req_domain = [
                    ("state", "in", ("draft", "submitted", "under_review", "approved")),
                    ("current_operating_unit_id", "=", req_ou.id),
                    "|",
                    ("requested_operating_unit_id", "=", curr_ou.id),
                    ("target_operating_unit_id", "=", curr_ou.id),
                ]
                if rec.current_job_grade_id:
                    req_domain.append(("current_job_grade_id", "=", rec.current_job_grade_id.id))
                if rec.employee_id:
                    req_domain.append(("employee_id", "!=", rec.employee_id.id))
                if rec._origin.id:
                    req_domain.append(("id", "!=", rec._origin.id))

                partner_reqs = self.env["employee.transfer.request"].search(req_domain)
                allowed_emps |= partner_reqs.mapped("employee_id")

            rec.allowed_exchange_partner_employee_ids = allowed_emps

    @api.depends("disciplinary_status")
    def _compute_discipline_deduction(self):
        for rec in self:
            rec.discipline_deduction_percent = DISCIPLINE_DEDUCTION.get(rec.disciplinary_status, 0.0)

    @api.depends(
        "target_vacancy_id", "target_vacancy_id.job_grade", "target_vacancy_id.job_position",
        "target_vacancy_id.operating_unit_id",
        "current_job_grade_id",
        "requested_operating_unit_id", "current_job_position_id",
    )
    def _compute_target_info(self):
        for rec in self:
            if rec.target_vacancy_id:
                rec.target_job_grade_id = rec.target_vacancy_id.job_grade
                rec.target_job_position_id = rec.target_vacancy_id.job_position
                rec.target_operating_unit_id = rec.target_vacancy_id.operating_unit_id
            else:
                if rec.target_job_position_id:
                    job_grade = getattr(rec.target_job_position_id, "grade", False) or getattr(rec.target_job_position_id, "job_grade_id", False)
                    if job_grade:
                        rec.target_job_grade_id = job_grade
                    elif not rec.target_job_grade_id:
                        rec.target_job_grade_id = rec.current_job_grade_id
                else:
                    rec.target_job_grade_id = rec.current_job_grade_id
                rec.target_operating_unit_id = rec.requested_operating_unit_id

    def _inverse_target_job_position(self):
        for rec in self:
            if rec.target_job_position_id:
                job_grade = getattr(rec.target_job_position_id, "grade", False) or getattr(rec.target_job_position_id, "job_grade_id", False)
                if job_grade:
                    rec.target_job_grade_id = job_grade

    @api.depends("requested_operating_unit_id", "current_job_grade_id", "employee_id")
    def _compute_allowed_target_job_positions(self):
        OUJobPos = self.env["operating.unit.job.position"]
        HrEmployee = self.env["hr.employee"]
        JobVacancy = self.env["job.vacancy"]
        HrJob = self.env["hr.job"]

        for rec in self:
            grade = rec.current_job_grade_id
            ou = rec.requested_operating_unit_id or rec.target_operating_unit_id

            if not grade:
                rec.allowed_target_job_position_ids = HrJob.browse()
                continue

            if ou:
                # 1. Positions established in this OU with matching grade
                ou_lines = OUJobPos.search([
                    ("operating_unit_id", "=", ou.id),
                    "|", ("job_grade_id", "=", grade.id), ("job_position_id.grade", "=", grade.id),
                ])
                p1 = ou_lines.mapped("job_position_id")

                # 2. Positions held by active employees in this OU with matching grade
                ou_emps = HrEmployee.search([
                    ("default_operating_unit_id", "=", ou.id),
                    ("job_grade", "=", grade.id),
                    ("active", "=", True),
                ])
                p2 = ou_emps.mapped("job_position")

                # 3. Positions from published/active vacancies in this OU with matching grade
                ou_vacs = JobVacancy.search([
                    ("operating_unit_id", "=", ou.id),
                    "|", ("job_grade", "=", grade.id), ("job_position.grade", "=", grade.id),
                ])
                p3 = ou_vacs.mapped("job_position")

                allowed = (p1 | p2 | p3).filtered(lambda j: j.active)
                if rec.current_job_position_id and getattr(rec.current_job_position_id, "grade", False) == grade:
                    allowed |= rec.current_job_position_id
                rec.allowed_target_job_position_ids = allowed
            else:
                # No OU selected yet: filter all active jobs holding this grade
                all_grade_jobs = HrJob.search([
                    ("active", "=", True),
                    ("grade", "=", grade.id),
                ])
                ou_pos_with_grade = OUJobPos.search([("job_grade_id", "=", grade.id)]).mapped("job_position_id")
                rec.allowed_target_job_position_ids = (all_grade_jobs | ou_pos_with_grade).filtered(lambda j: j.active)

    @api.onchange("requested_operating_unit_id", "current_job_grade_id")
    def _onchange_requested_ou_filter_positions(self):
        self._compute_allowed_target_job_positions()
        # During transfer request creation, target job position is optional and determined during committee minutes.
        if self.target_job_position_id and self.allowed_target_job_position_ids and self.target_job_position_id not in self.allowed_target_job_position_ids:
            self.target_job_position_id = False
        return {
            "domain": {
                "target_job_position_id": [("id", "in", self.allowed_target_job_position_ids.ids)]
            }
        }

    @api.onchange("target_job_position_id")
    def _onchange_target_job_position_id(self):
        for rec in self:
            if rec.target_job_position_id:
                job_grade = getattr(rec.target_job_position_id, "grade", False) or getattr(rec.target_job_position_id, "job_grade_id", False)
                if job_grade:
                    rec.target_job_grade_id = job_grade
            elif rec.current_job_grade_id:
                rec.target_job_grade_id = rec.current_job_grade_id

    @api.onchange("is_exchange_transfer", "requested_operating_unit_id", "target_operating_unit_id", "current_operating_unit_id", "current_job_grade_id")
    def _onchange_exchange_transfer_filter(self):
        if not self.is_exchange_transfer:
            self.exchange_partner_employee_id = False
            self.exchange_partner_request_id = False
            return {"domain": {"exchange_partner_employee_id": []}}

        curr_ou = self.current_operating_unit_id
        req_ou = self.requested_operating_unit_id or self.target_operating_unit_id
        if not req_ou:
            return {"domain": {"exchange_partner_employee_id": [("id", "=", False)]}}

        emp_domain = [
            ("default_operating_unit_id", "=", req_ou.id),
            ("active", "=", True),
        ]
        if self.current_job_grade_id:
            emp_domain.append(("job_grade", "=", self.current_job_grade_id.id))
        if self.employee_id:
            emp_domain.append(("id", "!=", self.employee_id.id))

        allowed_emps = self.env["hr.employee"].search(emp_domain)

        if curr_ou:
            req_domain = [
                ("state", "in", ("draft", "submitted", "under_review", "approved")),
                ("current_operating_unit_id", "=", req_ou.id),
                "|",
                ("requested_operating_unit_id", "=", curr_ou.id),
                ("target_operating_unit_id", "=", curr_ou.id),
            ]
            if self.current_job_grade_id:
                req_domain.append(("current_job_grade_id", "=", self.current_job_grade_id.id))
            if self.employee_id:
                req_domain.append(("employee_id", "!=", self.employee_id.id))
            if self._origin.id:
                req_domain.append(("id", "!=", self._origin.id))

            partner_reqs = self.env["employee.transfer.request"].search(req_domain)
            allowed_emps |= partner_reqs.mapped("employee_id")

        partner_emp_ids = allowed_emps.ids

        if self.exchange_partner_employee_id and self.exchange_partner_employee_id.id not in partner_emp_ids:
            self.exchange_partner_employee_id = False
            self.exchange_partner_request_id = False

        return {
            "domain": {
                "exchange_partner_employee_id": [("id", "in", partner_emp_ids)]
            }
        }

    @api.onchange("exchange_partner_employee_id")
    def _onchange_exchange_partner_employee_id_auto_link(self):
        if not self.exchange_partner_employee_id:
            self.exchange_partner_request_id = False
            return

        curr_ou = self.current_operating_unit_id
        req_ou = self.requested_operating_unit_id or self.target_operating_unit_id

        domain = [
            ("employee_id", "=", self.exchange_partner_employee_id.id),
            ("state", "in", ("draft", "submitted", "under_review", "approved")),
        ]
        if curr_ou and req_ou:
            domain.extend([
                ("current_operating_unit_id", "=", req_ou.id),
                "|",
                ("requested_operating_unit_id", "=", curr_ou.id),
                ("target_operating_unit_id", "=", curr_ou.id),
            ])
        if self._origin.id:
            domain.append(("id", "!=", self._origin.id))

        match_req = self.env["employee.transfer.request"].search(domain, order="request_date asc", limit=1)
        if match_req:
            self.exchange_partner_request_id = match_req.id
            self.exchange_partner_disciplinary_status = match_req.disciplinary_status

    @api.constrains("is_exchange_transfer", "exchange_partner_employee_id", "current_job_grade_id")
    def _check_exchange_transfer_grade_match(self):
        for rec in self:
            if rec.is_exchange_transfer and rec.exchange_partner_employee_id:
                partner_grade = getattr(rec.exchange_partner_employee_id, 'job_grade', False)
                if rec.current_job_grade_id and partner_grade and rec.current_job_grade_id != partner_grade:
                    raise ValidationError(_(
                        "Exchange Transfer is strictly limited to employees of the same job grade.\n"
                        "• Requesting Employee (%s): Grade %s\n"
                        "• Exchange Partner (%s): Grade %s\n"
                        "Direct swap is not permitted between different job grades."
                    ) % (
                        rec.employee_id.name,
                        rec.current_job_grade_id.grade_name if rec.current_job_grade_id else _("Not Set"),
                        rec.exchange_partner_employee_id.name,
                        partner_grade.grade_name if partner_grade else _("Not Set"),
                    ))

    @api.depends(
        "requested_operating_unit_id",
        "target_operating_unit_id",
        "target_job_position_id",
        "current_job_position_id",
        "state",
        "eligibility_status",
        "request_date",
        "total_experience_years",
        "service_years_current_location",
        "pms_score",
        "supervisor_recommendation_score",
        "discipline_deduction_percent"
    )
    def _compute_final_assessment_score(self):
        ICPSudo = self.env["ir.config_parameter"].sudo()

        def _weight(param, default):
            try:
                return float(ICPSudo.get_param(param, str(default))) / 100.0
            except ValueError:
                return default / 100.0

        w_pms = _weight("custom_recruitment.transfer_weight_pms", 30.0)
        w_app = _weight("custom_recruitment.transfer_weight_application_date", 20.0)
        w_exp = _weight("custom_recruitment.transfer_weight_experience", 20.0)
        w_loc = _weight("custom_recruitment.transfer_weight_service_location", 20.0)
        w_rec = _weight("custom_recruitment.transfer_weight_recommendation", 10.0)

        pools = {}
        for rec in self:
            ou_id = rec.requested_operating_unit_id.id or rec.target_operating_unit_id.id or False
            pos_id = rec.target_job_position_id.id or rec.current_job_position_id.id or False
            key = (ou_id, pos_id)
            pools.setdefault(key, self.env["employee.transfer.request"])
            pools[key] |= rec

        for (ou_id, pos_id), batch in pools.items():
            if not ou_id:
                for rec in batch:
                    rec.final_assessment_score = 0.0
                    rec.transfer_suitability_score = 0.0
                    rec.current_ranking = 0
                continue

            domain = [
                ("state", "in", ("submitted", "under_review", "approved")),
                ("eligibility_status", "=", "eligible"),
                "|",
                ("requested_operating_unit_id", "=", ou_id),
                ("target_operating_unit_id", "=", ou_id),
            ]
            if pos_id:
                domain.extend([
                    "|",
                    ("target_job_position_id", "=", pos_id),
                    ("current_job_position_id", "=", pos_id),
                ])
            pool_requests = self.env["employee.transfer.request"].sudo().search(domain) | batch.sudo()

            def _matches_pool(r):
                if r.eligibility_status != "eligible":
                    return False
                r_ou = r.requested_operating_unit_id.id or r.target_operating_unit_id.id
                r_pos = r.target_job_position_id.id or r.current_job_position_id.id
                if r_ou != ou_id:
                    return False
                if pos_id and r_pos != pos_id:
                    return False
                return True

            eligible_pool = pool_requests.filtered(_matches_pool)
            if not eligible_pool:
                for rec in batch:
                    rec.final_assessment_score = 0.0
                    rec.transfer_suitability_score = 0.0
                    rec.current_ranking = 0
                continue

            dates = [d for d in eligible_pool.mapped("request_date") if d]
            min_date = min(dates) if dates else fields.Date.today()
            max_date = max(dates) if dates else min_date
            date_span = (max_date - min_date).days or 1
            max_experience = max(eligible_pool.mapped("total_experience_years")) or 1.0
            max_location_years = max(eligible_pool.mapped("service_years_current_location")) or 1.0

            scored = []
            for req in eligible_pool:
                if req.target_vacancy_id:
                    # Transfer vacancy applicants receive 100% application date mark regardless of registration day.
                    application_score = 100.0
                else:
                    req_d = req.request_date or min_date
                    days_from_earliest = (req_d - min_date).days
                    application_score = 100.0 * (1 - (days_from_earliest / date_span)) if date_span else 100.0
                experience_score = (
                    100.0 * (req.total_experience_years / max_experience) if max_experience else 0.0
                )
                location_score = (
                    100.0 * (req.service_years_current_location / max_location_years)
                    if max_location_years else 0.0
                )
                pms_score = req.pms_score or 0.0
                recommendation_score = req.supervisor_recommendation_score or 0.0
                deduction = req.discipline_deduction_percent or 0.0
                weighted_total = (
                        application_score * w_app
                        + experience_score * w_exp
                        + location_score * w_loc
                        + pms_score * w_pms
                        + recommendation_score * w_rec
                )
                final_score = max(0.0, weighted_total - deduction)
                scored.append((req, final_score))

            # BRD Tie-breaking: Final score DESC, Female candidates higher, PMS score DESC, earlier request date
            scored.sort(
                key=lambda t: (
                    round(t[1], 4),
                    1 if (t[0].employee_id.gender or t[0].gender) == 'female' else 0,
                    t[0].pms_score or 0.0,
                    -(t[0].request_date.toordinal() if t[0].request_date else 0)
                ),
                reverse=True
            )

            batch_map = {r.id: r for r in batch}
            for idx, (req, score) in enumerate(scored, start=1):
                if req.id in batch_map:
                    target_rec = batch_map[req.id]
                    target_rec.final_assessment_score = round(score, 2)
                    target_rec.transfer_suitability_score = round(score, 2)
                    target_rec.current_ranking = idx
            for rec in batch:
                if rec.eligibility_status != "eligible":
                    rec.final_assessment_score = 0.0
                    rec.transfer_suitability_score = 0.0
                    rec.current_ranking = 0

    @api.onchange("employee_id")
    def _onchange_employee_auto_dates(self):
        for rec in self:
            if rec.employee_id:
                pos_d, loc_d = rec._get_employee_movement_dates(rec.employee_id)
                rec.date_in_current_position = pos_d or False
                rec.date_in_current_location = loc_d or False

    def action_submit(self):
        for rec in self:
            if rec.target_vacancy_id:
                raise ValidationError(
                    _("A Target Vacancy cannot be selected at submission time.")
                )
            missing = []
            if not rec.requested_operating_unit_id:
                missing.append(_("Requested Operating Unit"))
            if not rec.reason_for_transfer:
                missing.append(_("Reason for Transfer"))
            if not rec.current_job_category:
                missing.append(_("Job Category"))
            if missing:
                raise ValidationError(
                    _("Please complete the following before submitting:\n- %s")
                    % "\n- ".join(missing)
                )
            if rec.eligibility_status == "ineligible":
                raise ValidationError(
                    _("Cannot submit transfer request. Employee fails eligibility requirements:\n\n%s")
                    % (rec.ineligibility_reason or _("Unknown reason."))
                )
            duplicate = self.env["employee.transfer.request"].search([
                ("employee_id", "=", rec.employee_id.id),
                ("state", "in", ("submitted", "under_review", "approved")),
                ("id", "!=", rec.id),
            ], limit=1)
            if duplicate:
                raise ValidationError(
                    _("You already have an active transfer request (%s).") % duplicate.name
                )
            rec.write({
                "state": "submitted",
                "submitted_by_user_id": self.env.user.id,
            })
            rec.message_post(body=_("Transfer request submitted by %s.") % self.env.user.name)
            self._notify_hr_of_submission(rec)

            ou = rec.requested_operating_unit_id or rec.target_operating_unit_id
            pos = rec.target_job_position_id or rec.current_job_position_id
            if ou:
                domain = [
                    ("state", "in", ("submitted", "under_review", "approved")),
                    ("eligibility_status", "=", "eligible"),
                    "|",
                    ("requested_operating_unit_id", "=", ou.id),
                    ("target_operating_unit_id", "=", ou.id),
                ]
                if pos:
                    domain.extend([
                        "|",
                        ("target_job_position_id", "=", pos.id),
                        ("current_job_position_id", "=", pos.id),
                    ])
                competing_pool = self.env["employee.transfer.request"].search(domain)
                if competing_pool:
                    competing_pool._compute_final_assessment_score()

            if rec.is_exchange_transfer and rec.exchange_partner_employee_id:
                if not rec.exchange_partner_request_id and ou and rec.current_operating_unit_id:
                    p_req = self.env["employee.transfer.request"].search([
                        ("employee_id", "=", rec.exchange_partner_employee_id.id),
                        ("state", "in", ("draft", "submitted", "under_review", "approved")),
                        ("current_operating_unit_id", "=", ou.id),
                        "|",
                        ("requested_operating_unit_id", "=", rec.current_operating_unit_id.id),
                        ("target_operating_unit_id", "=", rec.current_operating_unit_id.id),
                    ], order="request_date asc", limit=1)
                    if p_req:
                        rec.exchange_partner_request_id = p_req.id
                if rec.exchange_partner_request_id:
                    rec.exchange_partner_request_id.write({
                        "is_exchange_transfer": True,
                        "exchange_partner_employee_id": rec.employee_id.id,
                        "exchange_partner_request_id": rec.id,
                        "exchange_partner_disciplinary_status": rec.disciplinary_status,
                    })

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Request Submitted'),
                'message': _('Transfer request submitted successfully.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            },
        }

    def _notify_hr_of_submission(self, rec):
        hr_group = self.env.ref("hr.group_hr_user", raise_if_not_found=False)
        if not hr_group:
            return
        body = _(
            "A new Employee Transfer Request <b>%(ref)s</b> has been submitted by "
            "<b>%(employee)s</b> (Current Grade: %(grade)s)."
        ) % {
                   "ref": rec.name,
                   "employee": rec.employee_id.name,
                   "grade": rec.current_job_grade_id.grade_name if rec.current_job_grade_id else _("N/A"),
               }
        rec.message_post(body=body)

    def _notify_manager_of_under_review(self, rec):
        # Identify manager: coach_id under hr.employee table (fallback parent_id)
        manager = rec.employee_id.coach_id or rec.employee_id.parent_id
        if not manager:
            return

        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
        req_url = f"{base_url.rstrip('/')}/recruitment/transfer_recommendation/{rec.id}" if base_url else f"/recruitment/transfer_recommendation/{rec.id}"
        body = Markup(
            f"<p>Transfer request <b>{escape(rec.name or '')}</b> for employee <b>{escape(rec.employee_id.name or '')}</b> is now <b>Under Review</b>.</p>"
            f"<p>As the direct manager/supervisor (coach), please click below to open the recommendation form and provide the <b>Supervisor Recommendation Score (0-100%)</b>.</p>"
            f"<div style='margin-top: 10px; margin-bottom: 12px;'>"
            f"<a href='{req_url}' target='_blank' style='display: inline-block; padding: 8px 16px; background-color: #541718; color: #ffffff !important; text-decoration: none; border-radius: 4px; font-weight: bold; font-size: 13px;'>"
            f"👉 Provide Recommendation Score ({escape(rec.name or '')})"
            f"</a>"
            f"</div>"
        )

        # 1. Post to Chatter & In-App Discuss / Inbox Notification
        if manager.user_id and manager.user_id.partner_id:
            partner = manager.user_id.partner_id
            msg = rec.message_post(
                body=body,
                partner_ids=[partner.id],
                message_type="notification",
                subtype_xmlid="mail.mt_comment",
            )
            # Ensure in-app notification in Odoo Discuss Inbox & Notification badge
            # regardless of whether the user's notification preference is email or inbox
            notif = self.env['mail.notification'].sudo().search([
                ('mail_message_id', '=', msg.id),
                ('res_partner_id', '=', partner.id),
            ], limit=1)
            if notif:
                notif.sudo().write({'notification_type': 'inbox', 'is_read': False})
            else:
                self.env['mail.notification'].sudo().create({
                    'mail_message_id': msg.id,
                    'res_partner_id': partner.id,
                    'notification_type': 'inbox',
                    'is_read': False,
                })
            try:
                channel = self.env["discuss.channel"].sudo()._get_or_create_chat(partners_to=[partner.id])
                if channel:
                    channel.message_post(body=body, message_type="comment", subtype_xmlid="mail.mt_comment")
            except Exception:
                pass
            try:
                self.env['bus.bus'].sudo()._sendone(
                    partner,
                    'notification',
                    {
                        'type': 'warning',
                        'title': _('Action Required: Provide Supervisor Recommendation Score'),
                        'message': body,
                        'sticky': True,
                    }
                )
            except Exception:
                pass
        else:
            rec.message_post(body=body)

        # 2. Direct Email to Manager
        manager_email = manager.work_email or (manager.user_id.email if manager.user_id else False)
        if manager_email:
            email_from = self.env.company.email or self.env.user.email_formatted or "noreply@bunnabank.com"
            try:
                mail_values = {
                    "subject": _("Action Required: Provide Supervisor Recommendation Score - %s (%s)") % (rec.name, rec.employee_id.name),
                    "body_html": Markup("<div><p>%s</p></div>") % body,
                    "email_to": manager_email,
                    "email_from": email_from,
                }
                mail = self.env["mail.mail"].sudo().create(mail_values)
                try:
                    mail.send()
                except Exception:
                    pass
            except Exception:
                pass

        # 3. Create Activity Task for Manager
        if manager.user_id:
            try:
                rec.activity_schedule(
                    'mail.mail_activity_data_todo',
                    summary=_('Provide Supervisor Recommendation Score for Transfer Request'),
                    note=body,
                    user_id=manager.user_id.id,
                    date_deadline=date.today() + timedelta(days=3),
                )
            except Exception:
                pass

    def action_start_review(self):
        records = self.filtered(lambda r: r.state == "submitted")
        records.write({
            "state": "under_review",
            "reviewed_by_user_id": self.env.user.id,
        })
        for rec in records:
            rec.message_post(body=_("Transfer request is now under review by %s.") % self.env.user.name)
            self._notify_manager_of_under_review(rec)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Under Review'),
                'message': _('Transfer request is now under review and notification sent to manager/coach.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            },
        }

    def action_open_recommendation_wizard(self):
        self.ensure_one()
        if not self.is_supervisor:
            raise UserError(_("Only the direct supervisor (coach/manager) or HR may provide recommendation marks."))
        sup = self.employee_id.coach_id or self.employee_id.parent_id
        wiz = self.env['transfer.recommendation.wizard'].sudo().create({
            'transfer_request_id': self.id,
            'employee_id': self.employee_id.id,
            'current_position': self.current_job_position_id.name if self.current_job_position_id else (self.employee_id.job_id.name if self.employee_id.job_id else ''),
            'current_grade': self.current_job_grade_id.grade_name if self.current_job_grade_id else '',
            'current_work_unit': self.current_operating_unit_id.name if self.current_operating_unit_id else '',
            'current_department': self.department_id.name if self.department_id else '',
            'service_in_current_position': self.service_years_current_position or 0.0,
            'service_in_current_location': self.service_years_current_location or 0.0,
            'service_in_company': getattr(self, 'company_experience_years', False) or self.total_experience_years or 0.0,
            'total_experience': self.total_experience_years or 0.0,
            'pms_score': self.pms_score or 0.0,
            'requested_operating_unit': self.requested_operating_unit_id.name if self.requested_operating_unit_id else '',
            'alternate_location': self.alternate_location_preference_id.name if self.alternate_location_preference_id else '',
            'reason_for_transfer': self.reason_for_transfer or '',
            'supervisor_id': sup.id if sup else False,
            'evaluator_user_id': self.env.user.id,
            'recommendation_score': self.supervisor_recommendation_score or 0.0,
            'recommendation_remarks': getattr(self, 'supervisor_remarks', '') or '',
        })
        return {
            'name': _('Provide Supervisor Recommendation Score'),
            'type': 'ir.actions.act_window',
            'res_model': 'transfer.recommendation.wizard',
            'res_id': wiz.id,
            'view_mode': 'form',
            'target': 'new',
        }

    def action_bulk_start_review(self):
        """Bulk action to move multiple submitted transfer requests to under review."""
        if not self:
            return False

        user = self.env.user
        is_hr = (
            user.has_group("custom_recruitment.group_recruitment_officer")
            or user.has_group("custom_recruitment.group_recruitment_manager")
            or user.has_group("custom_recruitment.group_recruitment_administrator")
            or user.has_group("hr.group_hr_user")
            or user.has_group("hr.group_hr_manager")
            or self.env.is_admin()
        )
        if not is_hr:
            raise UserError(_("Only HR personnel can perform this action."))

        submitted_records = self.filtered(lambda r: r.state == "submitted")
        if not submitted_records:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('No Action Needed'),
                    'message': _('The selected request(s) are already Under Review or not in Submitted state.'),
                    'type': 'warning',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                },
            }

        valid_records = submitted_records.filtered(
            lambda r: not (r.employee_id.user_id and r.employee_id.user_id.id == user.id)
        )
        if not valid_records:
            raise ValidationError(_(
                "Segregation of Duties Violation: You cannot start review on your own transfer requests."
            ))

        valid_records.action_start_review()

        count = len(valid_records)
        msg = _("%d transfer request(s) moved to 'Under Review'. Notification sent to direct managers/coaches.") % count
        if len(submitted_records) > count:
            msg += _(" (Some requests were skipped because you are the requesting employee.)")

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Bulk Review Started'),
                'message': msg,
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            },
        }

    def action_search_matching_vacancies(self):
        self.ensure_one()
        if self.target_vacancy_id:
            raise UserError(_("A target vacancy is already linked to this request."))
        if not self.requested_operating_unit_id:
            raise UserError(_("Set a Requested Operating Unit before searching."))

        domain = [
            ("vacancy_status", "=", "published"),
            ("operating_unit_id", "=", self.requested_operating_unit_id.id),
            ("sourcing_type", "in", ("internal", "both")),
        ]
        if self.current_job_grade_id:
            domain.append(("job_grade", "=", self.current_job_grade_id.id))
        if self.current_job_category:
            domain.append(("employee_category", "=", self.current_job_category))

        matches = self.env["job.vacancy"].search(domain)
        if not matches:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('No Matching Vacancy Found'),
                    'message': _(
                        "No published vacancy currently matches '%s'.") % self.requested_operating_unit_id.name,
                    'type': 'warning',
                    'sticky': True,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                },
            }
        return {
            'type': 'ir.actions.act_window',
            'name': _('Matching Vacancies for %s') % self.name,
            'res_model': 'job.vacancy',
            'view_mode': 'list,form',
            'domain': [('id', 'in', matches.ids)],
            'target': 'current',
        }

    def action_create_lateral_vacancy(self):
        self.ensure_one()
        if self.target_vacancy_id:
            raise UserError(_("A target vacancy is already linked to this request."))
        if not self.requested_operating_unit_id:
            raise UserError(_("Set a Requested Operating Unit first."))
        if not self.current_job_position_id:
            raise UserError(_("This request has no current job position."))

        category = self.current_job_category or "Non Managerial"

        responsible_employee = self.env.user.employee_id
        vacancy_vals = {
            "job_position": self.current_job_position_id.id,
            "operating_unit_id": self.requested_operating_unit_id.id,
            "sourcing_type": "internal",
            "internal_movement_type": "lateral",
            "employee_category": category,
            "responsible": responsible_employee.id if responsible_employee else False,
            "opening_date": fields.Date.today(),
            "last_date_to_apply": fields.Date.today() + timedelta(days=30),
            "no_of_vacancies": 1,
            "vacancy_description": _(
                "Lateral Transfer Vacancy for transfer request %(ref)s."
            ) % {"ref": self.name},
            "vacancy_status": "published",
        }

        if self.current_job_level and "job_level" in self.env["job.vacancy"]._fields:
            vacancy_vals["job_level"] = self.current_job_level

        template_vacancy = self.env["job.vacancy"].search([
            ("job_position", "=", self.current_job_position_id.id),
            ("competency_line_ids", "!=", False),
        ], order="id desc", limit=1)

        competency_commands = [
            (0, 0, {
                "competency_id": line.competency_id.id,
                "required_level": line.required_level,
                "notes": line.notes,
            })
            for line in template_vacancy.competency_line_ids
        ] if template_vacancy else []

        if competency_commands:
            vacancy_vals["competency_line_ids"] = competency_commands
        else:
            vacancy_vals["vacancy_status"] = "draft"

        vacancy = self.env["job.vacancy"].create(vacancy_vals)
        self.target_vacancy_id = vacancy.id

        if competency_commands:
            self.message_post(
                body=_(
                    "Lateral Transfer Vacancy %(ref)s created and linked. "
                    "Competencies were copied from a previous vacancy for this "
                    "job position (%(src)s) — please review before publishing."
                ) % {"ref": vacancy.reference, "src": template_vacancy.reference}
            )
        else:
            self.message_post(
                body=_(
                    "Lateral Transfer Vacancy %(ref)s created as Draft and linked. "
                    "No previous vacancy was found for this job position to copy "
                    "competencies from — please add required competencies manually "
                    "before publishing."
                ) % {"ref": vacancy.reference}
            )

        return {
            'type': 'ir.actions.act_window',
            'name': _('Lateral Transfer Vacancy'),
            'res_model': 'job.vacancy',
            'res_id': vacancy.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def _get_selection_notification_html(self):
        self.ensure_one()
        emp = self.employee_id
        html = _(
            """
            <p>Date: %(today)s</p>
            <p>
                To: %(employee_name)s<br/>
                Employee ID: %(employee_id)s
            </p>
            <p><b>Subject: Employee Transfer Request Status</b></p>
            <p>Dear %(employee_name)s,</p>
            <p>
                Your request has been accepted by the HR team and is awaiting
                successful completion.
            </p>
            <p>
                Sincerely,<br/>
                Human Resources Department
            </p>
            """
        ) % {
                   "today": fields.Date.today().strftime("%B %d, %Y"),
                   "employee_name": emp.name or "",
                   "employee_id": emp.id,
               }
        return Markup(html)

    def _send_selection_notification(self):
        self.ensure_one()
        body = self._get_selection_notification_html()

        self.message_post(
            body=Markup("<b>Selection Notification sent to employee:</b>") + body,
            subtype_xmlid="mail.mt_note",
        )

        if self.active_email_address:
            try:
                mail_values = {
                    "subject": _("Transfer Request Accepted - %s") % self.name,
                    "body_html": body,
                    "email_to": self.active_email_address,
                    "auto_delete": True,
                }
                self.env["mail.mail"].sudo().create(mail_values).send()
            except Exception as e:
                self.message_post(
                    body=_("Could not email the Selection Notification to %s: %s")
                         % (self.active_email_address, str(e))
                )
        else:
            self.message_post(
                body=_("No work email on file for %s — Selection Notification was "
                       "only logged here, not emailed.") % self.employee_id.name
            )

    def action_approve(self):
        """HR administrative approval only. Confirms the request is valid
        and eligible. Does NOT change the employee's job/grade/operating
        unit — that only happens when this employee is selected via
        Transfer Committee Minutes (see action_complete_transfer)."""
        for rec in self:
            current_user = self.env.user

            if rec.state in ("draft", "submitted"):
                raise ValidationError(_(
                    "Cannot approve transfer request '%s'! The initial reviewer/manager has not reviewed and approved this request yet (Current Status: %s). "
                    "The request must be under review before HR approval."
                ) % (rec.name, rec.state))

            # STRICT Segregation of Duties Check 1: The user who clicked 'Start Review' CANNOT approve the request
            if rec.reviewed_by_user_id and rec.reviewed_by_user_id.id == current_user.id:
                raise ValidationError(_(
                    "Segregation of Duties Violation: You ('%s') clicked 'Start Review' for transfer request '%s'. "
                    "You are strictly prohibited from approving a request you reviewed. "
                    "To ensure segregation of duties in the approval hierarchy, the request MUST be approved by a DIFFERENT user."
                ) % (current_user.name, rec.name))

            # STRICT Segregation of Duties Check 2: The requesting employee cannot approve their own request
            if rec.employee_id.user_id and rec.employee_id.user_id.id == current_user.id:
                raise ValidationError(_(
                    "Segregation of Duties Violation: You ('%s') are the requesting employee for '%s'. "
                    "You are strictly prohibited from approving your own transfer request."
                ) % (current_user.name, rec.name))

            # STRICT Segregation of Duties Check 3: The user who submitted the request cannot approve it
            if rec.submitted_by_user_id and rec.submitted_by_user_id.id == current_user.id:
                raise ValidationError(_(
                    "Segregation of Duties Violation: You ('%s') submitted transfer request '%s'. "
                    "You are strictly prohibited from approving a request you submitted."
                ) % (current_user.name, rec.name))

            if rec.eligibility_status != "eligible":
                raise ValidationError(
                    _("This transfer request is not eligible:\n%s")
                    % (rec.ineligibility_reason or _("Unknown reason."))
                )
            rec.write({
                "state": "approved",
                "approved_by_user_id": current_user.id,
            })
            rec.message_post(
                body=_("Transfer request approved by HR (%s). The transfer will "
                       "take effect once this employee is selected through "
                       "the Transfer Committee Minutes ranking process.") % current_user.name
            )

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Request Approved'),
                'message': _('Approved. Transfer completes after Committee Minutes selection.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            },
        }

    def action_bulk_approve(self):
        """Bulk action to approve multiple transfer requests using the exact individual approval logic."""
        if not self:
            return False

        user = self.env.user
        is_hr = (
            user.has_group("custom_recruitment.group_recruitment_officer")
            or user.has_group("custom_recruitment.group_recruitment_manager")
            or user.has_group("custom_recruitment.group_recruitment_administrator")
            or user.has_group("hr.group_hr_user")
            or user.has_group("hr.group_hr_manager")
            or self.env.is_admin()
        )
        if not is_hr:
            raise UserError(_("Only HR personnel can perform this action."))

        under_review_records = self.filtered(lambda r: r.state == "under_review")
        if not under_review_records:
            if any(r.state in ("draft", "submitted") for r in self):
                raise ValidationError(_(
                    "Cannot approve transfer requests in 'Draft' or 'Submitted' status. "
                    "They must be moved to 'Under Review' first."
                ))
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('No Action Needed'),
                    'message': _('The selected transfer request(s) are already Approved or not ready for approval.'),
                    'type': 'warning',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                },
            }

        # Call existing action_approve() method to execute identical checks and approval logic
        under_review_records.action_approve()

        count = len(under_review_records)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Requests Approved'),
                'message': _('%d transfer request(s) approved successfully.') % count,
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            },
        }

    def action_execute_exchange_swap(self):
        """Directly executes the mutual exchange swap between the two employees:
        swaps their default_operating_unit_id on hr.employee and operating_unit_id on contract,
        creates transfer history records for both, logs chatter notes, and marks
        both requests as 'transferred' (Transfer Completed)."""
        self.ensure_one()
        if not self.is_exchange_transfer:
            raise UserError(_("This action is only applicable to Exchange Transfers."))

        if self.state not in ("submitted", "under_review", "approved"):
            raise UserError(_("Cannot execute exchange transfer in status '%s'.") % self.state)

        if self.eligibility_status != "eligible":
            raise ValidationError(
                _("Cannot execute exchange transfer because the eligibility criteria are not met:\n%s")
                % (self.ineligibility_reason or _("Eligibility check failed."))
            )

        if not self.exchange_partner_employee_id:
            raise ValidationError(_("No exchange partner employee selected."))

        emp_a = self.employee_id
        emp_b = self.exchange_partner_employee_id
        ou_a = self.current_operating_unit_id or emp_a.default_operating_unit_id
        ou_b = self.requested_operating_unit_id or emp_b.default_operating_unit_id

        if not ou_a or not ou_b:
            raise ValidationError(_("Both employees must have an assigned work unit to execute exchange."))

        # 1. Update Employee A to OU_B
        emp_a_vals = {"default_operating_unit_id": ou_b.id}
        if "operating_unit_id" in emp_a._fields:
            emp_a_vals["operating_unit_id"] = ou_b.id
        emp_a.with_context(
            job_history_reason='transfer',
            reason_for_movement='transfer',
            reason_for_change='transfer'
        ).sudo().write(emp_a_vals)
        if getattr(emp_a, "contract_id", False) and "operating_unit_id" in emp_a.contract_id._fields:
            emp_a.contract_id.sudo().write({"operating_unit_id": ou_b.id})
        if "hr.version" in self.env:
            ver_a = getattr(emp_a, "version_id", False) or self.env["hr.version"].sudo().search([
                ("employee_id", "=", emp_a.id), ("state", "in", ["open", "probation", "draft"])
            ], order="id desc", limit=1)
            if ver_a and "operating_unit_id" in ver_a._fields and (not getattr(emp_a, "contract_id", False) or ver_a.id != emp_a.contract_id.id):
                ver_a.sudo().write({"operating_unit_id": ou_b.id})

        # 2. Update Employee B to OU_A
        emp_b_vals = {"default_operating_unit_id": ou_a.id}
        if "operating_unit_id" in emp_b._fields:
            emp_b_vals["operating_unit_id"] = ou_a.id
        emp_b.with_context(
            job_history_reason='transfer',
            reason_for_movement='transfer',
            reason_for_change='transfer'
        ).sudo().write(emp_b_vals)
        if getattr(emp_b, "contract_id", False) and "operating_unit_id" in emp_b.contract_id._fields:
            emp_b.contract_id.sudo().write({"operating_unit_id": ou_a.id})
        if "hr.version" in self.env:
            ver_b = getattr(emp_b, "version_id", False) or self.env["hr.version"].sudo().search([
                ("employee_id", "=", emp_b.id), ("state", "in", ["open", "probation", "draft"])
            ], order="id desc", limit=1)
            if ver_b and "operating_unit_id" in ver_b._fields and (not getattr(emp_b, "contract_id", False) or ver_b.id != emp_b.contract_id.id):
                ver_b.sudo().write({"operating_unit_id": ou_a.id})

        today = fields.Date.today()

        # 3. Create Transfer History for Employee A
        self.env["hr.employee.transfer.history"].sudo().create({
            "employee_id": emp_a.id,
            "date": today,
            "transfer_reason": _("Mutual Exchange Transfer with %s") % emp_b.name,
            "from_operating_unit_id": ou_a.id,
            "from_department_id": emp_a.department_id.id if emp_a.department_id else False,
            "from_job_id": emp_a.job_position.id if emp_a.job_position else False,
            "from_grade_id": emp_a.job_grade.id if emp_a.job_grade else False,
            "to_operating_unit_id": ou_b.id,
            "to_department_id": emp_a.department_id.id if emp_a.department_id else False,
            "to_job_id": emp_a.job_position.id if emp_a.job_position else False,
            "to_grade_id": emp_a.job_grade.id if emp_a.job_grade else False,
        })

        # 4. Create Transfer History for Employee B
        self.env["hr.employee.transfer.history"].sudo().create({
            "employee_id": emp_b.id,
            "date": today,
            "transfer_reason": _("Mutual Exchange Transfer with %s") % emp_a.name,
            "from_operating_unit_id": ou_b.id,
            "from_department_id": emp_b.department_id.id if emp_b.department_id else False,
            "from_job_id": emp_b.job_position.id if emp_b.job_position else False,
            "from_grade_id": emp_b.job_grade.id if emp_b.job_grade else False,
            "to_operating_unit_id": ou_a.id,
            "to_department_id": emp_b.department_id.id if emp_b.department_id else False,
            "to_job_id": emp_b.job_position.id if emp_b.job_position else False,
            "to_grade_id": emp_b.job_grade.id if emp_b.job_grade else False,
        })

        # 5. Mark Request A as Transferred
        self.sudo().write({"state": "transferred"})
        self.message_post(body=_(
            "<b>Mutual Exchange Transfer Completed</b><br/>"
            "• Direct swap executed between <b>%s</b> and <b>%s</b>.<br/>"
            "• New Work Unit for %s: <b>%s</b><br/>"
            "• New Work Unit for %s: <b>%s</b>"
        ) % (emp_a.name, emp_b.name, emp_a.name, ou_b.name, emp_b.name, ou_a.name))

        # 6. Mark Paired Request B as Transferred if it exists
        partner_req = self.exchange_partner_request_id
        if partner_req and partner_req.state not in ("transferred", "rejected", "withdrawn"):
            partner_req.sudo().write({"state": "transferred"})
            partner_req.message_post(body=_(
                "<b>Mutual Exchange Transfer Completed</b><br/>"
                "• Direct swap executed with reciprocal request <b>%s</b>.<br/>"
                "• New Work Unit for %s: <b>%s</b>"
            ) % (self.name, emp_b.name, ou_a.name))

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Exchange Transfer Completed"),
                "message": _("Successfully swapped work units between %s and %s.") % (emp_a.name, emp_b.name),
                "type": "success",
                "sticky": False,
                "next": {"type": "ir.actions.client", "tag": "reload"},
            },
        }

    def _apply_preliminary_assignment(self):
        """Prepare the employee's preliminary organizational assignment (Operating Unit,
        Position, Job Grade) while waiting for Release Form completion without altering
        official assignment, salary, or job/transfer history."""
        for rec in self:
            emp = rec.employee_id
            if not emp or not hasattr(emp, "_set_preliminary_assignment"):
                continue
            target_ou = rec.target_operating_unit_id or rec.requested_operating_unit_id
            old_pos = (emp.job_position if hasattr(emp, "job_position") and emp.job_position else False) or emp.job_id
            target_pos = rec.target_job_position_id or old_pos
            target_grade = rec.target_job_grade_id or rec.current_job_grade_id or (target_pos.grade if target_pos and getattr(target_pos, "grade", False) else False) or emp.job_grade

            old_grade_id = emp.job_grade.id if emp.job_grade else False
            new_grade_id = target_grade.id if target_grade else old_grade_id
            old_pos_id = old_pos.id if old_pos else False
            new_pos_id = target_pos.id if target_pos else old_pos_id
            if old_grade_id and new_grade_id and old_grade_id != new_grade_id:
                m_type = "promotion"
            elif old_pos_id != new_pos_id:
                m_type = "lateral_transfer"
            else:
                m_type = "transfer"

            emp._set_preliminary_assignment(
                operating_unit=target_ou,
                job_position=target_pos,
                job_grade=target_grade,
                movement_type=m_type,
                selection_date=fields.Date.context_today(rec),
                source_model=rec._name,
                source_ref=rec.name,
            )
        return True

    def _clear_preliminary_assignment_on_emp(self):
        for rec in self:
            if rec.employee_id and hasattr(rec.employee_id, "_clear_preliminary_assignment"):
                rec.employee_id._clear_preliminary_assignment(
                    source_model=rec._name,
                    source_ref=rec.name,
                )

    def action_complete_transfer(self):
        """Executes the actual transfer: updates the employee's job
        position/grade/operating unit, updates the contract, logs job
        history and transfer history, and sends the selection
        notification. Called from same-unit offer acceptance or
        TransferRequestReleaseWizard.action_confirm_release()."""
        for rec in self:
            if rec.state == "transferred":
                continue
            if rec.state not in ("approved", "pending_release"):
                raise UserError(_(
                    "Only requests already Approved by HR can be "
                    "completed. Current status: %s"
                ) % rec.state)

            emp = rec.employee_id
            old_ou = emp.default_operating_unit_id if emp else False
            old_pos = ((emp.job_position if hasattr(emp, "job_position") and emp.job_position else False) or emp.job_id) if emp else False
            target_ou = rec.target_operating_unit_id or rec.requested_operating_unit_id
            target_pos = rec.target_job_position_id or old_pos
            target_grade = rec.target_job_grade_id
            target_level = rec.current_job_level
            eff_date = rec.release_date or rec.effective_transfer_date or fields.Date.context_today(rec)

            old_grade_id = emp.job_grade.id if emp and emp.job_grade else False
            new_grade_id = target_grade.id if target_grade else old_grade_id
            old_pos_id = old_pos.id if old_pos else False
            new_pos_id = target_pos.id if target_pos else old_pos_id
            old_ou_id = old_ou.id if old_ou else False
            new_ou_id = target_ou.id if target_ou else old_ou_id

            grade_changed = bool(old_grade_id and new_grade_id and old_grade_id != new_grade_id)
            pos_changed = bool(old_pos_id != new_pos_id)
            ou_changed = bool(old_ou_id != new_ou_id)
            determined_movement = (
                "promotion" if grade_changed
                else ("lateral_transfer" if pos_changed else "transfer")
            )

            try:
                if emp:
                    emp_vals = {}
                    if target_ou:
                        emp_vals["default_operating_unit_id"] = target_ou.id
                        if "operating_unit_id" in emp._fields:
                            emp_vals["operating_unit_id"] = target_ou.id
                    if target_pos:
                        emp_vals["job_position"] = target_pos.id
                        emp_vals["job_id"] = target_pos.id
                        if "job_name" in emp._fields:
                            emp_vals["job_name"] = target_pos.name
                    if target_grade and "job_grade" in emp._fields:
                        emp_vals["job_grade"] = target_grade.id
                    if target_level and "job_level" in emp._fields:
                        emp_vals["job_level"] = target_level
                    if hasattr(emp, "movement_status") and emp.movement_status == "pending_release":
                        emp_vals.update({
                            "movement_status": "none",
                            "preliminary_operating_unit_id": False,
                            "preliminary_job_position_id": False,
                            "preliminary_job_grade_id": False,
                            "preliminary_movement_type": False,
                            "preliminary_selection_date": False,
                            "preliminary_source_model": False,
                            "preliminary_source_ref": False,
                        })
                    if emp_vals:
                        emp.with_context(
                            job_history_reason=determined_movement,
                            reason_for_movement=determined_movement,
                            reason_for_change="transfer" if determined_movement in ("transfer", "lateral_transfer") else determined_movement,
                            movement_effective_date=eff_date,
                            from_transfer_request=True,
                        ).write(emp_vals)

                    contract_vals = {}
                    if target_ou:
                        contract_vals["operating_unit_id"] = target_ou.id
                    if target_pos:
                        contract_vals["job_id"] = target_pos.id
                    if target_grade:
                        contract_vals["job_grade"] = target_grade.id

                    contract = getattr(emp, "contract_id", False)
                    if contract and contract_vals:
                        contract.sudo().write({
                            k: v for k, v in contract_vals.items() if k in contract._fields
                        })

                    if contract_vals and "hr.version" in self.env:
                        ver = getattr(emp, "version_id", False) or self.env["hr.version"].sudo().search([
                            ("employee_id", "=", emp.id),
                            ("state", "in", ["open", "probation", "draft"]),
                        ], order="id desc", limit=1)
                        if ver and (not contract or ver.id != contract.id):
                            ver.sudo().write({
                                k: v for k, v in contract_vals.items() if k in ver._fields
                            })

                    if "operating.unit.job.position" in self.env:
                        OUJobPos = self.env["operating.unit.job.position"].sudo()
                        recompute_pairs = set()
                        if old_ou and old_pos:
                            recompute_pairs.add((old_ou.id, old_pos.id))
                        if target_ou and target_pos:
                            recompute_pairs.add((target_ou.id, target_pos.id))
                        for p_ou_id, p_job_id in recompute_pairs:
                            ou_lines = OUJobPos.search([
                                ("operating_unit_id", "=", p_ou_id),
                                ("job_position_id", "=", p_job_id),
                            ])
                            if ou_lines:
                                ou_lines._recompute_all_counts()

                    if not grade_changed and not pos_changed and ou_changed:
                        TransferHist = self.env["hr.employee.transfer.history"].sudo()
                        existing_th = TransferHist.search([
                            ("employee_id", "=", emp.id),
                            ("start_date", "=", eff_date),
                            ("to_operating_unit_id", "=", target_ou.id if target_ou else False),
                        ], limit=1)
                        if existing_th:
                            if rec.reason_for_transfer and existing_th.transfer_reason != rec.reason_for_transfer:
                                existing_th.with_context(skip_job_history_sync=True).write({
                                    "transfer_reason": rec.reason_for_transfer,
                                })
                        else:
                            TransferHist.with_context(skip_job_history_sync=True).create({
                                "employee_id": emp.id,
                                "date": eff_date,
                                "start_date": eff_date,
                                "transfer_reason": rec.reason_for_transfer or "Transfer",
                                "reason_for_movement": "transfer",
                                "transfer_initiation_type": "self_initiated",
                                "from_operating_unit_id": rec.current_operating_unit_id.id if rec.current_operating_unit_id else False,
                                "from_department_id": rec.department_id.id if rec.department_id else False,
                                "from_job_id": rec.current_job_position_id.id if rec.current_job_position_id else False,
                                "from_grade_id": rec.current_job_grade_id.id if rec.current_job_grade_id else False,
                                "to_operating_unit_id": target_ou.id if target_ou else False,
                                "to_department_id": emp.department_id.id if emp.department_id else False,
                                "to_job_id": target_pos.id if target_pos else False,
                                "to_grade_id": target_grade.id if target_grade else False,
                            })
            except Exception as e:
                rec.message_post(body=_("Master Data update notification: %s") % str(e))

            rec.state = "transferred"
            rec.message_post(
                body=_("Transfer completed. Employee position updated per "
                       "Committee Minutes selection.")
            )
            rec._send_selection_notification()

        return True

    def action_reject(self):
        self.ensure_one()
        return {
            "name": _("Reject Transfer Request"),
            "type": "ir.actions.act_window",
            "res_model": "employee.transfer.reject.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_transfer_request_id": self.id,
            },
        }

    def action_withdraw(self):
        for rec in self:
            if rec.state not in ("draft", "submitted", "under_review"):
                raise UserError(
                    _("Only pending requests can be withdrawn.")
                )
            rec.state = "withdrawn"
            rec._clear_preliminary_assignment_on_emp()
            rec.message_post(body=_("Transfer request withdrawn by employee."))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Request Withdrawn'),
                'message': _('Transfer request withdrawn.'),
                'type': 'warning',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            },
        }

    def action_reconfirm_interest(self):
        for rec in self:
            rec.write({
                'pending_expiry_notified': False,
                'request_date': date.today(),
            })
            rec.message_post(body=_("Employee re-confirmed interest in transfer request. Expiry timer reset."))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Interest Re-confirmed'),
                'message': _('Your interest in this transfer request has been re-confirmed and active cycle reset.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            },
        }

    def action_refuse_transfer(self):
        ICPSudo = self.env["ir.config_parameter"].sudo()
        try:
            penalty_months = int(ICPSudo.get_param("custom_recruitment.transfer_refusal_penalty_months", "12"))
        except ValueError:
            penalty_months = 12
        for rec in self:
            if rec.state not in ("approved", "pending_release"):
                raise UserError(_("Only an Approved transfer can be refused."))
            cooling_until = date.today() + timedelta(days=penalty_months * 30)
            rec.write({
                "state": "refused",
                "is_flagged_for_hr": True,
                "hr_notified_on_refusal": fields.Datetime.now(),
                "ineligible_until_date": cooling_until,
            })
            if rec.employee_id:
                rec.employee_id.sudo().write({'offer_rejection_ineligible_until': cooling_until})
            rec._clear_preliminary_assignment_on_emp()
            rec._notify_hr_of_refusal()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Transfer Refused'),
                'message': _('Transfer refused. Employee flagged and HR notified.'),
                'type': 'warning',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            },
        }

    def _notify_hr_of_refusal(self):
        self.ensure_one()
        hr_group = self.env.ref("hr.group_hr_manager", raise_if_not_found=False)
        hr_users = (
            self.env["res.users"].search([("group_ids", "in", [hr_group.id])])
            if hr_group else self.env["res.users"]
        )
        body = _(
            "Employee <b>%(employee)s</b> has refused the approved transfer."
        ) % {
                   "employee": self.employee_id.name,
               }
        self.message_post(body=body)
        partners = hr_users.mapped("partner_id")
        if partners:
            try:
                channel = self.env["discuss.channel"]._get_or_create_chat(partners_to=partners.ids)
                channel.message_post(body=body, message_type="comment", subtype_xmlid="mail.mt_comment")
            except Exception:
                pass

    def action_find_exchange_matches(self):
        self.ensure_one()
        if not self.current_operating_unit_id or not self.target_operating_unit_id:
            raise UserError(
                _("Both Current Location and Target Branch/Unit must be set.")
            )

        domain = [
            ("id", "!=", self.id),
            ("state", "in", ("submitted", "under_review")),
            ("target_operating_unit_id", "=", self.current_operating_unit_id.id),
            ("current_operating_unit_id", "=", self.target_operating_unit_id.id),
            ("current_job_grade_id", "=", self.current_job_grade_id.id),
            ("disciplinary_status", "=", "none"),
            ("eligibility_status", "=", "eligible"),
        ]

        matches = self.env["employee.transfer.request"].search(domain)

        if self.disciplinary_status != "none":
            raise UserError(
                _("Exchange Transfer requires zero active disciplinary records.")
            )

        if not matches:
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('No Exchange Matches Found'),
                    'message': _("No mutual exchange candidates found."),
                    'type': 'warning',
                    'sticky': True,
                    'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                },
            }

        best_match = matches.sorted(key=lambda r: r.request_date)[0]
        self.write({
            "is_exchange_transfer": True,
            "exchange_partner_employee_id": best_match.employee_id.id,
            "exchange_partner_request_id": best_match.id,
            "exchange_partner_disciplinary_status": best_match.disciplinary_status,
        })
        best_match.write({
            "is_exchange_transfer": True,
            "exchange_partner_employee_id": self.employee_id.id,
            "exchange_partner_request_id": self.id,
            "exchange_partner_disciplinary_status": self.disciplinary_status,
        })

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Exchange Match Found!'),
                'message': _("Mutual exchange partner found: %s.") % best_match.employee_id.name,
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            },
        }

    @api.model
    def _cron_check_pending_transfer_requests(self):
        today = date.today()
        ICPSudo = self.env["ir.config_parameter"].sudo()
        try:
            expiry_days = int(ICPSudo.get_param("custom_recruitment.transfer_pending_expiry_days", "365"))
        except ValueError:
            expiry_days = 365
        try:
            auto_withdraw_days = int(ICPSudo.get_param("custom_recruitment.transfer_pending_auto_withdraw_days", "7"))
        except ValueError:
            auto_withdraw_days = 7

        one_year_ago = today - timedelta(days=expiry_days)

        pending_not_notified = self.search([
            ("state", "in", ("draft", "submitted", "under_review")),
            ("request_date", "<=", one_year_ago),
            ("pending_expiry_notified", "=", False),
        ])

        for req in pending_not_notified:
            req.pending_expiry_notified = True
            body = _(
                "Your transfer request (%(name)s) has been pending for more than %(days)d days. "
                "Please open your transfer request and click 'Re-confirm Interest' within 7 days, "
                "otherwise the request will be automatically withdrawn."
            ) % {"name": req.name, "days": expiry_days}
            
            # 1. Post to Chatter & In-App Discuss / Inbox Notification
            partner = req.employee_id.user_id.partner_id if req.employee_id and req.employee_id.user_id else False
            if partner:
                req.message_post(
                    body=body,
                    partner_ids=[partner.id],
                    message_type="notification",
                    subtype_xmlid="mail.mt_comment",
                )
                # In-App Discuss Chat Notification
                try:
                    channel = self.env["discuss.channel"]._get_or_create_chat(partners_to=[partner.id])
                    channel.message_post(body=body, message_type="comment", subtype_xmlid="mail.mt_comment")
                except Exception:
                    pass
                # In-App Bus Toast Alert (Pop-up alert in Odoo UI)
                try:
                    self.env['bus.bus']._sendone(
                        partner,
                        'notification',
                        {
                            'type': 'warning',
                            'title': _('Transfer Request Pending Confirmation'),
                            'message': body,
                            'sticky': True,
                        }
                    )
                except Exception:
                    pass
            else:
                req.message_post(body=body)

            # 2. Send Direct Email to Applicant Address
            if req.active_email_address:
                email_from = self.env.company.email or self.env.user.email_formatted or "noreply@bunnabank.com"
                try:
                    mail_values = {
                        "subject": _("Action Required: Transfer Request Pending Confirmation - %s") % req.name,
                        "body_html": Markup("<div><p>%s</p></div>") % body,
                        "email_to": req.active_email_address,
                        "email_from": email_from,
                    }
                    mail = self.env["mail.mail"].sudo().create(mail_values)
                    try:
                        mail.send()
                    except Exception:
                        pass
                except Exception:
                    pass

            # 3. Create Systray Activity Task
            if req.employee_id and req.employee_id.user_id:
                try:
                    req.activity_schedule(
                        'mail.mail_activity_data_todo',
                        summary=_('Transfer Request Pending Confirmation'),
                        note=body,
                        user_id=req.employee_id.user_id.id,
                        date_deadline=today + timedelta(days=auto_withdraw_days),
                    )
                except Exception:
                    pass

        seven_days_buffer = today - timedelta(days=expiry_days + auto_withdraw_days)
        pending_auto_withdraw = self.search([
            ("state", "in", ("draft", "submitted", "under_review")),
            ("request_date", "<=", seven_days_buffer),
            ("pending_expiry_notified", "=", True),
        ])

        for req in pending_auto_withdraw:
            req.write({"state": "withdrawn"})
            body = _("Transfer request automatically withdrawn after being pending for too long.")
            req.message_post(body=body)
            if req.active_email_address:
                email_from = self.env.company.email or self.env.user.email_formatted or "noreply@bunnabank.com"
                try:
                    mail_values = {
                        "subject": _("Transfer Request Automatically Withdrawn - %s") % req.name,
                        "body_html": Markup("<div><p>%s</p></div>") % body,
                        "email_to": req.active_email_address,
                        "email_from": email_from,
                    }
                    mail = self.env["mail.mail"].sudo().create(mail_values)
                    try:
                        mail.send()
                    except Exception:
                        pass
                except Exception:
                    pass
            if req.employee_id and req.employee_id.user_id:
                try:
                    req.activity_feedback(
                        ['mail.mail_activity_data_todo'],
                        feedback=_("Request automatically withdrawn due to non-response.")
                    )
                except Exception:
                    pass

    def _ensure_transfer_letter(self):
        self.ensure_one()
        if self.transfer_letter_id:
            return self.transfer_letter_id
        domain = [('transfer_request_id', '=', self.id)]
        letter = self.env['transfer.letter'].sudo().search(domain, limit=1)
        if not letter:
            emp = self.employee_id
            title = 'Ato'
            gender = (getattr(emp, 'gender', '') or '').lower() if emp else ''
            if gender in ['female', 'f']:
                title = 'W/t'

            target_unit = self.requested_operating_unit_id or self.target_operating_unit_id
            curr_unit = self.current_operating_unit_id or (getattr(emp, 'default_operating_unit_id', False) if emp else False)
            target_pos = self.target_job_position_id or self.current_job_position_id
            curr_pos = self.current_job_position_id or (getattr(emp, 'job_id', False) if emp else False)
            target_grade = self.target_job_grade_id or self.current_job_grade_id

            curr_unit_name = getattr(curr_unit, 'name', '') or _('Current Branch')
            target_unit_name = getattr(target_unit, 'name', '') or _('Target Branch')
            curr_pos_name = getattr(curr_pos, 'name', '') or (getattr(emp, 'job_title', '') if emp else _('Current Position'))
            target_pos_name = getattr(target_pos, 'name', '') or curr_pos_name
            grade_name = getattr(target_grade, 'grade_name', False) or getattr(target_grade, 'name', False) or 'Grade'
            salary = emp.contract_id.wage if (emp and emp.contract_id and emp.contract_id.wage) else (getattr(emp, 'monthly_salary', 0.0) or 0.0)
            id_num = getattr(emp, 'identification_id', False) or getattr(emp, 'employee_id_number', False) or getattr(emp, 'barcode', '') or ''

            letter_vals = {
                'employee_id': emp.id if emp else False,
                'employee_name': emp.name if emp else (self.employee_name or ''),
                'employee_title': title,
                'employee_email': (emp.work_email or emp.private_email or getattr(self, 'active_email_address', '') or '').strip() if emp else '',
                'employee_id_number': id_num,
                'employee_address': curr_unit_name,
                'transfer_request_id': self.id,
                'current_work_unit_name': curr_unit_name,
                'current_position_name': curr_pos_name,
                'new_work_unit_name': target_unit_name,
                'new_position_name': target_pos_name,
                'job_grade_name': grade_name,
                'monthly_salary': salary,
                'letter_date': fields.Date.context_today(self),
                'effective_date': fields.Date.context_today(self),
                'signatory_title': 'People Operation Management Directorate',
                'signatory_company': 'Bunna Bank S.C.',
                'state': 'draft',
            }
            letter = self.env['transfer.letter'].sudo().create(letter_vals)
        self.sudo().write({'transfer_letter_id': letter.id})
        return letter

    def action_open_offer_response_wizard(self):
        """Opens the interactive Offer Response wizard (Accept or Decline) for the candidate."""
        self.ensure_one()
        return {
            'name': _('Respond to Transfer Offer'),
            'type': 'ir.actions.act_window',
            'res_model': 'internal.selection.decline.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_transfer_request_id': self.id,
                'default_transfer_letter_id': self.transfer_letter_id.id if self.transfer_letter_id else False,
                'default_response_action': 'accept',
            }
        }

    def _notify_releasing_manager_to_release(self):
        """
        Send Discuss Inbox DM, chatter notification, work email, and scheduled activity
        to the releasing manager / supervisor (coach_id / parent_id / releasing_manager_id)
        instructing them that the employee accepted the transfer offer and requesting them
        to complete the Release Form & Handover Clearance.
        """
        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '').rstrip('/')
        for rec in self:
            emp = rec.employee_id
            if not emp:
                continue

            manager = (
                rec.sudo().releasing_manager_id
                or emp.sudo().coach_id
                or emp.sudo().parent_id
                or (rec.sudo().current_operating_unit_id.manager_id if rec.sudo().current_operating_unit_id else False)
                or (emp.sudo().default_operating_unit_id.manager_id if emp else False)
                or (rec.sudo().department_id.manager_id if rec.sudo().department_id else False)
                or (emp.sudo().department_id.manager_id if emp else False)
            )
            if not manager:
                continue

            target_unit = rec.target_operating_unit_id.name if rec.target_operating_unit_id else (rec.requested_operating_unit_id.name if rec.requested_operating_unit_id else "Target Work Unit")
            target_pos = rec.target_job_position_id.name if rec.target_job_position_id else "Target Position"
            req_url = f"{base_url}/web#id={rec.id}&model=employee.transfer.request&view_type=form" if base_url else f"/web#id={rec.id}&model=employee.transfer.request&view_type=form"

            body = Markup(
                f"<p>Dear <b>{escape(manager.name or 'Supervisor')}</b>,</p>"
                f"<p>Your employee <b>{escape(emp.name or '')}</b> has officially <b>ACCEPTED</b> the lateral transfer offer "
                f"to <b>{escape(target_unit)}</b> ({escape(target_pos)}).</p>"
                f"<p>The transfer request <b>{escape(rec.name or '')}</b> is now in <b>Pending Manager Release</b> status.</p>"
                f"<p>As the releasing supervisor/coach, please click below to open the transfer request and click <b>Release Employee &amp; Handover</b> "
                f"to complete the handover clearance and finalize the employee's transfer:</p>"
                f"<div style='margin-top: 10px; margin-bottom: 12px;'>"
                f"<p style='margin-bottom: 5px;'><a href='{req_url}' target='_blank' style='color: #0d6efd; text-decoration: underline; font-weight: bold;'>{req_url}</a></p>"
                f"<a href='{req_url}' target='_blank' style='display: inline-block; padding: 9px 18px; background-color: #541718; color: #ffffff !important; text-decoration: none; border-radius: 4px; font-weight: bold; font-size: 13px;'>"
                f"👉 Open Transfer Request &amp; Release Employee ({escape(rec.name or '')})"
                f"</a>"
                f"</div>"
                f"<p><i>Note: The employee's master profile, operating unit, and contract will be updated automatically upon completion of the release form.</i></p>"
            )

            # Determine sender: Approver of the transfer request (not the accepting employee)
            approver_user = rec.approved_by_user_id or rec.reviewed_by_user_id or self.env.ref('base.user_admin', raise_if_not_found=False) or self.env.user
            sender_partner = approver_user.partner_id if approver_user and approver_user.partner_id else self.env.company.partner_id

            # 1. Post to Chatter with partner mention
            partner = manager.user_id.partner_id if manager.user_id else False
            if partner:
                rec.sudo().message_post(
                    body=body,
                    author_id=sender_partner.id,
                    email_from=sender_partner.email_formatted or (approver_user.email_formatted if approver_user else False),
                    partner_ids=[partner.id],
                    message_type="comment",
                    subtype_xmlid="mail.mt_comment",
                )
                # Ensure in-app Discuss Inbox notification from Approver to Supervisor
                try:
                    dm_channel = self.env["discuss.channel"].with_user(approver_user).sudo()._get_or_create_chat(
                        partners_to=[partner.id]
                    )
                    if dm_channel:
                        dm_msg = dm_channel.with_user(approver_user).sudo().message_post(
                            body=body,
                            author_id=sender_partner.id,
                            email_from=sender_partner.email_formatted or (approver_user.email_formatted if approver_user else False),
                            message_type="comment",
                            subtype_xmlid="mail.mt_comment",
                        )
                        dm_notifs = self.env['mail.notification'].sudo().search([
                            ('mail_message_id', '=', dm_msg.id),
                            ('res_partner_id', '=', partner.id),
                        ])
                        if dm_notifs:
                            dm_notifs.sudo().write({
                                'notification_type': 'inbox',
                                'notification_status': 'sent',
                                'is_read': False,
                            })
                except Exception as e:
                    _logger.warning("Error sending DM notification to releasing manager: %s", e)

                # 2. Activity Task for Supervisor
                try:
                    rec.with_user(approver_user).sudo().activity_schedule(
                        'mail.mail_activity_data_todo',
                        summary=_('Authorize Transfer Release & Handover Clearance for %s') % emp.name,
                        note=Markup(f"<p>Please review and authorize lateral transfer release for <b>{escape(emp.name)}</b> (Request: {escape(rec.name or '')}).</p>"),
                        user_id=manager.user_id.id,
                        date_deadline=fields.Date.today() + timedelta(days=3),
                    )
                except Exception as e:
                    _logger.warning("Error scheduling activity for releasing manager: %s", e)

            # 3. Email Notification to Supervisor
            mgr_email = manager.work_email or (manager.user_id.email if manager.user_id else False)
            if mgr_email:
                email_from = sender_partner.email_formatted or self.env.company.email or "noreply@bunnabanksc.com"
                try:
                    mail_vals = {
                        "subject": _("Action Required: Authorize Transfer Release & Handover - %s (%s)") % (rec.name, emp.name),
                        "body_html": Markup("<div>%s</div>") % body,
                        "email_to": mgr_email,
                        "email_from": email_from,
                        "author_id": sender_partner.id,
                    }
                    self.env["mail.mail"].sudo().create(mail_vals).send()
                except Exception:
                    pass

    def action_accept_transfer(self):
        for rec in self:
            target_ou = rec.target_operating_unit_id or rec.requested_operating_unit_id
            is_same_unit = (rec.current_operating_unit_id and target_ou and rec.current_operating_unit_id.id == target_ou.id)
            new_state = "transferred" if is_same_unit else "pending_release"
            rec.write({
                'acceptance_status': 'accepted',
                'acceptance_date': fields.Date.context_today(rec),
                'state': new_state,
            })
            if is_same_unit:
                rec.action_complete_transfer()
            else:
                rec._apply_preliminary_assignment()
                rec._notify_releasing_manager_to_release()
            if rec.transfer_letter_id and rec.transfer_letter_id.acceptance_status != 'accepted':
                try:
                    rec.transfer_letter_id.sudo().write({
                        'acceptance_status': 'accepted',
                        'acceptance_date': fields.Datetime.now(),
                    })
                except Exception:
                    pass
            # Close pending activities for offer acceptance on this transfer request
            activities = self.env['mail.activity'].sudo().search([
                ('res_model', '=', 'employee.transfer.request'),
                ('res_id', '=', rec.id),
            ])
            for act in activities:
                try:
                    act.sudo().action_feedback(feedback=_("Transfer offer accepted by employee."))
                except Exception:
                    pass
            rec.message_post(
                body=_("🎉 Transfer Selection Offer has been <b>ACCEPTED</b> by %s.") % (rec.employee_id.name if rec.employee_id else 'Employee'),
                message_type='comment',
                subtype_xmlid='mail.mt_comment',
            )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Transfer Offer Accepted'),
                'message': _('You have successfully accepted the lateral transfer offer.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def confirm_decline_transfer(self, reason=''):
        ICPSudo = self.env["ir.config_parameter"].sudo()
        try:
            penalty_months = int(ICPSudo.get_param('custom_recruitment.rejection_cooling_months',
                                 ICPSudo.get_param('custom_recruitment.transfer_refusal_penalty_months', '12')))
        except (ValueError, TypeError):
            penalty_months = 12
        cooling_until = date.today() + timedelta(days=penalty_months * 30)

        for rec in self:
            rec.write({
                'state': 'refused',
                'acceptance_status': 'rejected',
                'refusal_reason': reason,
                'is_flagged_for_hr': True,
                'hr_notified_on_refusal': fields.Datetime.now(),
                'ineligible_until_date': cooling_until,
            })
            if rec.employee_id:
                rec.employee_id.sudo().write({'offer_rejection_ineligible_until': cooling_until})
            rec._clear_preliminary_assignment_on_emp()
            if rec.transfer_letter_id and rec.transfer_letter_id.acceptance_status != 'rejected':
                try:
                    rec.transfer_letter_id.sudo().write({
                        'acceptance_status': 'rejected',
                        'acceptance_date': fields.Datetime.now(),
                        'rejection_reason': reason,
                    })
                except Exception:
                    pass
            # Close pending activities
            activities = self.env['mail.activity'].sudo().search([
                ('res_model', '=', 'employee.transfer.request'),
                ('res_id', '=', rec.id),
            ])
            for act in activities:
                try:
                    act.sudo().action_feedback(feedback=_("Transfer offer declined: %s") % (reason or 'No reason provided'))
                except Exception:
                    pass
            rec.message_post(
                body=_("Transfer Selection Offer <b>DECLINED / REFUSED</b>. Reason: %s") % (reason or 'None provided'),
                message_type='comment',
                subtype_xmlid='mail.mt_comment',
            )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Transfer Offer Declined'),
                'message': _('The transfer offer has been declined.'),
                'type': 'warning',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_open_release_wizard(self):
        self.ensure_one()
        if self.employee_id and self.state == 'pending_release' and getattr(self.employee_id, 'movement_status', 'none') != 'pending_release':
            self._apply_preliminary_assignment()
        mgr = (self.releasing_manager_id or 
               (self.employee_id.coach_id if self.employee_id else False) or 
               (self.employee_id.parent_id if self.employee_id else False))
        tgt_grade = self.target_job_grade_id or self.current_job_grade_id
        return {
            'name': _('Release Employee & Handover Clearance'),
            'type': 'ir.actions.act_window',
            'res_model': 'transfer.request.release.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_transfer_request_id': self.id,
                'default_employee_id': self.employee_id.id if self.employee_id else False,
                'default_current_position': self.current_job_position_id.name if self.current_job_position_id else False,
                'default_current_work_unit': self.current_operating_unit_id.name if self.current_operating_unit_id else False,
                'default_target_work_unit': (self.target_operating_unit_id.name if self.target_operating_unit_id else self.requested_operating_unit_id.name if self.requested_operating_unit_id else False),
                'default_target_position': self.target_job_position_id.name if self.target_job_position_id else False,
                'default_target_grade': (getattr(tgt_grade, 'grade_name', False) or getattr(tgt_grade, 'grade_code', False) or False),
                'default_releasing_manager_id': mgr.id if mgr else False,
            }
        }

    def _check_current_user_is_releasing_manager(self):
        user = self.env.user
        if user.has_group('custom_recruitment.group_recruitment_administrator') or user.has_group('base.group_system') or self.env.is_admin():
            return True
        user_emp = user.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)
        for rec in self:
            rel_mgr = rec.releasing_manager_id or (rec.employee_id.coach_id if rec.employee_id else False) or (rec.employee_id.parent_id if rec.employee_id else False)
            if (rel_mgr and rel_mgr.user_id and rel_mgr.user_id.id == user.id) or (user_emp and rel_mgr and rel_mgr.id == user_emp.id):
                continue
            raise UserError(_("Unauthorized: Only the respective releasing coach or direct supervisor (%s) can authorize release.") % (rel_mgr.name if rel_mgr else "Supervisor"))
        return True
