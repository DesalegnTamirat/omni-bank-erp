# -*- coding: utf-8 -*-

from datetime import timedelta

from xlwt.ExcelFormulaLexer import false_pattern

from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError


class RecruitmentRequest(models.Model):
    _name = "recruitment.request"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _description = "Recruitment Request"
    _rec_name = "reference"
    _order = "request_date desc"

    def _default_requested_by(self):
        user = self.env.user
        if user.employee_id:
            return user.employee_id.id
        emp = self.env["hr.employee"].search([("user_id", "=", user.id)], limit=1)
        return emp.id if emp else False

    def _default_operating_unit_id(self):
        user = self.env.user
        if getattr(user, 'default_operating_unit_id', False):
            return user.default_operating_unit_id.id
        employee = user.employee_id or self.env["hr.employee"].search([("user_id", "=", user.id)], limit=1)
        if employee and getattr(employee, 'default_operating_unit_id', False):
            return employee.default_operating_unit_id.id
        return False

    def _default_department_id(self):
        user = self.env.user
        employee = user.employee_id or self.env["hr.employee"].search([("user_id", "=", user.id)], limit=1)
        return employee.department_id.id if employee and employee.department_id else False

    _CROSS_UNIT_RECRUITMENT_GROUPS = (
        "custom_recruitment.group_recruitment_officer",
        "custom_recruitment.group_recruitment_manager",
        "custom_recruitment.group_recruitment_administrator",
        "hr_recruitment.group_hr_recruitment_user",
        "hr_recruitment.group_hr_recruitment_manager",
        "hr.group_hr_user",
        "hr.group_hr_manager",
    )

    @api.model
    def _user_has_cross_unit_recruitment_access(self, user=None):
        """Return True if the user belongs to an authorized Recruitment or HR group
        permitted to initiate recruitment requests across Operating Units."""
        if self.env.su:
            return True
        target_user = user or self.env.user
        return any(target_user.has_group(group_xmlid) for group_xmlid in self._CROSS_UNIT_RECRUITMENT_GROUPS)

    @api.model
    def _real_id(self, value):
        """Extract an integer database ID from a recordset, NewId proxy, or int."""
        if not value:
            return False
        if isinstance(value, int):
            return value
        origin = getattr(value, "_origin", False)
        if origin and isinstance(origin.id, int):
            return origin.id
        if isinstance(value.id, int):
            return value.id
        origin_id = getattr(value.id, "origin", False)
        return origin_id if isinstance(origin_id, int) else False

    @api.model
    def _get_approved_manpower_plans(self, operating_unit):
        """Return active, approved PBMS Manpower Plans for the given Operating Unit."""
        ou_id = self._real_id(operating_unit)
        if not ou_id:
            return self.env["pbms.planning.category"]
        return self.env["pbms.planning.category"].sudo().search([
            ("category", "=", "manpower"),
            ("org_unit_id", "=", ou_id),
            ("state", "=", "approved"),
            ("active", "=", True),
        ], order="id desc")

    @api.model
    def _get_approved_exceptional_requests(self, operating_unit, job=None):
        """Return approved PBMS Exceptional Workforce Requisitions scoped strictly
        to the given Operating Unit (and optional Job Position)."""
        ou_id = self._real_id(operating_unit)
        if not ou_id:
            return self.env["pbms.exceptional.workforce.request"]
        domain = [
            ("state", "=", "approved"),
            ("operating_unit_id", "=", ou_id),
        ]
        if job:
            job_id = self._real_id(job)
            if not job_id:
                return self.env["pbms.exceptional.workforce.request"]
            domain.append(("job_id", "=", job_id))
        return self.env["pbms.exceptional.workforce.request"].sudo().search(domain, order="id desc")

    def _find_matching_exceptional_request(self, operating_unit, job, exclude=None):
        """Find the best matching approved Exceptional Workforce Requisition for
        `(operating_unit, job)`, preferring one with remaining headcount > 0."""
        exc_reqs = self._get_approved_exceptional_requests(operating_unit, job=job)
        for exc in exc_reqs:
            consumed = self._get_exceptional_consumed_headcount(exc, exclude=exclude)
            if exc.headcount - consumed > 0:
                return exc
        return exc_reqs[:1]

    def _default_workforce_plan_id(self):
        unit_id = self._default_operating_unit_id()
        if not unit_id:
            return False
        plans = self._get_approved_manpower_plans(unit_id)
        return plans[0].id if plans else False

    # -- Reference --------------------------------------------------------
    reference = fields.Char(
        string="Request Number", copy=False, readonly=True,
        default=lambda self: _("New")
    )

    # -- : Classification ---------------------------------------------
    request_type = fields.Selection(
        [("planned", "Planned"), ("unplanned", "Unplanned")],
        string="Request Type", required=True, default="planned", tracking=True,
        help=": Planned requests must link to an approved workforce plan."
    )

    # -- : Basic request info -----------------------------------------
    request_date = fields.Date(
        string="Request Date", default=fields.Date.context_today, required=True
    )
    requested_by = fields.Many2one(
        "hr.employee", string="Requested By",
        default=lambda self: self._default_requested_by(),
        required=True, tracking=True, readonly=True,
    help="Defaults to the currently logged-in user's employee record "
             "and is read-only in Draft, so a request can't be filed on "
             "behalf of someone else."
    )
    operating_unit_id = fields.Many2one(
        "operating.unit", string="Work Unit", required=True, tracking=True,
        default=lambda self: self._default_operating_unit_id(),
        help="Defaults to the logged-in user's own Work Unit and is "
             "read-only in Draft."
    )

    exceptional_workforce_id = fields.Many2one(
        "pbms.exceptional.workforce.request",
        string="Exceptional Workforce Requisition",
        tracking=True,
        domain="[('state', '=', 'approved')]",
        help="Linked approved exceptional workforce requisition from PBMS for unplanned requests."
    )

    workforce_plan_id = fields.Many2one(
        "pbms.planning.category", string="Approved Workforce Plan",
        tracking=True,
        default=lambda self: self._default_workforce_plan_id(),
        domain="[('category', '=', 'manpower'), ('org_unit_id', '=', operating_unit_id), ('state', '=', 'approved'), ('active', '=', True)]",
        help="Required for Planned requests. Only approved PBMS Manpower plans "
             "belonging to the selected Work Unit are selectable. "
             "Auto-filled when an Approved plan exists for your Work Unit."
    )

    justification = fields.Text(
        string="Business Justification",
        help=" Mandatory for Unplanned requests."
    )

    job_position_id = fields.Many2one("hr.job", string="Job Position", required=True, tracking=True)
    job_grade_id = fields.Many2one("employee.grade", string="Job Grade")
    department_id = fields.Many2one(
        "hr.department", string="Department", required=True,
        default=lambda self: self._default_department_id(),readonly= True,
        help="Defaults to the logged-in user's own Department and is "
             "read-only in Draft."
    )
    employment_type = fields.Selection(
        [("permanent", "Permanent"), ("contractual", "Contractual"), ("internship", "Internship")],
        string="Employment Type", required=True, default="permanent"
    )
    required_headcount = fields.Integer(
        string="Required Headcount", default=1, required=True
    )
    sourcing_type = fields.Selection(
        [("internal", "Internal"), ("external", "External"), ("both", "Both")],
        string="Sourcing Type", default="internal", required=True
    )
    required_qualifications = fields.Text(string="Required Qualifications (Notes)")
    qualification_id = fields.Many2one(
        "recruitment.qualification", string="Required Qualification",
        tracking=True,
        help="Linked educational qualification level."
    )
    job_description = fields.Text(string="Job Description")

    employee_category = fields.Selection(
        [("Managerial", "Managerial"), ("Non Managerial", "Non Managerial")],
        string="Job Category", default="Non Managerial", tracking=True,
        help="Determines whether Job Level (Junior/Senior) is required. "
             "Managerial positions do not have a job level."
    )
    job_level = fields.Selection(
        [("junior", "Junior"), ("senior", "Senior / Regular")],
        string="Job Level", tracking=True,
        help="Required for Non-Managerial positions. Hidden for Managerial positions."
    )

    # -- : Plan headcount visibility (computed, not stored) -----------
    plan_total_headcount = fields.Integer(
        string="Plan Headcount (this Job)", compute="_compute_plan_headcount_info",
        help="Total headcount approved on the linked workforce plan for this "
             "Job Position (and Grade, if specified)."
    )
    plan_consumed_headcount = fields.Integer(
        string="Already Requested (this Job)", compute="_compute_plan_headcount_info",
        help="Headcount already consumed by other active recruitment requests "
             "against the same plan and Job Position."
    )
    plan_remaining_headcount = fields.Integer(
        string="Vacant Post", compute="_compute_plan_headcount_info",
        help="Plan Headcount minus what other active requests have already "
             "consumed. This is the maximum you can still request."
    )

    is_replacement = fields.Boolean(
        string="Replacement Hiring",
        help=": Tick if this request is to replace an existing employee or position."
    )
    replaced_employee_id = fields.Many2one(
        "hr.employee", string="Employee Being Replaced"
    )
    replacement_reason = fields.Char(
        string="Reason for Replacement"
    )

    is_hr = fields.Boolean(
        string="Is HR / People Team User",
        compute="_compute_is_hr"
    )

    def _compute_is_hr(self):
        for rec in self:
            rec.is_hr = rec._user_has_cross_unit_recruitment_access(rec.env.user)

    allowed_job_ids = fields.Many2many(
        "hr.job", compute="_compute_allowed_jobs", string="Allowed Job Positions",
        help="Job positions available on the approved workforce plan for this Work Unit."
    )
    allowed_grade_ids = fields.Many2many(
        "employee.grade", compute="_compute_allowed_grades", string="Allowed Job Grades",
        help="Job grades available on the approved workforce plan for the selected Job Position."
    )


    @api.depends("operating_unit_id", "workforce_plan_id", "request_type", "exceptional_workforce_id")
    def _compute_allowed_jobs(self):
        for rec in self:
            jobs = self.env["hr.job"]
            if rec.request_type == "unplanned":
                exc_reqs = rec._get_approved_exceptional_requests(rec.operating_unit_id)
                valid_jobs = self.env["hr.job"]
                for exc in exc_reqs:
                    if exc.job_id:
                        consumed = rec._get_exceptional_consumed_headcount(exc, exclude=rec if rec.id else None)
                        remaining = exc.headcount - consumed
                        # Show in dropdown if remaining headcount > 0 or if already linked to this request
                        if remaining > 0 or (rec.exceptional_workforce_id and rec.exceptional_workforce_id == exc):
                            valid_jobs |= exc.job_id
                jobs = valid_jobs
            elif rec.workforce_plan_id and (
                not rec.operating_unit_id or rec.workforce_plan_id.sudo().org_unit_id == rec.operating_unit_id
            ):
                lines = rec.workforce_plan_id.sudo().line_ids.filtered(
                    lambda l: l.line_type == "manpower" and l.job_id
                )
                jobs = lines.mapped("job_id")
            elif rec.operating_unit_id:
                plans = rec._get_approved_manpower_plans(rec.operating_unit_id)
                lines = plans.mapped("line_ids").filtered(lambda l: l.line_type == "manpower" and l.job_id)
                jobs = lines.mapped("job_id")
            rec.allowed_job_ids = jobs

    @api.depends("operating_unit_id", "workforce_plan_id", "job_position_id", "request_type")
    def _compute_allowed_grades(self):
        for rec in self:
            job_id = rec._real_id(rec.job_position_id)
            if not job_id:
                rec.allowed_grade_ids = self.env["employee.grade"].search([])
                continue
            lines = self.env["pbms.plan.category.line"]
            if rec.request_type != "unplanned" and rec.workforce_plan_id:
                lines = rec.workforce_plan_id.sudo().line_ids.filtered(
                    lambda l: l.line_type == "manpower" and l.job_id.id == job_id
                )
            elif rec.request_type != "unplanned" and rec.operating_unit_id:
                plans = rec._get_approved_manpower_plans(rec.operating_unit_id)
                lines = plans.mapped("line_ids").filtered(
                    lambda l: l.line_type == "manpower" and l.job_id.id == job_id
                )
            grades = lines.mapped("job_grade_id")
            if not grades and getattr(rec.job_position_id, 'grade', False):
                grades = rec.job_position_id.grade
            if not grades:
                grades = self.env["employee.grade"].search([])
            rec.allowed_grade_ids = grades


    # -- Workflow state ----------------------------------------------------
    state = fields.Selection(
        [("draft", "Draft"),
         ("submitted", "Submitted"),
         ("under_review", "Under Review"),
         ("approved", "Approved"),
         ("rejected", "Rejected"),
         ("cancelled", "Cancelled")],
        string="Status", default="draft", tracking=True, copy=False
    )

    _ACTIVE_STATES = ("submitted", "under_review", "approved")

    submitted_on = fields.Datetime(string="Submitted On", readonly=True, copy=False)
    reviewed_by = fields.Many2one("res.users", string="Reviewed By", readonly=True, copy=False)
    approved_by = fields.Many2one("res.users", string="Approved By", readonly=True, copy=False)
    approved_on = fields.Datetime(string="Approved On", readonly=True, copy=False)
    rejection_reason = fields.Text(string="Rejection Reason")

    last_date_to_apply = fields.Date(
        string="Last Date to Apply",
        help="Application deadline for the vacancy. If not set, defaults to 30 days from vacancy creation."
    )

    vacancy_id = fields.Many2one("job.vacancy", string="Linked Vacancy", readonly=True, copy=False)

    active = fields.Boolean(default=True, tracking=True)

    def unlink(self):
        """Never hard-delete recruitment requests - archive them instead so
        the audit trail (chatter, approvals, links to vacancies) is preserved.
        Users hitting the normal Delete action will have the record archived
        (active=False) rather than removed from the database."""
        for rec in self:
            if rec.state:
                raise UserError(_(
                    "Please archive the records instead of deleting them."
                ))
        self.write({"active": False})
        self.message_post(body=_("Recruitment request archived."))
        return True

    # ---------------------------------------------------------------------
    # Sequence generation
    # ---------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get("reference") or vals["reference"] == _("New"):
                vals["reference"] = (
                        self.env["ir.sequence"].next_by_code("recruitment.request") or _("New")
                )
            if vals.get("request_type") == "unplanned":
                exc_id = vals.get("exceptional_workforce_id")
                ou_id = vals.get("operating_unit_id") or self._default_operating_unit_id()
                job_id = vals.get("job_position_id")
                if not exc_id and job_id and ou_id:
                    exc = self._find_matching_exceptional_request(ou_id, job_id)
                    if exc:
                        vals["exceptional_workforce_id"] = exc.id
                        exc_id = exc.id

                if exc_id:
                    exc = self.env["pbms.exceptional.workforce.request"].sudo().browse(exc_id)
                    if not vals.get("justification"):
                        cat_name = exc.justification_category_id.name if getattr(exc, 'justification_category_id', False) else ""
                        text = f"{cat_name}: {exc.justification}" if cat_name and exc.justification else (cat_name or exc.justification)
                        vals["justification"] = f"[{exc.name}] {text}" if text else f"[{exc.name}] Exceptional workforce need"
                    if not vals.get("required_headcount") and exc.headcount:
                        vals["required_headcount"] = exc.headcount
                    if not vals.get("job_grade_id") and exc.job_grade_id:
                        vals["job_grade_id"] = exc.job_grade_id.id
                    if not vals.get("sourcing_type") and exc.sourcing_type:
                        vals["sourcing_type"] = exc.sourcing_type
                    if not vals.get("employment_type") and exc.employment_type:
                        vals["employment_type"] = exc.employment_type
            if vals.get("job_position_id"):
                job = self.env["hr.job"].sudo().browse(vals["job_position_id"])
                if job.exists():
                    if not vals.get("job_description"):
                        job_desc = getattr(job, 'job_description', False) or getattr(job, 'description', False)
                        if job_desc:
                            vals["job_description"] = job_desc
                    if not vals.get("qualification_id"):
                        qual = False
                        if hasattr(job, 'qualification_id') and job.qualification_id:
                            q_field = job.qualification_id
                            if hasattr(q_field, '_name') and q_field._name == 'recruitment.qualification':
                                qual = q_field
                            elif hasattr(q_field, 'filtered'):
                                lines_with_qual = q_field.filtered(lambda l: getattr(l, 'qualification', False))
                                if lines_with_qual:
                                    first_qual = lines_with_qual[0].qualification
                                    if hasattr(first_qual, '_name') and first_qual._name == 'recruitment.qualification':
                                        qual = first_qual
                        if qual:
                            vals["qualification_id"] = qual.id
        return super().create(vals_list)


    def _get_matching_plan_lines(self, plan, job, grade):
        """Return the manpower lines on `plan` that correspond to `job`
        (and `grade`, if one is set on the request). If no grade is set on
        the request, all grades/categories for that job are summed."""
        plan_id = self._real_id(plan)
        job_id = self._real_id(job)
        if not plan_id or not job_id:
            return self.env["pbms.plan.category.line"]
        plan_rec = self.env["pbms.planning.category"].sudo().browse(plan_id)
        lines = plan_rec.line_ids.filtered(lambda l: l.line_type == "manpower" and l.job_id.id == job_id)
        grade_id = self._real_id(grade)
        if grade_id:
            lines = lines.filtered(lambda l: l.job_grade_id.id == grade_id)
        return lines

    def _get_plan_total_headcount(self, plan, job, grade):
        return sum(self._get_matching_plan_lines(plan, job, grade).mapped("quantity"))

    def _get_plan_consumed_headcount(self, plan, job, grade, exclude=None):
        """Sum of required_headcount from other active (submitted / under
        review / approved) Planned requests referencing the same plan and
        job (and grade, if set), excluding `exclude` (normally self)."""
        plan_id = self._real_id(plan)
        job_id = self._real_id(job)
        if not plan_id or not job_id:
            return 0
        domain = [
            ("workforce_plan_id", "=", plan_id),
            ("job_position_id", "=", job_id),
            ("request_type", "=", "planned"),
            ("state", "in", list(self._ACTIVE_STATES)),
        ]
        grade_id = self._real_id(grade)
        if grade_id:
            domain.append(("job_grade_id", "=", grade_id))
        others = self.sudo().search(domain)
        exclude_id = self._real_id(exclude)
        if exclude_id:
            others = others.filtered(lambda r: r.id != exclude_id)
        return sum(others.mapped("required_headcount"))

    def _get_exceptional_consumed_headcount(self, exc_req, exclude=None):
        """Sum of required_headcount from active (submitted, under_review, approved)
        unplanned requests referencing this exceptional workforce request or matching position & unit."""
        exc_id = self._real_id(exc_req)
        if not exc_id:
            return 0
        exc_sudo = self.env["pbms.exceptional.workforce.request"].sudo().browse(exc_id)
        job_id = exc_sudo.job_id.id if exc_sudo.job_id else False
        ou_id = exc_sudo.operating_unit_id.id if exc_sudo.operating_unit_id else False

        domain = [
            ("request_type", "=", "unplanned"),
            ("state", "in", list(self._ACTIVE_STATES)),
            "|",
            ("exceptional_workforce_id", "=", exc_sudo.id),
            "&",
            ("job_position_id", "=", job_id),
            ("operating_unit_id", "=", ou_id),
        ]
        others = self.sudo().search(domain)
        exclude_id = self._real_id(exclude)
        if exclude_id:
            others = others.filtered(lambda r: r.id != exclude_id)
        return sum(others.mapped("required_headcount"))

    @api.depends(
        "workforce_plan_id", "job_position_id", "job_grade_id",
        "required_headcount", "request_type", "state", "exceptional_workforce_id",
    )
    def _compute_plan_headcount_info(self):
        for rec in self:
            plan = rec.workforce_plan_id
            job = rec.job_position_id
            grade = rec.job_grade_id
            if rec.request_type == "planned":
                if not plan or not job:
                    rec.plan_total_headcount = 0
                    rec.plan_consumed_headcount = 0
                    rec.plan_remaining_headcount = 0
                    continue
                total = rec._get_plan_total_headcount(plan, job, grade)
                consumed = rec._get_plan_consumed_headcount(plan, job, grade, exclude=rec)
                rec.plan_total_headcount = total
                rec.plan_consumed_headcount = consumed
                rec.plan_remaining_headcount = max(0, total - consumed)
            elif rec.request_type == "unplanned":
                exc = rec.exceptional_workforce_id.sudo() if rec.exceptional_workforce_id else self.env["pbms.exceptional.workforce.request"]
                if not exc and rec.job_position_id and rec.operating_unit_id:
                    exc = rec._find_matching_exceptional_request(
                        rec.operating_unit_id, rec.job_position_id, exclude=rec if rec.id else None
                    )
                if exc:
                    total = exc.headcount
                    consumed = rec._get_exceptional_consumed_headcount(exc, exclude=rec)
                    rec.plan_total_headcount = total
                    rec.plan_consumed_headcount = consumed
                    rec.plan_remaining_headcount = max(0, total - consumed)
                else:
                    rec.plan_total_headcount = 0
                    rec.plan_consumed_headcount = 0
                    rec.plan_remaining_headcount = 0
            else:
                rec.plan_total_headcount = 0
                rec.plan_consumed_headcount = 0
                rec.plan_remaining_headcount = 0

    # ---------------------------------------------------------------------
    # Constraints
    # ---------------------------------------------------------------------
    @api.constrains("request_type", "justification", "exceptional_workforce_id")
    def _check_unplanned_justification(self):
        """: Unplanned requests must have a business justification."""
        for rec in self:
            if rec.request_type == "unplanned":
                if not rec.justification and rec.exceptional_workforce_id:
                    exc = rec.exceptional_workforce_id.sudo()
                    cat_name = exc.justification_category_id.name if getattr(exc, 'justification_category_id', False) else ""
                    text = f"{cat_name}: {exc.justification}" if cat_name and exc.justification else (cat_name or exc.justification)
                    rec.justification = f"[{exc.name}] {text}" if text else f"[{exc.name}] Exceptional workforce need"
                elif not rec.justification:
                    raise ValidationError(
                        _(": Business Justification is required for Unplanned recruitment requests.")
                    )

    def _validate_against_workforce_plan(self):

        self.ensure_one()
        failures = []
        if self.request_type == "unplanned":
            exc = self.exceptional_workforce_id.sudo() if self.exceptional_workforce_id else self.env["pbms.exceptional.workforce.request"]
            if not exc and self.job_position_id and self.operating_unit_id:
                exc = self._find_matching_exceptional_request(self.operating_unit_id, self.job_position_id, exclude=self)
            if not exc:
                failures.append((
                    "no_exceptional_request",
                    _("There is no approved PBMS Exceptional Workforce Requisition for position '%s' in Work Unit '%s'.") % (
                        self.job_position_id.name if self.job_position_id else "",
                        self.operating_unit_id.name if self.operating_unit_id else "",
                    )
                ))
                return failures
            if exc.state != "approved":
                failures.append((
                    "exceptional_not_approved",
                    _("Exceptional Workforce Requisition '%s' is not Approved.") % exc.name
                ))
            if exc.operating_unit_id != self.operating_unit_id:
                failures.append((
                    "exceptional_work_unit_mismatch",
                    _("Exceptional Workforce Requisition '%(exc)s' belongs to Work Unit '%(exc_ou)s', not '%(req_ou)s'.") % {
                        "exc": exc.name,
                        "exc_ou": exc.operating_unit_id.name if exc.operating_unit_id else "",
                        "req_ou": self.operating_unit_id.name if self.operating_unit_id else "",
                    }
                ))
            if self.job_position_id and exc.job_id != self.job_position_id:
                failures.append((
                    "exceptional_job_mismatch",
                    _("Job Position '%(job)s' does not match Exceptional Workforce Requisition '%(exc)s' ('%(exc_job)s').") % {
                        "job": self.job_position_id.name,
                        "exc": exc.name,
                        "exc_job": exc.job_id.name if exc.job_id else "",
                    }
                ))
            if failures:
                return failures
            total = exc.headcount
            consumed = self._get_exceptional_consumed_headcount(exc, exclude=self)
            available = total - consumed
            if available <= 0:
                failures.append((
                    "headcount_exhausted",
                    _("The approved headcount (%(total)s) on Exceptional Workforce Requisition '%(exc)s' for position '%(job)s' has already been fully consumed by other active requests (%(consumed)s committed). No further requests can be submitted.") % {
                        "total": total, "exc": exc.name, "job": self.job_position_id.name if self.job_position_id else exc.job_id.name, "consumed": consumed
                    }
                ))
            elif self.required_headcount > available:
                failures.append((
                    "headcount_exceeded",
                    _("Requested Headcount (%(req)s) exceeds remaining headcount (%(avail)s) on Exceptional Requisition '%(exc)s' (Total approved: %(total)s, committed: %(consumed)s).") % {
                        "req": self.required_headcount, "avail": available, "exc": exc.name, "total": total, "consumed": consumed
                    }
                ))
            return failures

        plan = self.workforce_plan_id.sudo()
        if not plan:
            failures.append((
                "no_plan",
                _("There is no vacant post available within your work unit."
                  " Please contact HR if you have any justification of the request."),
            ))
            return failures

        plan_display_name = plan.display_name or plan.name or _("Plan #%s") % plan.id
        # Plan must actually be approved (and active).
        if plan.state != "approved" or not plan.active:
            failures.append((
                "plan_not_approved",
                _("Workforce Plan '%s' is not Approved (current status: %s).")
                % (plan_display_name, dict(plan._fields["state"].selection).get(plan.state)),
            ))

        # Plan must belong to the SAME work unit as the request.
        if plan.org_unit_id != self.operating_unit_id:
            failures.append((
                "work_unit_mismatch",
                _("Workforce Plan '%s' belongs to Work Unit '%s', not this "
                  "request's Work Unit '%s'.")
                % (plan_display_name, plan.org_unit_id.name, self.operating_unit_id.name),
            ))

        # : Position ID must exist in the Approved Workforce Plan.
        matching_lines = self._get_matching_plan_lines(plan, self.job_position_id, self.job_grade_id)
        if not matching_lines:
            if self.job_grade_id:
                failures.append((
                    "position_not_on_plan",
                    _("Job Position '%s' with Grade '%s' does not exist in "
                      "the Approved Workforce Plan for '%s'. Please contact People Operations Directorate.")
                    % (self.job_position_id.name, self.job_grade_id.grade_name, plan_display_name),
                ))
            else:
                failures.append((
                    "position_not_on_plan",
                    _("Job Position '%s' does not exist in the Approved "
                      "Workforce Plan '%s'.")
                    % (self.job_position_id.name, plan_display_name),
                ))

        # : Requested Headcount must not exceed Approved Budgeted
        # Headcount (net of what other active requests already consumed).
        if matching_lines:
            plan_total = self._get_plan_total_headcount(plan, self.job_position_id, self.job_grade_id)
            consumed_by_others = self._get_plan_consumed_headcount(
                plan, self.job_position_id, self.job_grade_id, exclude=self
            )
            available = plan_total - consumed_by_others
            if self.required_headcount > available:
                failures.append((
                    "headcount_exceeds_budget",
                    _("Requested Headcount (%(req)s) for '%(job)s' exceeds "
                      "the Approved Budgeted Headcount remaining on plan "
                      "'%(plan)s'. Approved Budgeted Headcount: %(total)s, "
                      "already committed to other active requests: "
                      "%(consumed)s, remaining: %(avail)s.")
                    % {
                        "req": self.required_headcount,
                        "job": self.job_position_id.name,
                        "plan": plan_display_name,
                        "total": plan_total,
                        "consumed": consumed_by_others,
                        "avail": available,
                    },
                ))

        return failures

    def _check_workforce_plan_or_raise(self):
        """: prevent processing and surface specific reason(s)."""
        self.ensure_one()
        failures = self._validate_against_workforce_plan()
        if failures:
            reasons = "\n".join("- %s" % msg for _code, msg in failures)
            self.message_post(body=_(
                "Automated validation failed -- request cannot proceed:<br/>%s"
            ) % reasons.replace("\n", "<br/>"))
            raise UserError(_(
                "This request failed automated validation against the "
                "Approved Workforce Plan and cannot proceed:\n\n%s"
            ) % reasons)

    @api.constrains("required_headcount")
    def _check_headcount(self):
        for rec in self:
            if rec.required_headcount < 1:
                raise ValidationError(_("Required Headcount must be at least 1."))

    @api.constrains(
        "request_type", "workforce_plan_id", "job_position_id",
        "job_grade_id", "required_headcount", "exceptional_workforce_id", "state",
    )
    def _check_headcount_against_plan_on_save(self):
        for rec in self:
            if rec.state == "cancelled":
                continue
            if rec.request_type == "planned":
                plan = rec.workforce_plan_id.sudo()
                job = rec.job_position_id
                if not plan or not job or not rec.required_headcount:
                    continue
                matching_lines = rec._get_matching_plan_lines(plan, job, rec.job_grade_id)
                if not matching_lines:
                    continue  # "position not on plan" stays a Submit-time error
                plan_total = rec._get_plan_total_headcount(plan, job, rec.job_grade_id)
                consumed_by_others = rec._get_plan_consumed_headcount(
                    plan, job, rec.job_grade_id, exclude=rec
                )
                available = plan_total - consumed_by_others
                if rec.required_headcount > available:
                    raise ValidationError(_(
                        "Requested Headcount (%(req)s) for '%(job)s' exceeds the "
                        "Approved Budgeted Headcount remaining on plan '%(plan)s'. "
                        "Approved Budgeted Headcount: %(total)s, already committed "
                        "to other active requests: %(consumed)s, remaining: %(avail)s."
                    ) % {
                        "req": rec.required_headcount, "job": job.name,
                        "plan": plan.display_name, "total": plan_total,
                        "consumed": consumed_by_others, "avail": max(0, available),
                    })
            elif rec.request_type == "unplanned":
                exc = rec.exceptional_workforce_id.sudo() if rec.exceptional_workforce_id else self.env["pbms.exceptional.workforce.request"]
                if not exc and rec.job_position_id and rec.operating_unit_id:
                    exc = rec._find_matching_exceptional_request(rec.operating_unit_id, rec.job_position_id, exclude=rec)
                if exc and rec.required_headcount:
                    plan_total = exc.headcount
                    consumed_by_others = rec._get_exceptional_consumed_headcount(exc, exclude=rec)
                    available = plan_total - consumed_by_others
                    if available <= 0:
                        raise ValidationError(_(
                            "The approved headcount (%(total)s) for position '%(job)s' on "
                            "Exceptional Workforce Requisition '%(exc)s' has already been fully "
                            "consumed by active requests (%(consumed)s requested). "
                            "No additional recruitment requests can be created or submitted for this position."
                        ) % {
                            "total": plan_total, "job": rec.job_position_id.name if rec.job_position_id else exc.job_id.name,
                            "exc": exc.name, "consumed": consumed_by_others
                        })
                    if rec.required_headcount > available:
                        raise ValidationError(_(
                            "Requested Headcount (%(req)s) for '%(job)s' exceeds the "
                            "approved headcount remaining on Exceptional Workforce Requisition '%(exc)s'. "
                            "Approved Headcount: %(total)s, already committed to other requests: %(consumed)s, "
                            "remaining available: %(avail)s."
                        ) % {
                            "req": rec.required_headcount, "job": rec.job_position_id.name if rec.job_position_id else exc.job_id.name,
                            "exc": exc.name, "total": plan_total,
                            "consumed": consumed_by_others, "avail": available,
                        })

    @api.constrains("is_replacement", "replaced_employee_id")
    def _check_replacement(self):
        """: If replacement, employee or reason must be specified."""
        for rec in self:
            if rec.is_replacement and not rec.replaced_employee_id and not rec.replacement_reason:
                raise ValidationError(
                    _(": Please specify the employee being replaced or the reason for replacement.")
                )

    @api.constrains("employee_category", "sourcing_type", "job_level")
    def _check_job_level_required(self):
        """Job Level is only required for Non-Managerial when Sourcing Type is External."""
        for rec in self:
            if rec.employee_category == "Non Managerial" and rec.sourcing_type == "external" and not rec.job_level:
                raise ValidationError(_(
                    "Job Level (Junior / Senior) is required for Non-Managerial external requests."
                ))
            if rec.employee_category == "Managerial" and rec.job_level:
                rec.job_level = False


    # ---------------------------------------------------------------------
    # Onchange helpers (UX: clear plan / auto-sync fields from approved plan)
    # ---------------------------------------------------------------------
    @api.onchange("employee_category")
    def _onchange_employee_category_clear_job_level(self):
        """Clear Job Level whenever the category is switched to Managerial."""
        for rec in self:
            if rec.employee_category == "Managerial":
                rec.job_level = False

    @api.onchange("operating_unit_id")
    def _onchange_operating_unit_id(self):
        """If the Work Unit changes, auto-sync the approved workforce plan for that unit
        and clear stale exceptional requisition / job position selections."""
        if self.operating_unit_id:
            if self.request_type == "unplanned":
                self.workforce_plan_id = False
                if (
                    self.exceptional_workforce_id
                    and self.exceptional_workforce_id.sudo().operating_unit_id != self.operating_unit_id
                ):
                    self.exceptional_workforce_id = False
            else:
                plans = self._get_approved_manpower_plans(self.operating_unit_id)
                if len(plans) == 1:
                    self.workforce_plan_id = plans.id
                elif plans and self.workforce_plan_id not in plans:
                    self.workforce_plan_id = plans[0].id
                elif not plans:
                    self.workforce_plan_id = False

            if hasattr(self.operating_unit_id, "department") and self.operating_unit_id.department:
                self.department_id = self.operating_unit_id.department
        else:
            self.workforce_plan_id = False
            self.exceptional_workforce_id = False

        if self.workforce_plan_id and self.workforce_plan_id.sudo().org_unit_id != self.operating_unit_id:
            self.workforce_plan_id = False

        if self.job_position_id and self.job_position_id not in self.allowed_job_ids:
            self.job_position_id = False
            if self.request_type == "unplanned":
                self.exceptional_workforce_id = False

    @api.onchange("job_position_id", "workforce_plan_id", "operating_unit_id")
    def _onchange_job_position_id_sync_fields(self):
        """Auto-synchronize Department, Grade, Description, and Qualifications when
        Job Position is selected from the approved manpower plan."""
        if not self.job_position_id:
            return

        # Auto-sync department from job position or operating unit
        if self.job_position_id.department_id:
            self.department_id = self.job_position_id.department_id
        elif self.operating_unit_id and hasattr(self.operating_unit_id,
                                                "department") and self.operating_unit_id.department:
            self.department_id = self.operating_unit_id.department

        # Auto-sync description and qualification from Job Position using sudo() to avoid field-level security checks
        job_pos = self.job_position_id.sudo()
        job_desc = getattr(job_pos, 'job_description', False) or getattr(job_pos, 'description', False)
        if job_desc:
            self.job_description = job_desc

        qual = False
        if hasattr(job_pos, 'qualification_id') and job_pos.qualification_id:
            q_field = job_pos.qualification_id
            if hasattr(q_field, '_name') and q_field._name == 'recruitment.qualification':
                qual = q_field
            elif hasattr(q_field, 'filtered'):
                lines_with_qual = q_field.filtered(lambda l: getattr(l, 'qualification', False))
                if lines_with_qual:
                    first_qual = lines_with_qual[0].qualification
                    if hasattr(first_qual, '_name') and first_qual._name == 'recruitment.qualification':
                        qual = first_qual
        if qual:
            self.qualification_id = qual.id

        if hasattr(job_pos,
                   'requirements') and job_pos.requirements and not self.required_qualifications:
            self.required_qualifications = job_pos.requirements

        # For Unplanned requests, automatically find and sync with the corresponding Exceptional Workforce Request
        if self.request_type == "unplanned":
            job_db_id = self._real_id(self.job_position_id)
            ou_db_id = self._real_id(self.operating_unit_id)

            exc_req = self._find_matching_exceptional_request(
                ou_db_id, job_db_id, exclude=self if self.id else None
            )
            if (
                not exc_req
                and self.exceptional_workforce_id
                and getattr(self.exceptional_workforce_id.sudo().job_id, 'id', False) == job_db_id
                and getattr(self.exceptional_workforce_id.sudo().operating_unit_id, 'id', False) == ou_db_id
            ):
                exc_req = self.exceptional_workforce_id.sudo()

            if exc_req:
                self.exceptional_workforce_id = exc_req.id
                self._onchange_exceptional_workforce_id()
                consumed = self._get_exceptional_consumed_headcount(exc_req, exclude=self if self.id else None)
                remaining = exc_req.headcount - consumed
                if remaining <= 0:
                    return {
                        "warning": {
                            "title": _("Approved Headcount Exhausted"),
                            "message": _(
                                "The approved headcount (%(total)s) for position '%(job)s' on "
                                "Exceptional Workforce Requisition '%(exc)s' has already been fully "
                                "consumed by active requests (%(consumed)s committed).\n\n"
                                "You cannot request additional headcount for this position."
                            ) % {
                                "total": exc_req.headcount,
                                "job": self.job_position_id.name,
                                "exc": exc_req.name,
                                "consumed": consumed,
                            }
                        }
                    }
                elif self.required_headcount > remaining:
                    self.required_headcount = remaining
            return

        # Auto-sync grade if exactly one grade planned
        job_db_id = self._real_id(self.job_position_id)
        lines = self.env["pbms.plan.category.line"]
        if self.workforce_plan_id and job_db_id:
            lines = self.workforce_plan_id.sudo().line_ids.filtered(
                lambda l: l.line_type == "manpower" and l.job_id.id == job_db_id
            )
        elif self.operating_unit_id and job_db_id:
            plans = self._get_approved_manpower_plans(self.operating_unit_id)
            lines = plans.mapped("line_ids").filtered(
                lambda l: l.line_type == "manpower" and l.job_id.id == job_db_id
            )

        grades = lines.mapped("job_grade_id")
        if len(grades) == 1:
            self.job_grade_id = grades.id
        elif getattr(self.job_position_id, 'grade', False):
            self.job_grade_id = self.job_position_id.grade
        elif grades and self.job_grade_id not in grades:
            self.job_grade_id = False


    @api.onchange("workforce_plan_id", "job_position_id", "job_grade_id", "required_headcount")
    def _onchange_plan_headcount_warning(self):
        if self.request_type != "planned" or not self.workforce_plan_id or not self.job_position_id:
            return
        plan = self.workforce_plan_id
        plan_display_name = plan.display_name or plan.name or _("Plan #%s") % plan.id
        matching_lines = self._get_matching_plan_lines(plan, self.job_position_id, self.job_grade_id)
        if not matching_lines:
            return {
                "warning": {
                    "title": _("Job Position not on Plan"),
                    "message": _(
                        "Job Position '%s' is not part of the Approved Workforce "
                        "Plan '%s'. You will not be able to save this request "
                        "until you correct this."
                    ) % (self.job_position_id.name, plan_display_name),
                }
            }
        total = self._get_plan_total_headcount(plan, self.job_position_id, self.job_grade_id)
        consumed = self._get_plan_consumed_headcount(
            plan, self.job_position_id, self.job_grade_id, exclude=self._origin
        )
        available = total - consumed
        if self.required_headcount and self.required_headcount > available:
            return {
                "warning": {
                    "title": _("Headcount Exceeds Plan"),
                    "message": _(
                        "Only %s headcount remain available on this plan for "
                        "'%s' (plan total: %s, already requested: %s)."
                    ) % (available, self.job_position_id.name, total, consumed),
                }
            }

    # ---------------------------------------------------------------------
    # Security Helper Methods
    # ---------------------------------------------------------------------
    def _check_hr_role_or_raise(self):
        """Verify that the current user belongs to group_recruitment_manager / Recruitment Manager group."""
        user = self.env.user
        if user.id in (1, 2) or self.env.is_admin():
            return True

        has_manager_group = (
            user.has_group("custom_recruitment.group_recruitment_manager") or
            user.has_group("custom_recruitment.group_recruitment_administrator") or
            user.has_group("hr_recruitment.group_hr_recruitment_manager")
        )

        if not has_manager_group:
            raise UserError(_(
                "Access Denied: Only members of the Recruitment Manager group (group_recruitment_manager) are authorized to review, approve, or reject recruitment requests."
            ))
        return True



    def _check_submission_work_unit(self):
        self.ensure_one()
        if self._user_has_cross_unit_recruitment_access(self.env.user):
            return

        user_emp = self.env.user.employee_id
        user_ous = self.env["operating.unit"]
        if getattr(self.env.user, "default_operating_unit_id", False):
            user_ous |= self.env.user.default_operating_unit_id
        if getattr(self.env.user, "operating_unit_ids", False):
            user_ous |= self.env.user.operating_unit_ids
        if user_emp:
            if getattr(user_emp, "default_operating_unit_id", False):
                user_ous |= user_emp.default_operating_unit_id
            if hasattr(user_emp, "operating_unit_ids") and user_emp.operating_unit_ids:
                user_ous |= user_emp.operating_unit_ids
            if hasattr(self.env["operating.unit"], "manager_id"):
                user_ous |= self.env["operating.unit"].search([("manager_id", "=", user_emp.id)])
            if hasattr(self.env["operating.unit"], "manager"):
                user_ous |= self.env["operating.unit"].search([("manager", "=", user_emp.id)])

        if self.operating_unit_id and self.operating_unit_id not in user_ous:
            raise UserError(_(
                "You can only submit recruitment requests for your own Work Unit (%s)."
            ) % (", ".join(user_ous.mapped("name")) if user_ous else _("Unassigned")))

    # ---------------------------------------------------------------------
    # Workflow actions
    # ---------------------------------------------------------------------
    def action_submit(self):
        """User submits the request, which routes it to HR for verification.
        Validates work unit membership, position ID and headcount against
        the Approved Workforce Plan."""
        for rec in self:
            rec._check_submission_work_unit()
            rec._check_workforce_plan_or_raise()
            rec.write({
                "state": "submitted",
                "submitted_on": fields.Datetime.now(),
            })
            rec.message_post(body=_(
                "Recruitment request submitted and routed to People Operations Management Directorate for verification."))
            rec._notify_hr()

        # Reload the form to reflect status change immediately
        return {
            "type": "ir.actions.client",
            "tag": "reload",
        }

    def _check_segregation_of_duties(self, action_type):
        """Enforces Segregation of Duties (SoD / Four-Eyes Principle):
        1. Requester cannot Review or Approve their own request.
        2. Reviewer cannot Approve the request (must be a distinct manager)."""
        self.ensure_one()
        current_uid = self.env.uid

        # Requester check
        is_requester = (
            (self.create_uid and self.create_uid.id == current_uid) or
            (self.requested_by and self.requested_by.user_id and self.requested_by.user_id.id == current_uid)
        )

        if action_type == "review":
            if is_requester and not self.env.su:
                raise UserError(_(
                    "Segregation of Duties (SoD) Violation: The initiator/requester cannot review their own recruitment request. "
                    "Verification must be performed by an independent HR Officer."
                ))

        elif action_type == "approve":
            if is_requester and not self.env.su:
                raise UserError(_(
                    "Segregation of Duties (SoD) Violation: The initiator/requester cannot approve their own recruitment request."
                ))
            if self.reviewed_by and self.reviewed_by.id == current_uid and not self.env.su:
                raise UserError(_(
                    "Segregation of Duties (SoD) Violation: The HR Reviewer (%(reviewer)s) cannot also approve this request. "
                    "Approval must be completed by a separate authorized manager (Four-Eyes Principle)."
                ) % {"reviewer": self.reviewed_by.name})

    def action_start_review(self):
        for rec in self:
            rec._check_hr_role_or_raise()
            rec._check_segregation_of_duties("review")
            rec.write({"state": "under_review", "reviewed_by": self.env.uid})
            rec.message_post(body=_("Request is now under HR review by %s.") % self.env.user.name)

        # Reload the form to reflect status change immediately
        return {
            "type": "ir.actions.client",
            "tag": "reload",
        }

    def action_approve(self):
        for rec in self:
            rec._check_hr_role_or_raise()
            rec._check_segregation_of_duties("approve")
            # Re-run checks at approval time since other requests may have consumed headcount.
            rec._check_workforce_plan_or_raise()
            rec.write({
                "state": "approved",
                "approved_by": self.env.uid,
                "approved_on": fields.Datetime.now(),
            })
            rec.message_post(body=_("Recruitment request approved by %s. Eligible for vacancy creation.") % self.env.user.name)

        # Reload the form to reflect status change immediately
        return {
            "type": "ir.actions.client",
            "tag": "reload",
        }

    def action_reject(self):
        for rec in self:
            rec._check_hr_role_or_raise()
            if not rec.rejection_reason:
                raise UserError(_("Please enter a Rejection Reason before rejecting."))
            rec.write({"state": "rejected"})
            rec.message_post(body=_("Request rejected. Reason: %s") % rec.rejection_reason)

        # Reload the form to reflect status change immediately
        return {
            "type": "ir.actions.client",
            "tag": "reload",
        }

    def action_cancel(self):
        for rec in self:
            if rec.state in ("approved",):
                raise UserError(_("Approved requests cannot be cancelled."))
            rec.write({"state": "cancelled"})
            rec.message_post(body=_("Recruitment request cancelled."))

        # Reload the form to reflect status change immediately
        return {
            "type": "ir.actions.client",
            "tag": "reload",
        }

    def action_reset_draft(self):
        for rec in self:
            if rec.state not in ("rejected", "cancelled"):
                raise UserError(_("Only rejected or cancelled requests can be reset to Draft."))
            rec.write({"state": "draft", "rejection_reason": False})
            rec.message_post(body=_("Request reset to Draft."))

        # Reload the form to reflect status change immediately
        return {
            "type": "ir.actions.client",
            "tag": "reload",
        }

    def action_create_vacancy(self):
        """Create a Job Vacancy directly from an approved request."""
        self.ensure_one()
        self._check_hr_role_or_raise()
        if self.state != "approved":
            raise UserError(_("Only approved requests can be converted to a vacancy."))
        if self.vacancy_id:
            self.vacancy_id._auto_sync_hiring_and_competencies()
            return {
                "type": "ir.actions.act_window",
                "res_model": "job.vacancy",
                "res_id": self.vacancy_id.id,
                "view_mode": "form",
                "target": "current",
            }

        # Calculate opening date and closing date according to sourcing policy
        opening_date = fields.Date.today()
        # Internal vacancies run 3 calendar days inclusive of opening and closing dates (open + 2 days)
        days = 2 if self.sourcing_type == "internal" else 5
        last_date = getattr(self, 'last_date_to_apply', False) or (opening_date + timedelta(days=days))

        # Build competency lines from job position / mapping if available
        comp_lines = []
        if self.job_position_id:
            job = self.job_position_id
            if getattr(job, 'competencies_id', False) and job.competencies_id:
                for comp_line in job.competencies_id:
                    if comp_line.competencies:
                        comp_lines.append((0, 0, {
                            'competency_id': comp_line.competencies.id,
                            'required_level': 'intermediate',
                            'notes': getattr(comp_line, 'requirement', '') or '',
                        }))
            if not comp_lines:
                mapping = self.env['competency.role.mapping'].search([
                    ('job_position_id', '=', job.id),
                    ('state', '=', 'approved')
                ], limit=1)
                if not mapping:
                    mapping = self.env['competency.role.mapping'].search([
                        ('job_position_id', '=', job.id)
                    ], limit=1)
                level_map = {'1': 'basic', '2': 'intermediate', '3': 'advanced', '4': 'expert'}
                if mapping and mapping.line_ids:
                    for line in mapping.line_ids:
                        req_lvl = level_map.get(str(line.required_proficiency), 'intermediate')
                        comp_lines.append((0, 0, {
                            'competency_id': line.competency_id.id,
                            'required_level': req_lvl,
                        }))
                else:
                    comps = self.env['competency.competency'].search([
                        ('applicable_job_ids', 'in', [job.id]),
                        ('status', '=', 'active')
                    ])
                    if not comps:
                        comps = self.env['competency.competency'].search([
                            ('status', '=', 'active')
                        ], limit=4)
                    for comp in comps:
                        comp_lines.append((0, 0, {
                            'competency_id': comp.id,
                            'required_level': 'intermediate',
                        }))

        grade_id = self.job_grade_id.id if self.job_grade_id else (
            self.job_position_id.grade.id if getattr(self.job_position_id, 'grade', False) else False
        )

        resp_id = self.env.user.employee_id.id if self.env.user.employee_id else False
        vacancy = self.env["job.vacancy"].create({
            "recruitment_request_id": self.id,
            "recruitment_reference": self.reference,
            "job_position": self.job_position_id.id,
            "job_grade": grade_id,
            "operating_unit_id": self.operating_unit_id.id,
            "responsible": resp_id,
            "no_of_vacancies": self.required_headcount,
            "type_of_employment": "Permanent" if self.employment_type == "permanent" else "Contractual",
            "sourcing_type": self.sourcing_type,
            "recruitment_type": "Internal" if self.sourcing_type == "internal" else "External",
            "internal_movement_type": "external" if self.sourcing_type == "external" else "promotion",
            "vacancy_description": self.job_description or "",
            "opening_date": opening_date,
            "last_date_to_apply": last_date,
            "employee_category": self.employee_category,
            "job_level": self.job_level if self.employee_category == "Non Managerial" else False,
            "competency_line_ids": comp_lines,
            "hiring_details": [(0, 0, {
                "work_unit": self.operating_unit_id.id,
                "responsible_employee": resp_id,
                "number_of_openings": self.required_headcount or 1,
                "planned_positions": self.required_headcount or 1,
                "status": "In Progress",
            })],
        })
        self.write({"vacancy_id": vacancy.id})
        self.message_post(body=_("Vacancy %s created from this request.") % vacancy.reference)
        return {
            "type": "ir.actions.act_window",
            "res_model": "job.vacancy",
            "res_id": vacancy.id,
            "view_mode": "form",
            "target": "current",
        }

    # ---------------------------------------------------------------------
    # Notifications
    # ---------------------------------------------------------------------
    def _notify_hr(self):
        """Notify HR managers/responsible of new recruitment request cleanly without spamming group channels."""
        self.ensure_one()
        body = _(
            "A new Recruitment Request %(ref)s has been submitted by %(user)s "
            "for the position %(pos)s in %(unit)s. Please review."
        ) % {
            "ref": self.reference,
            "user": self.requested_by.name if self.requested_by else self.env.user.name,
            "pos": self.job_position_id.name or "",
            "unit": self.operating_unit_id.name or "",
        }

        # Route to specific recruitment responsible if defined on the job position
        target_user = self.job_position_id.sudo().user_id if self.job_position_id and self.job_position_id.sudo().user_id else False
        if target_user and target_user.sudo().partner_id:
            channel = self.env["discuss.channel"].sudo()._get_or_create_chat(
                partners_to=[target_user.sudo().partner_id.id]
            )
            channel.message_post(body=body, message_type="comment", subtype_xmlid="mail.mt_comment")
        else:
            # Log directly on the recruitment request chatter
            self.message_post(body=body, message_type="comment", subtype_xmlid="mail.mt_comment")



    @api.onchange("request_type")
    def _onchange_request_type_reset(self):
        if self.request_type == "planned":
            self.exceptional_workforce_id = False
        elif self.request_type == "unplanned":
            self.workforce_plan_id = False
            self.job_position_id = False
            self.job_grade_id = False

    @api.onchange("exceptional_workforce_id")
    def _onchange_exceptional_workforce_id(self):
        """Auto-populate headcount, position, grade, justification, sourcing,
        employment type, department, category, and level from the approved
        PBMS Exceptional Workforce Requisition."""
        req = self.exceptional_workforce_id.sudo() if self.exceptional_workforce_id else False
        if not req:
            return

        if req.department_id:
            self.department_id = req.department_id
        elif self.operating_unit_id and getattr(self.operating_unit_id, "department", False):
            self.department_id = self.operating_unit_id.department

        if req.job_id:
            self.job_position_id = req.job_id

        # Grade
        target_grade = req.job_grade_id
        if not target_grade and hasattr(req.job_id, "grade") and req.job_id.grade:
            target_grade = req.job_id.grade
        if target_grade:
            self.job_grade_id = target_grade

        # Headcount & Justification
        if req.headcount:
            self.required_headcount = req.headcount

        if hasattr(req, "justification_category_id") and req.justification_category_id:
            if req.justification:
                self.justification = f"[{req.name}] {req.justification_category_id.name}: {req.justification}"
            else:
                self.justification = f"[{req.name}] {req.justification_category_id.name}"
        elif req.justification:
            self.justification = f"[{req.name}] {req.justification}"
        elif req.name:
            self.justification = f"[{req.name}] Exceptional workforce need"

        # Sourcing Type & Employment Type
        if req.sourcing_type and req.sourcing_type in dict(self._fields["sourcing_type"].selection):
            self.sourcing_type = req.sourcing_type
        if req.employment_type and req.employment_type in dict(self._fields["employment_type"].selection):
            self.employment_type = req.employment_type

        # Job Category and Job Level based on Job Grade
        grade = target_grade or self.job_grade_id
        if grade and getattr(grade, "category", False) and getattr(grade.category, "category_name", "") == "Managerial":
            self.employee_category = "Managerial"
            self.job_level = False
        else:
            self.employee_category = "Non Managerial"
            if grade and getattr(grade, "grade_level", False) in ("junior", "senior"):
                self.job_level = grade.grade_level
            else:
                self.job_level = "senior"

