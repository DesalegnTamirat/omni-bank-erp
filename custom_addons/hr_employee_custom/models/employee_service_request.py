# -*- coding: utf-8 -*-
from odoo import fields, models, api, _
import re
import logging
from datetime import timedelta
from dateutil.relativedelta import relativedelta
from markupsafe import Markup, escape
from odoo.exceptions import ValidationError, UserError
from odoo.tools.sql import table_exists

_logger = logging.getLogger(__name__)


# NOTE: the 'service.request.type' model previously defined here was removed
# to avoid a duplicate _name declaration conflicting with service_request_type.py,
# which is the authoritative definition (see service_request_type.py).


class ServiceRequestEmployee(models.Model):
    _name = "employee.service.request"
    _description = "Employee Service Request"
    _rec_name = "reference"

    # =========================================================================
    # FIELDS
    # =========================================================================
    reference = fields.Char(
        string='Ref',
        required=True,
        copy=False,
        readonly=True,
        default=lambda self: _('New'),
    )

    status = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Submitted'),
        ('in_progress', 'In Progress'),
        ('completed', 'Completed'),
        ('rejected', 'Rejected'),
    ], default='draft', readonly=True)

    sr_type = fields.Many2one("service.request.type", string="Request Type")

    sr_category = fields.Selection([
        ("Self Service Letter", "Self Service Letter"),
    ], string="SR Category", default="Self Service Letter", required=True)

    @api.model
    def _is_workunit_manager(self, employee=None, user=None):
        """Check if an employee or user is a Work Unit Manager.
        Strictly restricted to Work Unit Managers (operating unit managers, department managers,
        line managers heading a unit) and HR administrators.
        General coach-only employees are excluded.
        """
        if user:
            usr = user
            emp = employee or getattr(usr, 'employee_id', False) or self.env['hr.employee'].sudo().search([('user_id', '=', usr.id)], limit=1)
        elif employee:
            emp = employee
            usr = emp.user_id if emp.user_id else False
        else:
            usr = self.env.user
            emp = getattr(usr, 'employee_id', False) or self.env['hr.employee'].sudo().search([('user_id', '=', usr.id)], limit=1)

        if not emp and usr:
            return usr._is_admin() or usr.has_group('base.group_system')

        # 1. Explicit Operating Unit Manager
        is_ou_manager = False
        if emp:
            if hasattr(self.env['operating.unit'], 'manager_id'):
                is_ou_manager = self.env['operating.unit'].sudo().search_count([
                    ('manager_id', '=', emp.id),
                    ('active', '=', True),
                ]) > 0 or bool(emp.default_operating_unit_id and emp.default_operating_unit_id.manager_id == emp)
            if not is_ou_manager and hasattr(emp, 'operating_unit_id') and emp.operating_unit_id:
                is_ou_manager = bool(getattr(emp.operating_unit_id, 'manager_id', False) == emp)

        # 2. Explicit Department Manager
        is_dept_manager = False
        if emp:
            is_dept_manager = self.env['hr.department'].sudo().search_count([
                ('manager_id', '=', emp.id)
            ]) > 0 or bool(emp.department_id and emp.department_id.manager_id == emp)

        # 3. Line Manager with active subordinates (Branch/Team/Unit Manager)
        is_line_manager = False
        if emp:
            is_line_manager = self.env['hr.employee'].sudo().search_count([
                ('parent_id', '=', emp.id),
                ('active', '=', True)
            ]) > 0

        # 4. HR Admin / Superuser
        is_hr_admin = False
        if usr:
            is_hr_admin = (
                usr.has_group('hr_employee_custom.group_service_request_manager')
                or usr.has_group('hr.group_hr_manager')
                or usr._is_admin()
            )

        return is_ou_manager or is_dept_manager or is_line_manager or is_hr_admin

    @api.model
    def _get_letter_name_selection(self):
        options = [
            ("Guarantee Letter", "Guarantee Letter"),
            ("Support Letter",   "Support Letter"),
        ]
        if self._is_workunit_manager():
            options.append(("Acting Request", "Acting Request"))
        return options

    letter_name = fields.Selection(
        selection=_get_letter_name_selection,
        string="Request Name",
        required=True,
    )

    authorizing_office = fields.Selection([
        ("head_office",              "Head Office"),
        ("adama_area_office",        "Adama Area Office"),
        ("debre_markos_area_office", "Debre Markos Area Office"),
        ("debre_brehan_area_office", "Debre Brehan Area Office"),
        ("hawassa_area_office",      "Hawassa Area Office"),
        ("jimma_area_office",        "Jimma Area Office"),
        ("bahir_dar_district_office","Bahir Dar District Office"),
        ("east_aa_district_office",  "East AA District Office"),
        ("west_aa_district_office",  "West AA District Office"),
        ("south_aa_district_office", "South AA District Office"),
        ("dessie_district_office",   "Dessie District Office"),
        ("mekelle_district_office",  "Mekelle District Office"),
    ], string="Authorizing Office", required=True, default="head_office")

    sr_date = fields.Date(string="SR Date", default=fields.Date.context_today)

    expecting_date = fields.Date(
        string="Application Date",
        default=fields.Date.context_today,
        readonly=True,
    )
    acting_duration = fields.Integer(
        string="Duration (Days)",
        default=0,
        help="Inclusive calendar duration of the acting assignment in days.",
    )
    acting_end_date = fields.Date(
        string="End Date",
        compute="_compute_acting_end_date",
        inverse="_inverse_acting_end_date",
        store=True,
        readonly=False,
    )

    sr_comments = fields.Text(string="Request Details")

    attachment = fields.Many2many(
        'ir.attachment',
        'ir_emp_service_req_attachment_rel',
        'emp_ser_attach_ids',
        string="Attachment",
    )

    authorizer_id = fields.Many2one("hr.employee", string="Authorizer", ondelete="set null")

    # -------------------------------------------------------------------------
    # Employee information – all populated in default_get
    # -------------------------------------------------------------------------
    employee_id = fields.Many2one("hr.employee", string="Employee Name", readonly=True)

    employee_manager   = fields.Char(string="Manager",       readonly=True)
    manager_user_id    = fields.Integer(string="Manager User ID",    readonly=True)
    manager_partner_id = fields.Integer(string="Manager Partner ID", readonly=True)

    employee_work_unit = fields.Char(string="Employee Work Unit", readonly=True)
    employee_position  = fields.Many2one("hr.job",         string="Position", readonly=True)
    employee_grade     = fields.Many2one("employee.grade", string="Grade",    readonly=True)
    employee_category  = fields.Char(string="Category",  readonly=True)
    employee_gender    = fields.Char(string="Gender",    readonly=True)
    employee_mail      = fields.Char(string="Email",     readonly=True)
    employee_phone     = fields.Char(string="Employee Phone Number", readonly=True)

    # -------------------------------------------------------------------------
    # Guarantee Letter
    # -------------------------------------------------------------------------
    name_of_the_external_person = fields.Char(string="Name of the external Person")
    name_of_the_organization    = fields.Char(string="Name of the Organization")
    organization_address        = fields.Char(string="Organization Address")
    organization_email_address  = fields.Char(string="Organization Email Address")
    sub_city     = fields.Char(string="Sub City")
    woreda       = fields.Char(string="Woreda")
    kebele       = fields.Char(string="Kebele")
    phone_number = fields.Char(string="Phone Number")

    # -------------------------------------------------------------------------
    # Support Letter
    # -------------------------------------------------------------------------
    organization_name = fields.Char(
        string="Addressed To / Recipient",
        default="To Whom It May Concern",
        help="Name of the organization, embassy, university, or authority requesting the letter.",
    )
    support_purpose = fields.Selection([
        ('general', 'General Confirmation'),
        ('visa', 'Visa / Embassy Application'),
        ('financial', 'Bank / Financial / Loan Application'),
        ('academic', 'Academic / Higher Education Application'),
        ('government', 'Government / Administrative Office'),
        ('other', 'Other Purpose'),
    ], string="Support Purpose", default='general')
    support = fields.Text(
        string="Specific Purpose / Remarks",
        help="Optional additional details, special instructions, or custom purpose.",
    )
    include_salary = fields.Boolean(
        string="Include Salary in Letter?",
        default=False,
        help="Check this if the support letter must state the monthly gross salary.",
    )
    salary = fields.Float(
        string="Monthly Gross Salary",
        readonly=True,
        help="Monthly gross salary to be stated in the letter.",
    )
    salary_in_words = fields.Char(
        string="Salary in Words",
        compute="_compute_support_salary_words",
        store=True,
        readonly=True,
    )
    letter_language = fields.Selection([
        ('en', 'English'),
        ('am', 'Amharic'),
    ], string="Letter Language", default='en', required=True)
    permanent_emp = fields.Boolean(
        string="Permanent Employee",
        default=True,
    )
    job_position = fields.Char(string="Job Position")
    hire_date = fields.Date(string="Hire Date / Start Date")

    # -------------------------------------------------------------------------
    # Acting Request
    # -------------------------------------------------------------------------
    acting_allowed_job_ids = fields.Many2many(
        "hr.job",
        compute="_compute_acting_allowed_job_ids",
        readonly=True,
        string="Allowed Positions for Work Unit",
    )
    acting_vacant_position_id = fields.Many2one(
        "hr.job",
        string="Vacant Position (Acting)",
        domain="[('active', '=', True)]",
    )
    acting_request_details = fields.Text(string="Request Details")

    # Replaced Employee (Current Position Holder)
    replaced_employee_id = fields.Many2one("hr.employee", string="Replaced Employee")
    replaced_employee_name = fields.Char(string="Full Name (Replaced)", compute="_compute_replaced_employee_fields", store=True, readonly=False)
    replaced_position_id = fields.Many2one("hr.job", string="Position (Replaced)", compute="_compute_replaced_employee_fields", store=True, readonly=False)
    replaced_work_unit = fields.Char(string="Work Unit (Replaced)", compute="_compute_replaced_employee_fields", store=True, readonly=False)
    replaced_salary = fields.Float(string="Salary (Replaced)", compute="_compute_replaced_employee_fields", store=True, readonly=False)
    replaced_reason = fields.Selection([
        ('maternity', 'Maternity Leave'),
        ('sick', 'Extended Sick Leave'),
        ('study', 'Study / Education Leave'),
        ('annual', 'Annual Leave'),
        ('resignation', 'Resignation / Separation'),
        ('suspension', 'Disciplinary Suspension'),
        ('secondment', 'Secondment / Special Assignment'),
        ('transfer', 'Transfer / Promotion Vacancy'),
        ('other', 'Other Reason'),
    ], string="Reason for Change")
    replaced_reason_other = fields.Char(string="Specify Reason")

    # Suggested Employee (Acting)
    suggested_allowed_employee_ids = fields.Many2many(
        "hr.employee",
        compute="_compute_suggested_allowed_employee_ids",
        readonly=True,
        string="Allowed Suggested Employees",
    )
    suggested_employee_id = fields.Many2one(
        "hr.employee",
        string="Suggested Employee (Acting)",
        domain="[('id', 'in', suggested_allowed_employee_ids)]",
    )
    suggested_employee_name = fields.Char(string="Full Name (Suggested)", compute="_compute_suggested_employee_fields", store=True, readonly=False)
    suggested_current_position_id = fields.Many2one("hr.job", string="Current Position (Suggested)", compute="_compute_suggested_employee_fields", store=True, readonly=False)
    suggested_work_unit = fields.Char(string="Work Unit (Suggested)", compute="_compute_suggested_employee_fields", store=True, readonly=False)
    suggested_position_id = fields.Many2one(
        "hr.job",
        string="Suggested Position (Acting)",
        compute="_compute_suggested_employee_fields",
        store=True,
        readonly=False,
        domain="[('id', 'in', acting_allowed_job_ids)]",
    )
    suggested_salary = fields.Float(string="Salary (Suggested)", compute="_compute_suggested_employee_fields", store=True, readonly=False)

    # Base64 Database Attachment (Physical bytea column)
    acting_attachment_file = fields.Binary(string="Attachment (Base64)", attachment=False)
    acting_attachment_filename = fields.Char(string="Attachment Filename")
    supplementary_role_id = fields.Many2one("supplementary.role", string="Supplementary Role Record", readonly=True, copy=False)

    # -------------------------------------------------------------------------
    # Extension Fields
    # -------------------------------------------------------------------------
    rejection_reason = fields.Text(
        string="Reason for Rejection", readonly=True, copy=False
    )
    pobox = fields.Char(string="P.O. Box")
    ref_num = fields.Char(string="Reference Number (External Letter)")
    type_guarantee = fields.Selection([('in', 'In'), ('out', 'Out')], string="Type of Guarantee")
    effective_date = fields.Date(string="Effective Date")
    guarantee_amount = fields.Float(string="Guarantee Amount")

    # =========================================================================
    # ONCHANGES / SYNC LOGIC
    # =========================================================================

    @api.onchange('letter_name')
    def _onchange_letter_name(self):
        if self.letter_name and self.sr_category == 'Self Service Letter':
            sr_type_model = self.env['service.request.type']
            domain = []
            if 'name' in sr_type_model._fields:
                domain.append(('name', '=', self.letter_name))
            if 'sr_type' in sr_type_model._fields:
                domain.append(('sr_type', '=', self.letter_name))

            search_domain = ['|'] * (len(domain) - 1) + domain if len(domain) > 1 else domain
            sr_type_rec = sr_type_model.search(search_domain, limit=1)
            if not sr_type_rec:
                create_vals = {}
                if 'name' in sr_type_model._fields:
                    create_vals['name'] = self.letter_name
                if 'sr_type' in sr_type_model._fields:
                    create_vals['sr_type'] = self.letter_name
                sr_type_rec = sr_type_model.create(create_vals)
            self.sr_type = sr_type_rec.id

        if self.letter_name == 'Acting Request':
            return {
                'domain': {
                    'acting_vacant_position_id': [('active', '=', True)],
                    'suggested_position_id': [('active', '=', True)],
                }
            }

    @api.onchange('replaced_reason')
    def _onchange_replaced_reason(self):
        if self.replaced_reason != 'other':
            self.replaced_reason_other = False

    @api.depends('replaced_employee_id')
    def _compute_replaced_employee_fields(self):
        for rec in self:
            if rec.replaced_employee_id:
                emp = rec.replaced_employee_id
                rec.replaced_employee_name = emp.name or ''
                rec.replaced_position_id = emp.job_id.id if emp.job_id else False
                wu = getattr(emp, 'default_operating_unit_id', False) or getattr(emp, 'department_id', False)
                rec.replaced_work_unit = wu.name if wu else ''
                wage = 0.0
                if hasattr(emp, 'get_experience_letter_salary_info'):
                    wage = emp.get_experience_letter_salary_info().get('amount', 0.0)
                rec.replaced_salary = wage
            else:
                rec.replaced_employee_name = False
                rec.replaced_position_id = False
                rec.replaced_work_unit = False
                rec.replaced_salary = 0.0

    @api.depends('suggested_employee_id', 'acting_vacant_position_id')
    def _compute_suggested_employee_fields(self):
        for rec in self:
            if rec.suggested_employee_id:
                emp = rec.suggested_employee_id
                rec.suggested_employee_name = emp.name or ''
                rec.suggested_current_position_id = emp.job_id.id if emp.job_id else False
                wu = getattr(emp, 'default_operating_unit_id', False) or getattr(emp, 'department_id', False)
                rec.suggested_work_unit = wu.name if wu else ''
                if not rec.suggested_position_id and rec.acting_vacant_position_id:
                    rec.suggested_position_id = rec.acting_vacant_position_id.id
                wage = 0.0
                if hasattr(emp, 'get_experience_letter_salary_info'):
                    wage = emp.get_experience_letter_salary_info().get('amount', 0.0)
                rec.suggested_salary = wage
            else:
                rec.suggested_employee_name = False
                rec.suggested_current_position_id = False
                rec.suggested_work_unit = False
                rec.suggested_salary = 0.0

    @api.onchange('acting_vacant_position_id')
    def _onchange_acting_vacant_position(self):
        if self.acting_vacant_position_id and not self.suggested_position_id:
            self.suggested_position_id = self.acting_vacant_position_id

        if not self.acting_vacant_position_id or self.letter_name != 'Acting Request':
            return {'domain': {'suggested_employee_id': [('id', 'in', [])]}}

        target_grade = self._get_acting_target_grade(self.acting_vacant_position_id)
        if not target_grade:
            return {'domain': {'suggested_employee_id': [('id', 'in', [])]}}

        eligible_grade_ids = self._get_eligible_acting_grade_ids(target_grade)
        if not eligible_grade_ids:
            return {'domain': {'suggested_employee_id': [('id', 'in', [])]}}

        domain = [
            ('active', '=', True),
            ('job_grade', 'in', eligible_grade_ids),
        ]
        if self.replaced_employee_id:
            domain.append(('id', '!=', self.replaced_employee_id.id))

        allowed_emps = self.env['hr.employee'].search(domain)
        if self.suggested_employee_id and self.suggested_employee_id.id not in allowed_emps.ids:
            self.suggested_employee_id = False

        return {
            'domain': {
                'suggested_employee_id': [('id', 'in', allowed_emps.ids)],
            }
        }

    @api.onchange('replaced_employee_id')
    def _onchange_replaced_employee_id(self):
        if self.replaced_employee_id and self.suggested_employee_id and self.suggested_employee_id.id == self.replaced_employee_id.id:
            self.suggested_employee_id = False

        if not self.acting_vacant_position_id or self.letter_name != 'Acting Request':
            return {'domain': {'suggested_employee_id': [('id', 'in', [])]}}

        target_grade = self._get_acting_target_grade(self.acting_vacant_position_id)
        if not target_grade:
            return {'domain': {'suggested_employee_id': [('id', 'in', [])]}}

        eligible_grade_ids = self._get_eligible_acting_grade_ids(target_grade)
        if not eligible_grade_ids:
            return {'domain': {'suggested_employee_id': [('id', 'in', [])]}}

        domain = [
            ('active', '=', True),
            ('job_grade', 'in', eligible_grade_ids),
        ]
        if self.replaced_employee_id:
            domain.append(('id', '!=', self.replaced_employee_id.id))

        allowed_emps = self.env['hr.employee'].search(domain)
        return {
            'domain': {
                'suggested_employee_id': [('id', 'in', allowed_emps.ids)],
            }
        }

    @api.onchange('suggested_employee_id')
    def _onchange_suggested_employee_id(self):
        if self.suggested_employee_id and self.replaced_employee_id and self.replaced_employee_id.id == self.suggested_employee_id.id:
            self.replaced_employee_id = False

        domain = [('active', '=', True)]
        if self.suggested_employee_id:
            domain.append(('id', '!=', self.suggested_employee_id.id))
        res = {
            'domain': {
                'replaced_employee_id': domain,
            }
        }
        if self.letter_name == 'Acting Request' and self.suggested_employee_id and 'supplementary.role' in self.env:
            SuppRole = self.env['supplementary.role']
            exclude = [self.supplementary_role_id.id] if self.supplementary_role_id else []
            existing = SuppRole._find_active_approved_acting(
                self.suggested_employee_id,
                exclude_ids=exclude,
                start_date=self.expecting_date,
                end_date=self.acting_end_date,
            )
            if existing:
                res['warning'] = {
                    'title': _("Already Has Active Acting Position"),
                    'message': SuppRole._format_active_acting_message(self.suggested_employee_id, existing),
                }
        return res

    @api.constrains('suggested_employee_id', 'expecting_date', 'acting_end_date', 'letter_name')
    def _check_acting_suggested_not_already_active(self):
        if 'supplementary.role' not in self.env:
            return
        SuppRole = self.env['supplementary.role']
        for rec in self:
            if (
                rec.letter_name == 'Acting Request'
                and rec.suggested_employee_id
                and rec.status not in ('completed', 'rejected', 'cancelled')
            ):
                exclude = [rec.supplementary_role_id.id] if rec.supplementary_role_id else []
                existing = SuppRole._find_active_approved_acting(
                    rec.suggested_employee_id,
                    exclude_ids=exclude,
                    start_date=rec.expecting_date,
                    end_date=rec.acting_end_date,
                )
                if existing:
                    raise ValidationError(
                        SuppRole._format_active_acting_message(rec.suggested_employee_id, existing)
                    )

    @api.constrains('replaced_employee_id', 'suggested_employee_id', 'letter_name')
    def _check_acting_replaced_suggested_distinct(self):
        for rec in self:
            if rec.letter_name == 'Acting Request':
                if rec.replaced_employee_id and rec.suggested_employee_id:
                    if rec.replaced_employee_id.id == rec.suggested_employee_id.id:
                        raise ValidationError(_(
                            "The Suggested Employee (Acting) cannot be the same person as the Replaced Employee (%(emp)s)."
                        ) % {'emp': rec.replaced_employee_id.name})

    @api.constrains('letter_name')
    def _check_acting_request_permission(self):
        for rec in self:
            if rec.letter_name == 'Acting Request':
                emp = rec.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.uid)], limit=1)
                if not rec._is_workunit_manager(employee=emp):
                    raise ValidationError(_(
                        "Access Restricted: Acting Requests can only be initiated by a Work Unit Manager."
                    ))

    @api.constrains('sr_comments', 'letter_name')
    def _check_sr_comments_required(self):
        for rec in self:
            if rec.letter_name in ('Guarantee Letter', 'Support Letter') and not rec.sr_comments:
                raise ValidationError(_("Request Details is mandatory for %s.") % rec.letter_name)

    def _auto_init(self):
        res = super()._auto_init()
        if table_exists(self.env.cr, 'employee_service_request'):
            try:
                with self.env.cr.savepoint(flush=False):
                    self.env.cr.execute("""
                        UPDATE employee_service_request
                        SET acting_duration = (acting_end_date - expecting_date) + 1
                        WHERE letter_name = 'Acting Request'
                          AND expecting_date IS NOT NULL
                          AND acting_end_date IS NOT NULL
                          AND acting_end_date >= expecting_date
                          AND (acting_duration IS NULL OR acting_duration = 0);
                    """)
            except Exception as e:
                _logger.warning("Could not backfill acting_duration in _auto_init: %s", e)
        return res

    @staticmethod
    def _compute_acting_end_date_from_duration(start_val, days):
        """Return inclusive end date from start_date and day count."""
        start_d = fields.Date.to_date(start_val)
        return start_d + timedelta(days=int(days) - 1)

    @staticmethod
    def _compute_acting_duration_from_dates(start_val, end_val):
        """Return inclusive calendar days between start_date and end_date."""
        start_d = fields.Date.to_date(start_val)
        end_d = fields.Date.to_date(end_val)
        return (end_d - start_d).days + 1

    @api.depends('expecting_date', 'acting_duration')
    def _compute_acting_end_date(self):
        for rec in self:
            start_date = rec.expecting_date or fields.Date.context_today(rec)
            if start_date and rec.acting_duration and rec.acting_duration >= 1:
                rec.acting_end_date = self._compute_acting_end_date_from_duration(start_date, rec.acting_duration)

    def _inverse_acting_end_date(self):
        for rec in self:
            start_date = rec.expecting_date or fields.Date.context_today(rec)
            if start_date and rec.acting_end_date and rec.acting_end_date >= start_date:
                days = self._compute_acting_duration_from_dates(start_date, rec.acting_end_date)
                if rec.acting_duration != days:
                    rec.acting_duration = days
            elif not rec.acting_end_date and rec.acting_duration:
                rec.acting_duration = 0

    def _check_acting_max_duration_warning(self):
        """Return a UI warning dict if acting_end_date violates acting date bounds."""
        if self.letter_name == 'Acting Request' and self.acting_end_date:
            start_date = self.expecting_date or fields.Date.context_today(self)
            if self.acting_end_date < start_date:
                return {
                    'warning': {
                        'title': _("Invalid End Date"),
                        'message': _("End Date cannot be earlier than Application Date."),
                    }
                }
            max_date = start_date + relativedelta(months=6)
            if self.acting_end_date > max_date:
                return {
                    'warning': {
                        'title': _("Exceeded Maximum Duration"),
                        'message': _(
                            "Acting duration cannot exceed a maximum of 6 months.\n"
                            "The maximum allowable End Date for Application Date %s is %s."
                        ) % (start_date, max_date),
                    }
                }
        return {}

    @api.constrains('expecting_date', 'acting_end_date', 'acting_duration', 'letter_name')
    def _check_acting_duration(self):
        for rec in self:
            if rec.letter_name == 'Acting Request':
                if rec.acting_duration and rec.acting_duration < 0:
                    raise ValidationError(_("Duration (Days) cannot be negative."))
                if not rec.acting_end_date:
                    raise ValidationError(_("Please specify the End Date for the Acting Request."))
                start_date = rec.expecting_date or fields.Date.today()
                if rec.acting_end_date < start_date:
                    raise ValidationError(_("End Date cannot be earlier than Application Date."))
                max_date = start_date + relativedelta(months=6)
                if rec.acting_end_date > max_date:
                    raise ValidationError(_(
                        "Acting duration cannot exceed a maximum of 6 months.\n\n"
                        "• Application Date: %(start)s\n"
                        "• End Date entered: %(end)s\n"
                        "• Maximum allowable End Date: %(max_date)s\n\n"
                        "Setting an acting assignment longer than 6 months is strictly prohibited."
                    ) % {
                        'start': start_date,
                        'end': rec.acting_end_date,
                        'max_date': max_date,
                    })

    @api.onchange('acting_duration')
    def _onchange_acting_duration(self):
        if self.acting_duration is not False and self.acting_duration < 0:
            self.acting_duration = 0
            self.acting_end_date = False
            return {
                'warning': {
                    'title': _("Invalid Duration"),
                    'message': _("Duration (Days) cannot be negative."),
                }
            }
        if not self.acting_duration:
            self.acting_end_date = False
            return {}
        start_date = self.expecting_date or fields.Date.context_today(self)
        self.acting_end_date = self._compute_acting_end_date_from_duration(start_date, self.acting_duration)
        return self._check_acting_max_duration_warning()

    @api.onchange('expecting_date')
    def _onchange_expecting_date_duration(self):
        start_date = self.expecting_date or fields.Date.context_today(self)
        if self.acting_duration and self.acting_duration >= 1:
            self.acting_end_date = self._compute_acting_end_date_from_duration(start_date, self.acting_duration)
            return self._check_acting_max_duration_warning()
        if self.acting_end_date:
            if self.acting_end_date >= start_date:
                self.acting_duration = self._compute_acting_duration_from_dates(start_date, self.acting_end_date)
                return self._check_acting_max_duration_warning()
            self.acting_duration = 0
            return self._check_acting_max_duration_warning()
        return {}

    @api.onchange('acting_end_date', 'letter_name')
    def _onchange_acting_dates(self):
        if not self.acting_end_date:
            self.acting_duration = 0
            return {}
        start_date = self.expecting_date or fields.Date.context_today(self)
        if self.acting_end_date < start_date:
            self.acting_duration = 0
            return self._check_acting_max_duration_warning()
        self.acting_duration = self._compute_acting_duration_from_dates(start_date, self.acting_end_date)
        return self._check_acting_max_duration_warning()

    def _get_requester_work_unit(self):
        self.ensure_one()
        emp = self.employee_id
        if not emp:
            emp = self.env['hr.employee'].sudo().search([('user_id', '=', self.env.uid)], limit=1)
        if emp:
            if hasattr(emp, 'default_operating_unit_id') and emp.default_operating_unit_id:
                return emp.default_operating_unit_id
            if hasattr(emp, 'operating_unit_ids') and emp.operating_unit_ids:
                return emp.operating_unit_ids[0]
        return False

    def _get_operating_unit_job_ids(self, operating_unit):
        """Returns hr.job records that belong to the specified operating unit:
        1. Defined positions in operating.unit.job.position
        2. Positions occupied by active employees in this operating unit
        3. Positions belonging to departments linked to this operating unit
        """
        if not operating_unit:
            return self.env['hr.job'].sudo().browse()

        ou_id = operating_unit.id if hasattr(operating_unit, 'id') else operating_unit
        job_ids = set()

        # 1. Planned positions in operating.unit.job.position
        ou_jobs = self.env['operating.unit.job.position'].sudo().search([
            ('operating_unit_id', '=', ou_id),
            ('active', '=', True)
        ])
        job_ids.update(ou_jobs.mapped('job_position_id').filtered(lambda j: j.active).ids)

        # 2. Positions of active employees in this operating unit
        emp_jobs = self.env['hr.employee'].sudo().search([
            '|',
            ('default_operating_unit_id', '=', ou_id),
            ('operating_unit_ids', 'in', ou_id),
            ('active', '=', True),
            ('job_position', '!=', False)
        ]).mapped('job_position').filtered(lambda j: j.active).ids
        job_ids.update(emp_jobs)

        # 3. Positions whose department is linked to this operating unit
        dept_jobs = self.env['hr.job'].sudo().search([
            ('department_id.operating_unit_id', '=', ou_id),
            ('active', '=', True)
        ]).ids
        job_ids.update(dept_jobs)

        # 4. Positions belonging to the department assigned to this operating unit
        ou_rec = self.env['operating.unit'].sudo().browse(ou_id) if isinstance(ou_id, int) else operating_unit
        if hasattr(ou_rec, 'department') and ou_rec.department:
            dept_val = ou_rec.department
            dept_id = dept_val.id if hasattr(dept_val, 'id') else (dept_val if isinstance(dept_val, int) else False)
            if dept_id:
                more_jobs = self.env['hr.job'].sudo().search([
                    ('department_id', '=', dept_id),
                    ('active', '=', True)
                ]).ids
                job_ids.update(more_jobs)

        if job_ids:
            return self.env['hr.job'].sudo().browse(list(job_ids))
        return self.env['hr.job'].sudo().browse()

    def _get_acting_target_grade(self, job_position):
        if not job_position:
            return False
        if job_position.grade:
            return job_position.grade
        work_unit = self._get_requester_work_unit()
        if work_unit:
            ou_job = self.env['operating.unit.job.position'].sudo().search([
                ('operating_unit_id', '=', work_unit.id),
                ('job_position_id', '=', job_position.id),
                ('active', '=', True),
            ], limit=1)
            if ou_job and ou_job.job_grade_id:
                return ou_job.job_grade_id
        # Check any operating.unit.job.position bank-wide
        ou_job_any = self.env['operating.unit.job.position'].sudo().search([
            ('job_position_id', '=', job_position.id),
            ('active', '=', True),
            ('job_grade_id', '!=', False),
        ], limit=1)
        if ou_job_any and ou_job_any.job_grade_id:
            return ou_job_any.job_grade_id
        # Check active employee holding this job position
        emp_holder = self.env['hr.employee'].sudo().search([
            ('job_id', '=', job_position.id),
            ('active', '=', True),
            ('job_grade', '!=', False),
        ], limit=1)
        if emp_holder and emp_holder.job_grade:
            return emp_holder.job_grade
        return False

    def _get_eligible_acting_grade_ids(self, target_grade):
        if not target_grade:
            return []
        all_grades = self.env['employee.grade'].sudo().search([])
        return [
            g.id for g in all_grades
            if hasattr(g, 'is_eligible_acting_grade') and g.is_eligible_acting_grade(target_grade)
        ]

    @api.depends('employee_id')
    def _compute_acting_allowed_job_ids(self):
        for rec in self:
            jobs = self.env['hr.job'].sudo().search([('active', '=', True)])
            rec.acting_allowed_job_ids = [(6, 0, jobs.ids)]

    @api.depends('acting_vacant_position_id', 'replaced_employee_id', 'letter_name')
    def _compute_suggested_allowed_employee_ids(self):
        for rec in self:
            if rec.letter_name != 'Acting Request' or not rec.acting_vacant_position_id:
                rec.suggested_allowed_employee_ids = [(6, 0, [])]
                continue

            target_grade = rec._get_acting_target_grade(rec.acting_vacant_position_id)
            if not target_grade:
                rec.suggested_allowed_employee_ids = [(6, 0, [])]
                continue

            eligible_grade_ids = rec._get_eligible_acting_grade_ids(target_grade)
            if not eligible_grade_ids:
                rec.suggested_allowed_employee_ids = [(6, 0, [])]
                continue

            domain = [
                ('active', '=', True),
                ('job_grade', 'in', eligible_grade_ids),
            ]
            if rec.replaced_employee_id:
                domain.append(('id', '!=', rec.replaced_employee_id.id))

            # Filter to employees readable by the current user so ir.rule never triggers AccessError
            allowed_emps = rec.env['hr.employee'].search(domain)
            rec.suggested_allowed_employee_ids = [(6, 0, allowed_emps.ids)]

    @api.constrains('suggested_employee_id', 'acting_vacant_position_id', 'letter_name')
    def _check_acting_grade_sequence(self):
        for rec in self:
            if rec.letter_name == 'Acting Request' and rec.suggested_employee_id and rec.acting_vacant_position_id:
                target_grade = rec._get_acting_target_grade(rec.acting_vacant_position_id)
                emp = rec.suggested_employee_id
                emp_grade = emp.job_grade
                if target_grade and emp_grade and hasattr(emp_grade, 'is_eligible_acting_grade'):
                    if not emp_grade.is_eligible_acting_grade(target_grade):
                        pos_name = rec.acting_vacant_position_id.display_name or rec.acting_vacant_position_id.name
                        raise ValidationError(
                            emp_grade.format_acting_sequence_message(target_grade, emp.name, pos_name)
                        )

    def _sync_sr_type_from_letter_name_vals(self, vals):
        letter_name = vals.get('letter_name') or (self.letter_name if self else False)
        sr_category = vals.get('sr_category') or (self.sr_category if self else False)
        if letter_name and sr_category == 'Self Service Letter':
            sr_type_model = self.env['service.request.type']
            domain = []
            if 'name' in sr_type_model._fields:
                domain.append(('name', '=', letter_name))
            if 'sr_type' in sr_type_model._fields:
                domain.append(('sr_type', '=', letter_name))

            search_domain = ['|'] * (len(domain) - 1) + domain if len(domain) > 1 else domain
            sr_type_rec = sr_type_model.search(search_domain, limit=1)
            if not sr_type_rec:
                create_vals = {}
                if 'name' in sr_type_model._fields:
                    create_vals['name'] = letter_name
                if 'sr_type' in sr_type_model._fields:
                    create_vals['sr_type'] = letter_name
                sr_type_rec = sr_type_model.create(create_vals)
            vals['sr_type'] = sr_type_rec.id

    # =========================================================================
    # AUTO-POPULATE FROM LOGGED-IN EMPLOYEE
    # =========================================================================

    def _extract_employee_meta(self, employee):
        """Helper to extract clean metadata from hr.employee"""
        if not employee:
            return {}

        manager = employee.coach_id.sudo() or employee.parent_id.sudo()

        requesting_wu_id = False
        work_unit_name = ''
        if hasattr(employee, 'default_operating_unit_id') and employee.default_operating_unit_id:
            requesting_wu_id = employee.default_operating_unit_id.id
            work_unit_name = employee.default_operating_unit_id.name

        position_id = False
        if hasattr(employee, 'job_id') and employee.job_id:
            position_id = employee.job_id.id

        # Determine Category: Managerial or Non Managerial from Job Position or Grade
        category_name = ''
        if employee.job_id:
            if hasattr(employee.job_id, 'employee_category') and employee.job_id.employee_category:
                cat_val = employee.job_id.employee_category
                category_name = getattr(cat_val, 'name', str(cat_val))
            elif hasattr(employee.job_id, 'is_managerial'):
                category_name = 'Managerial' if employee.job_id.is_managerial else 'Non Managerial'

        if not category_name:
            if employee.grade_id and employee.grade_id.category:
                cat_val = employee.grade_id.category
                category_name = getattr(cat_val, 'name', str(cat_val))
            elif hasattr(employee, 'contract_id') and employee.contract_id and employee.contract_id.employee_category:
                category_name = employee.contract_id.employee_category.name or ''

        grade_id = employee.grade_id.id if employee.grade_id else False

        manager_partner_id = 0
        manager_sudo = manager.sudo() if manager else False
        if manager_sudo and manager_sudo.user_id and manager_sudo.user_id.partner_id:
            manager_partner_id = manager_sudo.user_id.partner_id.id

        # Gender: read employee.gender (selection: male, female, other)
        gender_val = employee.gender or getattr(employee, 'sex', '') or ''
        if gender_val and hasattr(employee._fields.get('gender'), 'selection'):
            gender_val = dict(employee._fields['gender'].selection).get(gender_val, str(gender_val).capitalize())
        elif gender_val:
            gender_val = str(gender_val).capitalize()

        # Email: work_email, private_email, or login user email
        email_val = (
            employee.work_email
            or getattr(employee, 'private_email', False)
            or (employee.user_id.email if employee.user_id else False)
            or (employee.user_id.login if employee.user_id and '@' in employee.user_id.login else '')
            or ''
        )

        # Phone: mobile_phone, personal_phone, work_phone, or phone_num
        phone_val = (
            employee.work_phone
            or employee.mobile_phone
            or getattr(employee, 'personal_phone', False)
            or getattr(employee, 'phone_num', False)
            or ''
        )

        # Support Letter Defaults:
        job_pos_name = (
            (employee.job_id and employee.job_id.name)
            or getattr(employee, 'job_title', False)
            or ''
        )
        hire_date_val = False
        if hasattr(employee, 'get_experience_letter_start_date'):
            try:
                start_str = employee.get_experience_letter_start_date()
                if start_str:
                    hire_date_val = fields.Date.from_string(start_str)
            except Exception:
                hire_date_val = False
        if not hire_date_val:
            if hasattr(employee, 'first_contract_date') and employee.first_contract_date:
                hire_date_val = employee.first_contract_date
            elif hasattr(employee, 'contract_id') and employee.contract_id and employee.contract_id.date_start:
                hire_date_val = employee.contract_id.date_start
            elif employee.create_date:
                hire_date_val = employee.create_date.date()

        salary_val = 0.0
        if hasattr(employee, 'get_experience_letter_salary_info'):
            try:
                salary_info = employee.get_experience_letter_salary_info()
                salary_val = salary_info.get('amount', 0.0)
            except Exception:
                salary_val = 0.0
        if not salary_val and hasattr(employee, 'contract_id') and employee.contract_id:
            salary_val = getattr(employee.contract_id, 'wage', 0.0) or 0.0

        return {
            'employee_id': employee.id,
            'employee_manager': manager.name if manager else '',
            'manager_user_id': manager.user_id.id if manager and manager.user_id else 0,
            'manager_partner_id': manager_partner_id,
            'employee_work_unit': work_unit_name,
            'employee_position': position_id,
            'employee_grade': grade_id,
            'employee_category': category_name,
            'employee_gender': gender_val,
            'employee_mail': email_val,
            'employee_phone': phone_val,
            'job_position': job_pos_name,
            'permanent_emp': True,
            'hire_date': hire_date_val,
            'salary': salary_val,
            'organization_name': 'To Whom It May Concern',
        }

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)

        employee = self.env['hr.employee'].search(
            [('user_id', '=', self.env.uid)], limit=1
        )
        if not employee:
            return res

        meta = self._extract_employee_meta(employee)
        res.update(meta)
        return res

    # =========================================================================
    # CREATE / WRITE
    # =========================================================================

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            vals.pop('suggested_allowed_employee_ids', None)
            vals.pop('acting_allowed_job_ids', None)
            vals['reference'] = _('New')
            emp_id = vals.get('employee_id')
            if not emp_id:
                emp = self.env['hr.employee'].search(
                    [('user_id', '=', self.env.uid)], limit=1
                )
            else:
                emp = self.env['hr.employee'].browse(emp_id)

            if emp:
                meta = self._extract_employee_meta(emp)
                for k, v in meta.items():
                    vals.setdefault(k, v)

            self._sync_sr_type_from_letter_name_vals(vals)
        return super().create(vals_list)

    def write(self, vals):
        if 'suggested_allowed_employee_ids' in vals or 'acting_allowed_job_ids' in vals:
            vals = dict(vals)
            vals.pop('suggested_allowed_employee_ids', None)
            vals.pop('acting_allowed_job_ids', None)
        for record in self:
            record._sync_sr_type_from_letter_name_vals(vals)
        res = super().write(vals)
        if ('acting_end_date' in vals or 'acting_duration' in vals or 'expecting_date' in vals) and not self.env.context.get('syncing_end_date'):
            for rec in self:
                if rec.supplementary_role_id and rec.supplementary_role_id.end_date != rec.acting_end_date:
                    rec.supplementary_role_id.sudo().with_context(syncing_end_date=True).write({'end_date': rec.acting_end_date})
        return res

    # =========================================================================
    # SEQUENCE HELPER
    # =========================================================================

    def _assign_reference_if_new(self):
        if self.reference == _('New'):
            next_ref = (
                self.env['ir.sequence'].next_by_code('employee.service.request')
                or _('New')
            )
            self.sudo().write({'reference': next_ref})

    # =========================================================================
    # VALIDATION HELPERS
    # =========================================================================

    def _check_guarantee_fields(self):
        required = {
            'name_of_the_external_person': 'Name of the external Person',
            'name_of_the_organization':    'Name of the Organization',
            'organization_address':        'Organization Address',
        }
        missing = [label for field, label in required.items() if not getattr(self, field)]

        email = self.organization_email_address
        pobox_val = self.pobox

        if not email and not pobox_val:
            raise ValidationError(
                _("Either Organization Email Address or P.O. Box must be provided.")
            )

        if missing:
            raise ValidationError(
                _('The following Guarantee Information fields are required:\n• ')
                + '\n• '.join(missing)
            )

    def _validate_phone(self, phone):
        cleaned = phone.replace(' ', '').replace('-', '')
        if not re.match(r'^\+?[0-9]{7,15}$', cleaned):
            raise ValidationError(
                'Phone Number is invalid.\n'
                'Accepted formats: +251XXXXXXXXX, 09XXXXXXXX, or any 7-15 digit number.'
            )

    def _validate_email(self, email):
        if not re.match(r'^[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-]{2,}$', email.strip()):
            raise ValidationError(
                'Organization Email Address is invalid.\n'
                'Example: contact@organization.com'
            )

    # =========================================================================
    # FETCH
    # =========================================================================

    def action_fetch_employee_data(self):
        """Fetch/reload the service request form and refresh employee data"""
        self.ensure_one()

        employee = self.employee_id or self.env['hr.employee'].search(
            [('user_id', '=', self.env.uid)], limit=1
        )

        if not employee:
            raise UserError(_('No employee record found for the current user.'))

        meta = self._extract_employee_meta(employee)
        # Update the record with refreshed employee data
        self.write(meta)

        # Return toast notification with form reload
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Data Refreshed'),
                'message': _('Employee profile details have been refreshed successfully.'),
                'type': 'info',
                'sticky': False,
                'next': {
                    'name': _('Service Request'),
                    'type': 'ir.actions.act_window',
                    'res_model': 'employee.service.request',
                    'view_mode': 'form',
                    'views': [(False, 'form')],
                    'res_id': self.id,
                    'target': 'current',
                    'context': self.env.context,
                }
            }
        }

    # =========================================================================
    # NOTIFY
    # =========================================================================

    def notify(self):
        self.ensure_one()

        # ----- Step 1: Input/Limit Validation --------------------------------
        if self.sr_category == "Self Service Letter":
            if self.letter_name == "Guarantee Letter":
                self._check_guarantee_fields()
                if self.phone_number:
                    self._validate_phone(self.phone_number)
                if self.organization_email_address:
                    self._validate_email(self.organization_email_address)

                # Guarantee Letter validation rules from extension
                active_guarantees_count = self.env['guarentees.details'].sudo().search_count([
                    ('employee_id', '=', self.employee_id.id),
                    ('type', '=', 'external'),
                    ('state', '=', 'active'),
                ])
                if active_guarantees_count >= 3:
                    raise ValidationError(
                        _("You cannot submit a Guarantee Letter request because you already have more than 3 active external guarantees.")
                    )

                request_count = self.env['employee.service.request'].search_count([
                    ('id', '!=', self.id),
                    ('employee_id', '=', self.employee_id.id),
                    ('letter_name', '=', 'Guarantee Letter'),
                    ('status', '!=', 'rejected'),
                ])
                if request_count >= 3:
                    raise ValidationError(
                        _("You cannot submit a Guarantee Letter request because you already have more than 3 guarantee requests.")
                    )
                if not self.sr_comments:
                    raise ValidationError(_("Please provide the Request Details."))

            elif self.letter_name == "Support Letter":
                if not self.organization_name:
                    raise ValidationError('Please fill in the Organization Name.')
                if not self.sr_comments:
                    raise ValidationError(_("Please provide the Request Details."))

            elif self.letter_name == "Acting Request":
                req_emp = self.employee_id or self.env['hr.employee'].sudo().search([('user_id', '=', self.env.uid)], limit=1)
                if not self._is_workunit_manager(employee=req_emp):
                    raise ValidationError(_(
                        "Access Restricted: Acting Requests can only be initiated by a Work Unit Manager."
                    ))
                if not self.acting_vacant_position_id:
                    raise ValidationError(_("Please select the Vacant Position (Acting)."))
                if not self.replaced_employee_id:
                    raise ValidationError(_("Please select the Replaced Employee (Current Position Holder)."))
                if not self.replaced_reason:
                    raise ValidationError(_("Please specify the Reason for Change for the Replaced Employee."))
                if self.replaced_reason == 'other' and not self.replaced_reason_other:
                    raise ValidationError(_("Please specify the reason for change in 'Specify Reason'."))
                if not self.suggested_employee_id:
                    raise ValidationError(_("Please select the Suggested Employee for the Acting assignment."))
                if self.replaced_employee_id and self.suggested_employee_id and self.replaced_employee_id.id == self.suggested_employee_id.id:
                    raise ValidationError(_("The Suggested Employee (Acting) cannot be the same person as the Replaced Employee."))
                self._check_acting_suggested_not_already_active()

                target_grade = self._get_acting_target_grade(self.acting_vacant_position_id)
                emp = self.suggested_employee_id
                if target_grade and emp and emp.job_grade and hasattr(emp.job_grade, 'is_eligible_acting_grade'):
                    if not emp.job_grade.is_eligible_acting_grade(target_grade):
                        pos_name = self.acting_vacant_position_id.display_name or self.acting_vacant_position_id.name
                        raise ValidationError(
                            emp.job_grade.format_acting_sequence_message(target_grade, emp.name, pos_name)
                        )

                # Request Details is optional for Acting Request
                if self.acting_request_details and not self.sr_comments:
                    self.sr_comments = self.acting_request_details
                elif not self.sr_comments:
                    self.sr_comments = 'Acting Request'

                if not self.acting_end_date:
                    raise ValidationError(_("Please specify the End Date for the Acting Request."))
                start_date = self.expecting_date or fields.Date.today()
                if self.acting_end_date < start_date:
                    raise ValidationError(_("End Date cannot be earlier than Application Date."))
                max_date = start_date + relativedelta(months=6)
                if self.acting_end_date > max_date:
                    raise ValidationError(_(
                        "Acting duration cannot exceed a maximum of 6 months.\n"
                        "Maximum allowable End Date is %s."
                    ) % max_date)

        # ----- Step 2: Stamp reference number --------------------------------
        self._assign_reference_if_new()

        # ----- Step 3: Resolve metadata values for the notification ---------
        rec = self.sudo().browse(self.id)

        sr_type_label = ''
        if rec.sr_type:
            sr_type_label = (
                getattr(rec.sr_type, 'sr_type', None)
                or getattr(rec.sr_type, 'name',    None)
                or rec.sr_type.display_name
                or ''
            )

        requestor_name = rec.employee_id.name if rec.employee_id else ''
        if not requestor_name:
            live_emp = self.env['hr.employee'].search(
                [('user_id', '=', self.env.uid)], limit=1
            )
            requestor_name = live_emp.name if live_emp else ''

        employee_name = rec.employee_id.name if rec.employee_id else requestor_name

        # ----- Step 4: Resolve Recipient Partner IDs (Manager + HR Team) -----
        partner_ids = set()

        # 1. Fetch Requestor's Direct Line Manager Partner ID
        manager_partner_id = rec.manager_partner_id
        if not manager_partner_id:
            live_emp = self.env['hr.employee'].sudo().search(
                [('user_id', '=', self.env.uid)], limit=1
            )
            coach = live_emp.coach_id.sudo() or live_emp.parent_id.sudo()
            if live_emp and coach and coach.user_id:
                p = coach.user_id.partner_id
                manager_partner_id = p.id if p else 0

        if manager_partner_id:
            partner_ids.add(manager_partner_id)

        # 2. Fetch Targeted HR Users:
        # A. Include all users in Service Request & HR management/officer roles
        hr_group_xmlids = [
            'hr_employee_custom.group_service_request_manager',
            'hr_employee_custom.group_service_request_officer',
            'hr.group_hr_manager',
            'hr.group_hr_user',
        ]
        for g_xmlid in hr_group_xmlids:
            try:
                grp = self.env.ref(g_xmlid, raise_if_not_found=False)
                if grp:
                    grp_users = getattr(grp, 'all_user_ids', None) or getattr(grp, 'user_ids', None)
                    if grp_users:
                        for u in grp_users:
                            if u.active and u.partner_id:
                                partner_ids.add(u.partner_id.id)
            except Exception as grp_err:
                _logger.warning("Error resolving group %s: %s", g_xmlid, grp_err)

        # B. Find Melesse Leykun Birhanu dynamically and include all active reporting officers (POMD Directorate)
        try:
            melesse = self.env['hr.employee'].sudo().search([
                ('name', 'ilike', 'Melesse Leykun Birhanu')
            ], limit=1)
            melesse_id = melesse.id if melesse else 4342

            user_query = """
                SELECT DISTINCT rp.id 
                FROM hr_employee emp
                INNER JOIN res_users ru ON emp.user_id = ru.id
                INNER JOIN res_partner rp ON ru.partner_id = rp.id
                WHERE emp.active = true
                  AND ru.active = true
                  AND (emp.coach_id = %s OR emp.parent_id = %s OR emp.id = %s)
            """
            self.env.cr.execute(user_query, (melesse_id, melesse_id, melesse_id))
            for row in self.env.cr.fetchall():
                if row[0]:
                    partner_ids.add(row[0])
        except Exception as sql_err:
            _logger.error("Error running user routing query logic loop: %s", sql_err)

        # Exclude the submitter themselves so they don't receive an alert for their own action
        current_partner_id = self.env.user.partner_id.id if self.env.user.partner_id else 0
        partner_ids.discard(current_partner_id)
        partner_ids = list(partner_ids)

        _logger.info(
            "SR notify() id=%s ref=%s resolved_recipients=%s",
            self.id, rec.reference, partner_ids
        )

        # ----- Step 5: Dispatch notifications (Discuss DM + Toast) ---
        if partner_ids:
            for pid in partner_ids:
                try:
                    self.sudo()._discuss_channel_msg(
                        pid,
                        rec.reference,
                        sr_type_label,
                        requestor_name,
                        employee_name,
                    )
                except Exception as d_err:
                    _logger.warning("Failed to send discuss message to partner %s: %s", pid, d_err)

                try:
                    target_partner = self.env['res.partner'].sudo().browse(pid)
                    self.env['bus.bus'].sudo()._sendone(target_partner, 'simple_notification', {
                        'title': _('New Service Request (%s)') % (rec.reference or ''),
                        'message': _('A new %s has been submitted by %s.') % (sr_type_label or _('Service Request'), employee_name),
                        'type': 'info',
                        'sticky': False,
                    })
                except Exception as b_err:
                    _logger.warning("Failed to send bus toast to partner %s: %s", pid, b_err)
        else:
            _logger.warning(
                "SR notify() id=%s: No valid partner profiles resolved. Notification skipped.",
                self.id,
            )

        # ----- Step 6: Create or update Guarantees Details (for Guarantee Letters) -----
        if self.letter_name == 'Guarantee Letter' and self.sr_category == 'Self Service Letter':
            try:
                existing_guarantee = self.env['guarentees.details'].sudo().search([
                    ('service_request_id', '=', self.id)
                ], limit=1)

                vals = {
                    'employee_id': self.employee_id.id,
                    'ref_num': self.ref_num or self.reference,
                    'type_guarantee': self.type_guarantee,
                    'effective_date': self.effective_date,
                    'name_of_staff': self.employee_id.id,
                    'external_person_name': self.name_of_the_external_person,
                    'guarantee_amount': self.guarantee_amount,
                    'name_of_institution': self.name_of_the_organization,
                    'type': 'internal' if self.type_guarantee == 'in' else 'external',
                    'state': 'active',
                    'service_request_id': self.id,
                }

                if existing_guarantee:
                    existing_guarantee.sudo().write(vals)
                else:
                    self.env['guarentees.details'].sudo().create(vals)
            except Exception as e:
                _logger.error(
                    "SR notify() id=%s: failed to populate guarantees details: %s",
                    self.id, e
                )

        # ----- Step 6b: Create or update Supplementary Role (for Acting Requests) -----
        if self.letter_name == 'Acting Request':
            try:
                supp_role_model = self.env['supplementary.role']
                existing_supp = False
                if self.supplementary_role_id:
                    existing_supp = self.supplementary_role_id
                elif 'service_request_id' in supp_role_model._fields:
                    existing_supp = supp_role_model.sudo().search([
                        '|', ('service_request_id', '=', self.id), ('sr_ref', '=', self.reference)
                    ], limit=1)
                else:
                    existing_supp = supp_role_model.sudo().search([
                        ('sr_ref', '=', self.reference)
                    ], limit=1)

                reason_dict = dict(self._fields['replaced_reason'].selection or [])
                reason_label = reason_dict.get(self.replaced_reason, self.replaced_reason or '')
                if self.replaced_reason == 'other' and self.replaced_reason_other:
                    reason_label = f"{reason_label} ({self.replaced_reason_other})"

                if self.acting_request_details:
                    acting_reason_text = f"{reason_label}: {self.acting_request_details}" if reason_label else self.acting_request_details
                else:
                    acting_reason_text = reason_label

                req_ou = self._get_requester_work_unit() or (self.employee_id.default_operating_unit_id if self.employee_id else False)
                acting_ou_name = (
                    self.acting_vacant_position_id.department_id.operating_unit_id.name
                    if self.acting_vacant_position_id and self.acting_vacant_position_id.department_id and self.acting_vacant_position_id.department_id.operating_unit_id
                    else (req_ou.name if req_ou else False)
                )

                target_grade = self._get_acting_target_grade(self.acting_vacant_position_id) if self.acting_vacant_position_id else False
                target_grade_base = float(target_grade.base_salary or 0.0) if target_grade else 0.0
                if not target_grade_base and self.replaced_salary:
                    target_grade_base = float(self.replaced_salary)

                supp_vals = {
                    'sr_ref': self.reference,
                    'requesting_operating_unit': req_ou.id if req_ou else False,
                    'acting_employee': self.suggested_employee_id.id if self.suggested_employee_id else False,
                    'employee_name': self.suggested_employee_id.id if self.suggested_employee_id else False,
                    'employee_id': self.suggested_employee_id.identification_id if (self.suggested_employee_id and hasattr(self.suggested_employee_id, 'identification_id')) else str(self.suggested_employee_id.id),
                    'acting_position': self.acting_vacant_position_id.id if self.acting_vacant_position_id else False,
                    'acting_job_position': (self.suggested_position_id.id if self.suggested_position_id else (self.acting_vacant_position_id.id if self.acting_vacant_position_id else False)),
                    'current_job_position': self.suggested_employee_id.job_position.id if self.suggested_employee_id and self.suggested_employee_id.job_position else False,
                    'current_work_unit': self.suggested_employee_id.default_operating_unit_id.id if self.suggested_employee_id and self.suggested_employee_id.default_operating_unit_id else False,
                    'acting_work_unit': acting_ou_name,
                    'acting_reason': acting_reason_text,
                    'start_date': self.expecting_date or fields.Date.today(),
                    'duration': self.acting_duration or 0,
                    'end_date': self.acting_end_date,
                    'assumed_grade_id': target_grade.id if target_grade else False,
                    'assumed_grade_base_salary': target_grade_base,
                    'acting_basic': target_grade_base,
                    'existing_basic': self.suggested_salary or 0.0,
                    'base_salary': self.suggested_salary or 0.0,
                    'state': 'submitted',
                    'status': 'submitted',
                }
                if 'service_request_id' in supp_role_model._fields:
                    supp_vals['service_request_id'] = self.id
                if self.suggested_employee_id and self.suggested_employee_id.job_grade:
                    supp_vals['job_grade'] = self.suggested_employee_id.job_grade.id
                    supp_vals['job_grade1'] = self.suggested_employee_id.job_grade.id
                if self.suggested_employee_id and self.suggested_employee_id.job_position and hasattr(self.suggested_employee_id.job_position, 'employee_category'):
                    supp_vals['job_category'] = self.suggested_employee_id.job_position.employee_category
                vacant_pos = self.acting_vacant_position_id or self.suggested_position_id
                if vacant_pos:
                    v_cat = getattr(vacant_pos, 'employee_category', False)
                    if not v_cat and getattr(vacant_pos, 'name', False):
                        if any(k in vacant_pos.name.lower() for k in ('manager', 'director', 'chief', 'head', 'vice president', 'president')):
                            v_cat = 'Managerial'
                    if v_cat:
                        supp_vals['job_category1'] = v_cat

                if existing_supp:
                    existing_supp.sudo().write(supp_vals)
                    supp_record = existing_supp
                else:
                    supp_record = supp_role_model.sudo().create(supp_vals)

                self.sudo().write({'supplementary_role_id': supp_record.id})
                _logger.info("SR notify() id=%s: Supplementary Role %s (id=%s) created/updated in submitted state.", self.id, supp_record.reference, supp_record.id)
            except Exception as e:
                _logger.error("SR notify() id=%s: failed to populate supplementary role: %s", self.id, e)

        # ----- Step 7: Mark submitted and return success toast notification ---
        self.write({'status': 'submitted'})

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Submitted Successfully'),
                'message': _('Service Request %s has been submitted and notifications sent.') % rec.reference,
                'type': 'success',
                'sticky': False,
                'next': {
                    'name':      _('Service Request'),
                    'type':      'ir.actions.act_window',
                    'res_model': 'employee.service.request',
                    'view_mode': 'form',
                    'views':     [(False, 'form')],
                    'res_id':    self.id,
                    'target':    'current',
                    'context':   self.env.context,
                }
            }
        }

    # =========================================================================
    # MAIL HELPER
    # =========================================================================

    def _discuss_channel_msg(self, partner_id, ref, sr_type, requestor_name, employee_name):
        """Open (or create) a DM channel with partner_id and post the notification using Odoo 19 discuss.channel."""
        if not partner_id:
            return

        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
        sr_url = f"{base_url.rstrip('/')}/web#id={self.id}&model=employee.service.request&view_type=form" if base_url else f"/web#id={self.id}&model=employee.service.request&view_type=form"
        body = Markup(
            f"<p>Dear Colleague,</p>"
            f"<p>A new Service Request has been raised with the following details:</p>"
            f"<ul>"
            f"<li><b>Reference No:</b> {escape(str(ref or ''))}</li>"
            f"<li><b>Service Request Type:</b> {escape(str(sr_type or ''))}</li>"
            f"<li><b>Requestor Name:</b> {escape(str(requestor_name or ''))}</li>"
            f"</ul>"
            f"<div style='margin-top: 10px; margin-bottom: 12px;'>"
            f"<a href='{sr_url}' target='_blank' style='display: inline-block; padding: 8px 16px; background-color: #541718; color: #ffffff !important; text-decoration: none; border-radius: 4px; font-weight: bold; font-size: 13px;'>"
            f"👉 Open Service Request ({escape(str(ref or ''))})"
            f"</a>"
            f"</div>"
            f"<p>Kindly review and process.</p>"
        )

        try:
            channel = self.env['discuss.channel'].sudo()._get_or_create_chat(partners_to=[partner_id])
            channel.message_post(
                body=body,
                message_type='comment',
                subtype_xmlid='mail.mt_comment',
            )
            _logger.info(
                "SR notify() id=%s: message posted to partner_id=%s discuss channel",
                self.id, partner_id
            )
        except Exception as exc:
            _logger.error(
                "SR notify() id=%s: failed to post to partner_id=%s: %s",
                self.id, partner_id, exc,
            )

    # =========================================================================
    # ACTION BUTTONS
    # =========================================================================

    def action_accept(self):
        for record in self:
            if record.status != "submitted":
                raise UserError(
                    _("Only submitted requests can be accepted into progress.")
                )
            record.write({"status": "in_progress"})
            if record.supplementary_role_id and record.supplementary_role_id.state == 'submitted':
                record.supplementary_role_id.sudo().write({'state': 'under_review'})

            # Notify requestor that request has been accepted and is now in progress
            emp = record.employee_id.sudo() if record.employee_id else False
            if emp and emp.user_id and emp.user_id.partner_id:
                requestor_partner_id = emp.user_id.partner_id.id
                sr_type_label = ""
                if record.sr_type:
                    sr_type_label = (
                        getattr(record.sr_type, "sr_type", None)
                        or getattr(record.sr_type, "name", None)
                        or record.sr_type.display_name
                        or ""
                    )
                base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
                sr_url = f"{base_url.rstrip('/')}/web#id={record.id}&model=employee.service.request&view_type=form" if base_url else f"/web#id={record.id}&model=employee.service.request&view_type=form"
                body = Markup(
                    f"<p>Dear <b>{escape(emp.name or '')}</b>,</p>"
                    f"<p>Your Service Request <b>{escape(record.reference or '')}</b> ({escape(sr_type_label or '')}) has been <b>Accepted</b> and is currently <b>In Progress</b> with the HR Team.</p>"
                    f"<div style='margin-top: 10px; margin-bottom: 12px;'>"
                    f"<a href='{sr_url}' target='_blank' style='display: inline-block; padding: 8px 16px; background-color: #541718; color: #ffffff !important; text-decoration: none; border-radius: 4px; font-weight: bold; font-size: 13px;'>"
                    f"👉 View Service Request"
                    f"</a>"
                    f"</div>"
                    f"<p>Best regards,<br/>HR Team</p>"
                )
                try:
                    channel = self.env["discuss.channel"].sudo()._get_or_create_chat(partners_to=[requestor_partner_id])
                    channel.message_post(
                        body=body,
                        message_type="comment",
                        subtype_xmlid="mail.mt_comment",
                    )
                except Exception as e:
                    _logger.warning("Failed to send accept notification: %s", e)
                try:
                    emp_partner = emp.user_id.partner_id
                    self.env['bus.bus'].sudo()._sendone(emp_partner, 'simple_notification', {
                        'title': _('Service Request Accepted'),
                        'message': _('Your Service Request %s has been Accepted and is currently In Progress.') % record.reference,
                        'type': 'info',
                        'sticky': False,
                    })
                except Exception as be:
                    _logger.warning("Failed to send accept bus toast: %s", be)

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Request Accepted'),
                'message': _('Service Request %s is now In Progress.') % self.reference,
                'type': 'success',
                'sticky': False,
                'next': {
                    'name': _('Service Request'),
                    'type': 'ir.actions.act_window',
                    'res_model': 'employee.service.request',
                    'view_mode': 'form',
                    'views': [(False, 'form')],
                    'res_id': self.id,
                    'target': 'current',
                    'context': self.env.context,
                }
            }
        }

    def action_complete(self):
        for record in self:
            if record.status != "in_progress":
                raise UserError(
                    _("Only requests currently 'In Progress' can be marked as completed.")
                )
            if record.letter_name == 'Guarantee Letter':
                return {
                    'name': _('Complete Guarantee Letter Request'),
                    'type': 'ir.actions.act_window',
                    'res_model': 'service.request.completion.wizard',
                    'view_mode': 'form',
                    'views': [(False, 'form')],
                    'target': 'new',
                    'context': {'default_request_id': record.id},
                }

            # Normal completion flow for non-Guarantee Letters
            record.write({"status": "completed"})
            emp = record.employee_id.sudo() if record.employee_id else False
            if (
                emp
                and emp.user_id
                and emp.user_id.partner_id
            ):
                requestor_partner_id = emp.user_id.partner_id.id
                sr_type_label = ""
                if record.sr_type:
                    sr_type_label = (
                        getattr(record.sr_type, "sr_type", None)
                        or getattr(record.sr_type, "name", None)
                        or record.sr_type.display_name
                        or ""
                    )
                base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
                sr_url = f"{base_url.rstrip('/')}/web#id={record.id}&model=employee.service.request&view_type=form" if base_url else f"/web#id={record.id}&model=employee.service.request&view_type=form"
                body = Markup(
                    f"<p>Dear <b>{escape(emp.name or '')}</b>,</p>"
                    f"<p>Your Service Request <b>{escape(record.reference or '')}</b> ({escape(sr_type_label or '')}) has been successfully <b>Completed</b> by the HR Team.</p>"
                    f"<div style='margin-top: 10px; margin-bottom: 12px;'>"
                    f"<a href='{sr_url}' target='_blank' style='display: inline-block; padding: 8px 16px; background-color: #541718; color: #ffffff !important; text-decoration: none; border-radius: 4px; font-weight: bold; font-size: 13px;'>"
                    f"👉 View Service Request"
                    f"</a>"
                    f"</div>"
                    f"<p>Best regards,<br/>HR Team</p>"
                )
                try:
                    channel = self.env["discuss.channel"].sudo()._get_or_create_chat(partners_to=[requestor_partner_id])
                    channel.message_post(
                        body=body,
                        message_type="comment",
                        subtype_xmlid="mail.mt_comment",
                    )
                except Exception:
                    pass
                try:
                    emp_partner = emp.user_id.partner_id
                    self.env['bus.bus'].sudo()._sendone(emp_partner, 'simple_notification', {
                        'title': _('Service Request Completed'),
                        'message': _('Your Service Request %s has been successfully Completed by HR.') % record.reference,
                        'type': 'success',
                        'sticky': False,
                    })
                except Exception as be:
                    _logger.warning("Failed to send completion bus toast: %s", be)

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Completed Successfully'),
                'message': _('Service Request %s has been marked as Completed.') % self.reference,
                'type': 'success',
                'sticky': False,
                'next': {
                    'name': _('Service Request'),
                    'type': 'ir.actions.act_window',
                    'res_model': 'employee.service.request',
                    'view_mode': 'form',
                    'views': [(False, 'form')],
                    'res_id': self.id,
                    'target': 'current',
                    'context': self.env.context,
                }
            }
        }

    def action_reject_wizard(self):
        self.ensure_one()
        if self.status not in ["submitted", "in_progress"]:
            raise UserError(
                _("You can only reject requests that are submitted or in progress.")
            )
        return {
            "name": _("Reason for Rejection"),
            "type": "ir.actions.act_window",
            "res_model": "service.request.rejection.wizard",
            "view_mode": "form",
            "views": [(False, "form")],
            "target": "new",
            "context": {"default_request_id": self.id},
        }

    # =========================================================================
    # SUPPORT LETTER COMPUTATION & REPORT HELPERS
    # =========================================================================

    @api.onchange('include_salary', 'employee_id')
    def _onchange_include_salary(self):
        if self.include_salary and self.employee_id:
            if hasattr(self.employee_id, 'get_experience_letter_salary_info'):
                info = self.employee_id.get_experience_letter_salary_info()
                self.salary = info.get('amount', 0.0)
            elif hasattr(self.employee_id, 'contract_id') and self.employee_id.contract_id:
                self.salary = getattr(self.employee_id.contract_id, 'wage', 0.0) or 0.0
            if hasattr(self, '_compute_support_salary_words'):
                self._compute_support_salary_words()
        elif not self.include_salary:
            self.salary = 0.0
            self.salary_in_words = ""

    @api.depends('salary', 'letter_language')
    def _compute_support_salary_words(self):
        for rec in self:
            if rec.salary:
                if rec.letter_language == 'am':
                    rec.salary_in_words = rec._amount_to_words_am(rec.salary)
                else:
                    rec.salary_in_words = rec._amount_to_words_title_en(rec.salary)
            else:
                rec.salary_in_words = ''

    def _amount_to_words_title_en(self, amt):
        """Convert a numerical amount to English words in Title Case."""
        ones = ['', 'One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven', 'Eight', 'Nine',
                'Ten', 'Eleven', 'Twelve', 'Thirteen', 'Fourteen', 'Fifteen', 'Sixteen',
                'Seventeen', 'Eighteen', 'Nineteen']
        tens = ['', '', 'Twenty', 'Thirty', 'Forty', 'Fifty', 'Sixty', 'Seventy', 'Eighty', 'Ninety']

        def helper(num):
            if num < 20:
                return ones[num]
            elif num < 100:
                rem = num % 10
                return tens[num // 10] + ('-' + ones[rem] if rem else '')
            elif num < 1000:
                rem = num % 100
                return ones[num // 100] + ' Hundred' + (' ' + helper(rem) if rem else '')
            elif num < 1000000:
                thousands = num // 1000
                rem = num % 1000
                return helper(thousands) + ' Thousand' + (' ' + helper(rem) if rem else '')
            elif num < 1000000000:
                millions = num // 1000000
                rem = num % 1000000
                return helper(millions) + ' Million' + (' ' + helper(rem) if rem else '')
            else:
                billions = num // 1000000000
                rem = num % 1000000000
                return helper(billions) + ' Billion' + (' ' + helper(rem) if rem else '')

        amt = round(float(amt or 0.0), 2)
        int_part = int(amt)
        cents = int(round((amt - int_part) * 100))
        res = helper(int_part).strip() if int_part > 0 else 'Zero'
        if cents > 0:
            res += f' and {cents:02d}/100'
        return res

    def _amount_to_words_am(self, amt):
        """Convert a numerical amount to Amharic words."""
        if not amt:
            return "ዜሮ"
        ones = ['', 'አንድ', 'ሁለት', 'ሦስት', 'አራት', 'አምስት', 'ስድስት', 'ሰባት', 'ስምንት', 'ዘጠኝ',
                'አሥር', 'አሥራ አንድ', 'አሥራ ሁለት', 'አሥራ ሦስት', 'አሥራ አራት', 'አሥራ አምስት', 'አሥራ ስድስት',
                'አሥራ ሰባት', 'አሥራ ስምንት', 'አሥራ ዘጠኝ']
        tens = ['', '', 'ሃያ', 'ሠላሳ', 'አርባ', 'ሃምሳ', 'ስድሳ', 'ሰባ', 'ሰማንያ', 'ዘጠና']

        def helper(num):
            if num == 0:
                return ''
            elif num < 20:
                return ones[num]
            elif num < 100:
                rem = num % 10
                return tens[num // 10] + (' ' + ones[rem] if rem else '')
            elif num < 1000:
                hundreds = num // 100
                rem = num % 100
                h_str = (ones[hundreds] + ' መቶ') if hundreds > 1 else 'አንድ መቶ'
                return h_str + (' ' + helper(rem) if rem else '')
            elif num < 1000000:
                thousands = num // 1000
                rem = num % 1000
                return helper(thousands) + ' ሺህ' + (' ' + helper(rem) if rem else '')
            elif num < 1000000000:
                millions = num // 1000000
                rem = num % 1000000
                return helper(millions) + ' ሚሊዮን' + (' ' + helper(rem) if rem else '')
            else:
                billions = num // 1000000000
                rem = num % 1000000000
                return helper(billions) + ' ቢሊዮን' + (' ' + helper(rem) if rem else '')

        amt = round(float(amt or 0.0), 2)
        int_part = int(amt)
        cents = int(round((amt - int_part) * 100))
        res = helper(int_part).strip() if int_part > 0 else 'ዜሮ'
        if cents > 0:
            res += f' ከ {cents:02d}/100 ሳንቲም'
        return res

    def get_barlow_font_faces(self):
        """Loads Barlow font-face CSS rules for wkhtmltopdf."""
        try:
            from .report_font_utils import get_barlow_font_faces_css
            return get_barlow_font_faces_css()
        except Exception:
            return ""

    def get_support_letter_signatory_name(self):
        """Returns signatory name from authorizer, employee, or default POMD."""
        self.ensure_one()
        if self.authorizer_id and self.authorizer_id.name:
            return self.authorizer_id.name
        if self.employee_id and hasattr(self.employee_id, 'get_experience_letter_signatory_name'):
            return self.employee_id.get_experience_letter_signatory_name()
        return "People Operation Management Directorate"

    def get_support_letter_signatory_title(self):
        """Returns signatory title."""
        self.ensure_one()
        if self.authorizer_id and self.authorizer_id.job_id:
            return self.authorizer_id.job_id.name
        if self.employee_id and hasattr(self.employee_id, 'get_experience_letter_signatory_title'):
            return self.employee_id.get_experience_letter_signatory_title()
        return "People Operation Management Directorate"

    def get_support_letter_signature_data(self):
        """Returns structured dictionary with separate signature & stamp base64 data URIs."""
        self.ensure_one()
        if self.employee_id and hasattr(self.employee_id, 'get_experience_letter_signature_data'):
            data = self.employee_id.get_experience_letter_signature_data()
            if self.authorizer_id and self.authorizer_id.name:
                data['signatory_name'] = self.authorizer_id.name
            if self.authorizer_id and self.authorizer_id.job_id:
                data['signatory_title'] = self.authorizer_id.job_id.name
            return data
        if hasattr(self, 'get_letter_signature_data'):
            return self.get_letter_signature_data(doc_type='all')
        return {
            'has_split': False,
            'signature_b64': '',
            'stamp_b64': '',
            'stamp_position': 'right',
            'legacy_b64': self.get_support_letter_signature_stamp(),
            'signatory_name': self.get_support_letter_signatory_name(),
            'signatory_title': self.get_support_letter_signatory_title(),
            'signatory_company': 'Bunna Bank S.C.',
        }

    def get_support_letter_signature_stamp(self):
        """Returns authorized signature and stamp base64 data URI."""
        self.ensure_one()
        if self.employee_id and hasattr(self.employee_id, 'get_experience_letter_signature_stamp'):
            return self.employee_id.get_experience_letter_signature_stamp()
        return ""

    def get_support_letter_salutation(self):
        """Returns salutation (Mr. / Ms. or አቶ / ወ/ሮ / ወ/ሪት)."""
        self.ensure_one()
        is_am = self.letter_language == 'am'
        gen = (self.employee_gender or '').lower()
        if 'female' in gen or 'f' == gen:
            return 'ወ/ሮ / ወ/ሪት' if is_am else 'Ms.'
        return 'አቶ' if is_am else 'Mr.'

    def get_support_letter_pronouns(self):
        """Returns third-person pronouns for English support letter."""
        self.ensure_one()
        if self.employee_id and hasattr(self.employee_id, 'get_experience_letter_pronouns'):
            return self.employee_id.get_experience_letter_pronouns()
        gen = (self.employee_gender or '').lower()
        is_female = 'female' in gen or 'f' == gen
        return {
            'subj': 'She' if is_female else 'He',
            'subj_lower': 'she' if is_female else 'he',
            'obj': 'her' if is_female else 'him',
            'poss': 'her' if is_female else 'his',
            'poss_cap': 'Her' if is_female else 'His',
        }

    def get_support_letter_salary_info(self):
        """Returns dictionary of formatted salary figures and words in English and Amharic."""
        self.ensure_one()
        wage = self.salary or 0.0
        fig_str = f"{wage:,.2f}" if wage else "0.00"
        words_en = self._amount_to_words_title_en(wage) if wage else "Zero"
        words_am = self._amount_to_words_am(wage) if wage else "ዜሮ"
        return {
            'amount': wage,
            'figure': fig_str,
            'words': words_en,
            'words_am': words_am,
        }

    def get_support_letter_hire_date_str(self):
        """Returns formatted hire date string."""
        self.ensure_one()
        if self.hire_date:
            if self.letter_language == 'am':
                return self.hire_date.strftime('%Y-%m-%d')
            return self.hire_date.strftime('%B %d, %Y')
        if self.employee_id and hasattr(self.employee_id, 'get_experience_letter_start_date'):
            return self.employee_id.get_experience_letter_start_date()
        today = fields.Date.context_today(self)
        if self.letter_language == 'am':
            return today.strftime('%Y-%m-%d')
        return today.strftime('%B %d, %Y')

    def action_print_support_letter(self):
        """Print the Support Letter QWeb PDF report."""
        self.ensure_one()
        if self.status != 'completed':
            raise UserError(_("You can only print the Support Letter once the request is approved and completed."))
        return self.env.ref('hr_employee_custom.action_report_support_letter').report_action(self)

    def action_view_supplementary_role(self):
        """Navigate to the linked Supplementary Role record."""
        self.ensure_one()
        if not self.supplementary_role_id:
            return
        return {
            'type': 'ir.actions.act_window',
            'name': _('Supplementary Role'),
            'res_model': 'supplementary.role',
            'view_mode': 'form',
            'res_id': self.supplementary_role_id.id,
            'target': 'current',
        }