class OperatingUnitRecruitment(models.Model):
    _inherit = "operating.unit"

    recruitment_request_ids = fields.One2many(
        "recruitment.request", "operating_unit_id", string="Recruitment Requests"
    )
    recruitment_request_count = fields.Integer(
        string="Total Requests", compute="_compute_recruitment_request_stats"
    )
    recruitment_headcount_total = fields.Integer(
        string="Total Headcount Requested", compute="_compute_recruitment_request_stats"
    )
    recruitment_pending_count = fields.Integer(
        string="Pending Requests", compute="_compute_recruitment_request_stats"
    )
    recruitment_approved_count = fields.Integer(
        string="Approved Requests", compute="_compute_recruitment_request_stats"
    )

    def _compute_recruitment_request_stats(self):
        for rec in self:
            requests = rec.recruitment_request_ids.filtered(lambda r: r.state != 'cancelled')
            rec.recruitment_request_count = len(requests)
            rec.recruitment_headcount_total = sum(requests.mapped('required_headcount'))
            rec.recruitment_pending_count = len(requests.filtered(lambda r: r.state in ('submitted', 'under_review')))
            rec.recruitment_approved_count = len(requests.filtered(lambda r: r.state == 'approved'))

    def action_view_recruitment_requests(self):
        self.ensure_one()
        domain = [("operating_unit_id", "=", self.id)]
        if self.env.context.get("my_requests_only"):
            domain.extend([
                "|",
                ("create_uid", "=", self.env.uid),
                ("requested_by.user_id", "=", self.env.uid),
            ])
        return {
            "name": _("Recruitment Requests: %s") % self.name,
            "type": "ir.actions.act_window",
            "res_model": "recruitment.request",
            "view_mode": "list,form",
            "domain": domain,
            "context": {
                "default_operating_unit_id": self.id,
                "search_default_grp_pos": 1,
            },
        }

    def action_create_new_recruitment_request(self):
        ctx = dict(self.env.context)
        if len(self) == 1:
            ctx['default_operating_unit_id'] = self.id
        return {
            'name': _('New Recruitment Request'),
            'type': 'ir.actions.act_window',
            'res_model': 'recruitment.request',
            'view_mode': 'form',
            'views': [(self.env.ref('custom_recruitment.recruitment_request_form_view').id, 'form')],
            'target': 'current',
            'context': ctx,
        }
