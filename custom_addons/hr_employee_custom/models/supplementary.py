import logging
import base64
from datetime import timedelta
from dateutil.relativedelta import relativedelta
from markupsafe import Markup, escape
from odoo import api, models, fields, _
from odoo.exceptions import ValidationError, UserError
from odoo.tools.sql import table_exists

_logger = logging.getLogger(__name__)

class Supplementary_details(models.Model):
    _name = "supplementary.role"
    _description = "Supplementary role"
    _rec_name = "reference"

    def _default_requesting_operating_unit(self):
        user = self.env.user
        if user.employee_id and user.employee_id.default_operating_unit_id:
            return user.employee_id.default_operating_unit_id
        if hasattr(user, 'default_operating_unit_id') and user.default_operating_unit_id:
            return user.default_operating_unit_id
        return False

    reference = fields.Char(string='Reference', required=True, copy=False, readonly=True, default=lambda self: _('New'))
    sr_ref = fields.Char(string="SR Reference", readonly=True)
    service_request_id = fields.Many2one("employee.service.request", string="Service Request", readonly=True, copy=False)
    delegation_id = fields.Many2one("hr.employee.delegation", string="Delegation Request", readonly=True, copy=False, ondelete='set null', index=True)
    allowed_operating_unit_ids = fields.Many2many(
        "operating.unit",
        compute="_compute_allowed_operating_units",
        string="Allowed Operating Units"
    )
    allowed_job_ids = fields.Many2many(
        "hr.job",
        compute="_compute_allowed_job_ids",
        string="Allowed Job Positions"
    )
    requesting_operating_unit = fields.Many2one("operating.unit", string="Requesting operating Unit", default=_default_requesting_operating_unit)
    acting_employee = fields.Many2one("hr.employee", "Acting Employee")
    employee_name = fields.Many2one("hr.employee", "Employee Name")
    employee_id = fields.Char(string="Employee Id")
    acting_basic_per_month = fields.Float("Acting Basic per Month")
    acting_basic = fields.Float("New Basic Salary")
    base_salary = fields.Float("Base Salary")
    step_increment_value = fields.Float("Step Increment Value")
    existing_basic = fields.Float("Existing Basic Salary")
    acting_position = fields.Many2one("hr.job", "Vacant Position")
    current_job_position = fields.Many2one("hr.job", "Current Job Position", readonly=True)
    current_work_unit = fields.Many2one("operating.unit", "Current Work Unit", readonly=True)
    acting_job_position = fields.Many2one("hr.job", "Acting Job Position", readonly=True)
    acting_work_unit = fields.Char("Acting Work Unit", readonly=True)
    acting_reason = fields.Char("Acting Reason")
    basic_difference = fields.Float("Difference in Basic", readonly=True)
    allowance_difference = fields.Float("Difference in Allowances", readonly=True)
    start_date = fields.Date("Start Date")
    duration = fields.Integer(
        string="Duration (Days)",
        default=0,
        help="Inclusive calendar duration of the acting assignment in days.",
    )
    payment_date_start = fields.Date(
        string="Payment Date Start",
        compute="_compute_payment_date_start",
        store=True,
        readonly=True,
        help="Payment start date for acting employee, which begins after 30 days from the acting start date."
    )
    end_date = fields.Date(
        string="End Date",
        compute="_compute_end_date",
        inverse="_inverse_end_date",
        store=True,
        readonly=False,
    )
    status = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Submitted'),
        ('under_review', 'Under Review'),
        ('approved', 'Approved'),
        ('revoked', 'Revoked'),
    ], string="Status", default='draft', compute='_compute_status', store=True)
    def _default_acting_policy(self):
        return self.env['hr.acting.policy'].get_policy(self.env.company)

    first_month = fields.Float('First month', default=lambda self: self._default_acting_policy().acting_first_month_rate)
    second_month = fields.Float('Second Month', default=lambda self: self._default_acting_policy().acting_second_month_rate)
    third_month = fields.Float('Third Month', default=lambda self: self._default_acting_policy().acting_third_month_rate)
    more_than_four = fields.Float('More Than Four', default=lambda self: self._default_acting_policy().acting_fourth_month_rate)
    job_grade = fields.Many2one('employee.grade', string='Current Job Grade', help="Job Grade", readonly=True)
    job_category = fields.Char(string='Current Job Category', readonly=True)
    job_grade1 = fields.Many2one(
        'employee.grade',
        string='Acting Job Grade',
        help="Job Grade (takes current employee grade for supplementary role)",
        compute='_compute_job_grade1',
        store=True,
        readonly=True
    )
    job_category1 = fields.Char(string='Acting Job Category', help="Job Category", readonly=True)
    assumed_grade_id = fields.Many2one(
        'employee.grade',
        string='Assumed Position Grade',
        readonly=True,
        help="Salary grade assigned to the assumed acting/delegated position.",
    )
    assumed_grade_base_salary = fields.Float(
        string='Assumed Grade Base Salary',
        readonly=True,
        help="Base salary defined for the assumed position's grade.",
    )
    next_increment_salary = fields.Float(
        string='Current Grade Next Increment Salary',
        readonly=True,
        help="Next salary increment step within the acting employee's current grade (used when current salary >= assumed grade base salary).",
    )
    applicable_salary_amount = fields.Float(
        string='Applicable Salary for Calculation',
        readonly=True,
        help="Salary benchmark used for allowance calculation (Assumed Grade Base Salary in Scenario 1, or Current Grade Next Increment Salary in Scenario 2).",
    )
    allowance_calculation_scenario = fields.Selection(
        [
            ('assumed_grade_base', 'Scenario 1: Current Salary < Assumed Grade Base Salary'),
            ('current_grade_next_step', 'Scenario 2: Current Salary >= Assumed Grade Base Salary (Next Increment Step)'),
        ],
        string='Allowance Calculation Scenario',
        readonly=True,
    )

    @api.depends('employee_name', 'acting_employee', 'employee_name.job_grade', 'acting_employee.job_grade', 'job_grade')
    def _compute_job_grade1(self):
        for rec in self:
            emp = rec.employee_name or rec.acting_employee
            rec.job_grade1 = rec.job_grade or (emp.job_grade if emp else False) 
    cc_workunits = fields.Many2many("operating.unit", string="CC To:", help="Enter the Workunits to be copied")
    state = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Submitted'),
        ('under_review', 'Under Review'),
        ('approved', 'Approved'),
        ('revoked', 'Revoked'),
    ], string="State", default='draft')
    is_managerial = fields.Boolean(
        string="Is Managerial Position",
        compute="_compute_is_managerial",
        store=True,
        help="Indicates whether the acting/vacant position is Managerial (eligible for acting allowance & benefits)."
    )
    is_step_increment_applicable = fields.Boolean(
        string="Is Step Increment Applicable",
        compute="_compute_benefit_type_flags",
        store=True,
        help="True when the employee's current salary is greater than or equal to the assumed position's grade base salary."
    )
    can_review_or_approve = fields.Boolean(
        string="Can Review or Approve",
        compute="_compute_can_review_or_approve"
    )

    @api.depends('acting_basic', 'existing_basic')
    def _compute_benefit_type_flags(self):
        for rec in self:
            rec.is_step_increment_applicable = bool(
                rec.existing_basic and rec.acting_basic and rec.existing_basic >= rec.acting_basic
            )
    revoked_date = fields.Date("Revoked Date", readonly=True, copy=False)
    revoked_by_user_id = fields.Many2one("res.users", string="Revoked By", readonly=True, copy=False)
    revocation_reason = fields.Text("Revocation Reason", readonly=True, copy=False)
    supplementary_details = fields.One2many("hr.supplementary.salary", "supplementary_id2", "Supplementary Salary Details")
    supplementary_payouts = fields.One2many("hr.supplementary.payout", "supplementary_id3", "Supplementary Salary Payouts")
    sup_delg_team = fields.One2many("supplementary.delegation.team", "supp_role_del_id", "Supplementary Delegation Team")

    @staticmethod
    def _compute_end_date_from_duration(start_val, days):
        """Return inclusive end date from start_date and day count."""
        start_d = fields.Date.to_date(start_val)
        return start_d + timedelta(days=int(days) - 1)

    @staticmethod
    def _compute_duration_from_dates(start_val, end_val):
        """Return inclusive calendar days between start_date and end_date."""
        start_d = fields.Date.to_date(start_val)
        end_d = fields.Date.to_date(end_val)
        return (end_d - start_d).days + 1

    @api.depends('start_date', 'duration')
    def _compute_end_date(self):
        for rec in self:
            if rec.start_date and rec.duration and rec.duration >= 1:
                rec.end_date = self._compute_end_date_from_duration(rec.start_date, rec.duration)

    def _inverse_end_date(self):
        for rec in self:
            if rec.start_date and rec.end_date and rec.end_date >= rec.start_date:
                days = self._compute_duration_from_dates(rec.start_date, rec.end_date)
                if rec.duration != days:
                    rec.duration = days
            elif not rec.end_date and rec.duration:
                rec.duration = 0

    def _check_acting_max_duration_warning(self):
        """Return a UI warning dict if end_date exceeds the 6-month acting cap."""
        if self.start_date and self.end_date and not self.delegation_id:
            if self.end_date < self.start_date:
                return {
                    'warning': {
                        'title': _("Invalid End Date"),
                        'message': _("End Date cannot be earlier than Start Date."),
                    }
                }
            max_date = self.start_date + relativedelta(months=6)
            if self.end_date > max_date:
                return {
                    'warning': {
                        'title': _("Exceeded Maximum Duration"),
                        'message': _(
                            "Acting duration cannot exceed a maximum of 6 months.\n"
                            "Maximum allowable End Date for Start Date %s is %s."
                        ) % (self.start_date, max_date),
                    }
                }
        return {}

    @api.onchange('duration')
    def _onchange_duration(self):
        if self.duration is not False and self.duration < 0:
            self.duration = 0
            self.end_date = False
            return {
                'warning': {
                    'title': _("Invalid Duration"),
                    'message': _("Duration (Days) cannot be negative."),
                }
            }
        if not self.duration:
            self.end_date = False
            return {}
        if self.start_date:
            self.end_date = self._compute_end_date_from_duration(self.start_date, self.duration)
            return self._check_acting_max_duration_warning()
        return {}

    @api.onchange('start_date')
    def _onchange_start_date_duration(self):
        if not self.start_date:
            return {}
        if self.duration and self.duration >= 1:
            self.end_date = self._compute_end_date_from_duration(self.start_date, self.duration)
            return self._check_acting_max_duration_warning()
        if self.end_date:
            if self.end_date >= self.start_date:
                self.duration = self._compute_duration_from_dates(self.start_date, self.end_date)
                return self._check_acting_max_duration_warning()
            self.duration = 0
            return {
                'warning': {
                    'title': _("Invalid End Date"),
                    'message': _("End Date cannot be earlier than Start Date."),
                }
            }
        return {}

    @api.onchange('end_date')
    def _onchange_end_date_duration(self):
        if not self.end_date:
            self.duration = 0
            return {}
        if self.start_date:
            if self.end_date < self.start_date:
                self.duration = 0
                return {
                    'warning': {
                        'title': _("Invalid End Date"),
                        'message': _("End Date cannot be earlier than Start Date."),
                    }
                }
            self.duration = self._compute_duration_from_dates(self.start_date, self.end_date)
            return self._check_acting_max_duration_warning()
        return {}

    @api.constrains('start_date', 'end_date', 'duration')
    def _check_acting_duration(self):
        for rec in self:
            if rec.duration and rec.duration < 0:
                raise ValidationError(_("Duration (Days) cannot be negative."))
            if rec.start_date and rec.end_date:
                if rec.end_date < rec.start_date:
                    raise ValidationError(_("End Date cannot be earlier than Start Date."))
                # Delegations > 30 days manage their own duration rules after coach approval
                if rec.delegation_id:
                    continue
                max_date = rec.start_date + relativedelta(months=6)
                if rec.end_date > max_date:
                    raise ValidationError(_(
                        "Acting duration cannot exceed a maximum of 6 months.\n"
                        "Start Date: %(start)s\n"
                        "End Date: %(end)s\n"
                        "Maximum allowable End Date is %(max_date)s."
                    ) % {
                        'start': rec.start_date,
                        'end': rec.end_date,
                        'max_date': max_date,
                    })

    def _auto_init(self):
        # 1. Let Odoo create/update table and schema first
        res = super()._auto_init()
        # 2. Safely run migrations only if table exists
        if table_exists(self.env.cr, 'supplementary_role'):
            # Drop legacy foreign key constraints if field was converted from Many2one to Char
            self.env.cr.execute("""
                ALTER TABLE IF EXISTS supplementary_role 
                DROP CONSTRAINT IF EXISTS supplementary_role_job_category_fkey;
                ALTER TABLE IF EXISTS supplementary_role 
                DROP CONSTRAINT IF EXISTS supplementary_role_job_category1_fkey;
            """)
            # Restore substantive grade for acting employees (acting role changes position, NOT grade)
            try:
                with self.env.cr.savepoint(flush=False):
                    self.env.cr.execute("""
                        UPDATE hr_employee he
                        SET job_grade = sr.job_grade
                        FROM supplementary_role sr
                        WHERE (sr.employee_name = he.id OR sr.acting_employee = he.id)
                          AND sr.state = 'approved'
                          AND sr.job_grade IS NOT NULL
                          AND he.job_grade = sr.job_grade1
                          AND sr.job_grade != sr.job_grade1;

                        UPDATE hr_version hv
                        SET job_grade = sr.job_grade
                        FROM supplementary_role sr
                        WHERE (sr.employee_name = hv.employee_id OR sr.acting_employee = hv.employee_id)
                          AND sr.state = 'approved'
                          AND sr.job_grade IS NOT NULL
                          AND hv.job_grade = sr.job_grade1
                          AND sr.job_grade != sr.job_grade1
                          AND hv.state IN ('open', 'draft', 'probation');

                        -- For supplementary role, acting job grade (job_grade1) must match substantive grade (job_grade)
                        UPDATE supplementary_role sr
                        SET job_grade1 = sr.job_grade
                        WHERE sr.job_grade IS NOT NULL
                          AND (sr.job_grade1 IS NULL OR sr.job_grade1 != sr.job_grade);

                        -- Backfill duration (inclusive calendar days) for existing records
                        UPDATE supplementary_role sr
                        SET duration = (sr.end_date - sr.start_date) + 1
                        WHERE sr.start_date IS NOT NULL
                          AND sr.end_date IS NOT NULL
                          AND sr.end_date >= sr.start_date
                          AND (sr.duration IS NULL OR sr.duration = 0);
                    """)
            except Exception as e:
                _logger.warning("Could not restore substantive grade for acting employees in _auto_init: %s", e)
        return res


    def _get_summary_info(self):
        """Extract clean summary strings for notification messages without any HTML tags."""
        self.ensure_one()
        emp_name = (self.employee_name.name if self.employee_name else False) or (self.acting_employee.name if self.acting_employee else False) or 'N/A'
        vacant_pos = (self.acting_position.name if self.acting_position else False) or (self.acting_job_position.name if self.acting_job_position else False) or (self.acting_employee.job_position.name if self.acting_employee and self.acting_employee.job_position else False) or 'N/A'
        unit = (self.requesting_operating_unit.name if self.requesting_operating_unit else False) or (self.acting_work_unit if self.acting_work_unit else False) or (self.current_work_unit.name if self.current_work_unit else False) or (self.employee_name.default_operating_unit_id.name if self.employee_name and self.employee_name.default_operating_unit_id else False) or 'N/A'
        ref = self.reference or ''
        return ref, emp_name, vacant_pos, unit

    def _get_stakeholder_partners(self):
        """Collect partner IDs of Employee, Coach, and Creator."""
        partners = set()
        for rec in self:
            rec_sudo = rec.sudo()
            employees = [e for e in (rec_sudo.employee_name, rec_sudo.acting_employee) if e]
            for emp in employees:
                if emp.user_id and emp.user_id.partner_id:
                    partners.add(emp.user_id.partner_id.id)
                elif emp.work_contact_id:
                    partners.add(emp.work_contact_id.id)
                if emp.coach_id and emp.coach_id.user_id and emp.coach_id.user_id.partner_id:
                    partners.add(emp.coach_id.user_id.partner_id.id)
                elif emp.coach_id and emp.coach_id.work_contact_id:
                    partners.add(emp.coach_id.work_contact_id.id)
                if emp.parent_id and emp.parent_id.user_id and emp.parent_id.user_id.partner_id:
                    partners.add(emp.parent_id.user_id.partner_id.id)
                elif emp.parent_id and emp.parent_id.work_contact_id:
                    partners.add(emp.parent_id.work_contact_id.id)
            if rec_sudo.create_uid and rec_sudo.create_uid.partner_id:
                partners.add(rec_sudo.create_uid.partner_id.id)
        return list(partners)

    def _get_committee_partners(self):
        """Collect partner IDs for active/alternate committee delegation members."""
        partners = set()
        for rec in self:
            for com in rec.sup_delg_team:
                user = False
                if com.status == 'unavailable' and com.alternate_committee_member:
                    user = com.alternate_committee_member
                elif com.employee_name:
                    user = com.employee_name
                if user and user.partner_id:
                    partners.add(user.partner_id.id)
        return list(partners)

    def _get_hr_partners(self):
        """Collect partner IDs for HR Officers and HR Managers."""
        partners = set()
        for xml_id in ('hr.group_hr_user', 'hr.group_hr_manager'):
            grp = self.env.ref(xml_id, raise_if_not_found=False)
            if grp:
                for u in grp.user_ids:
                    if u.partner_id and not u.share:
                        partners.add(u.partner_id.id)
        return list(partners)

    def _send_stage_notification(self, partner_ids, subject, body_text):
        """Send 1-on-1 direct message via discuss.channel using sudo."""
        if not partner_ids:
            return 0
        sent_count = 0
        from .mail_thread_patch import format_notification_body_html
        formatted_body = format_notification_body_html(body_text)
        for pid in set(partner_ids):
            if not pid:
                continue
            try:
                channel = self.env['discuss.channel'].sudo()._get_or_create_chat(partners_to=[pid])
                if channel:
                    channel.sudo().message_post(
                        body=formatted_body,
                        subject=subject,
                        message_type='comment',
                        subtype_xmlid='mail.mt_comment',
                    )
                    sent_count += 1
            except Exception as e:
                _logger.warning("Supplementary role: Failed to send notification to partner %s: %s", pid, e)
        return sent_count

    def mail_channel_msgs(self, rec_id, ref, arg1):
        """Backward-compatible wrapper for legacy notification calls."""
        if not rec_id:
            return
        msg = (
            f"Dear Committee,\n\n"
            f"A New Acting form is created with following details:\n"
            f"• Reference No: {ref}\n"
            f"• Employee Name: {arg1}\n\n"
            f"Kindly approve."
        )
        self._send_stage_notification([rec_id], f"Acting Role: {ref}", msg)


    @api.depends_context('uid')
    def _compute_allowed_operating_units(self):
        user = self.env.user
        is_hr_admin = (
            self.env.is_superuser()
            or user.has_group('hr.group_hr_manager')
            or user.has_group('base.group_system')
        )
        if is_hr_admin:
            # Employee module admins can select from all operating units
            all_ous = self.env['operating.unit'].search([])
        else:
            # Non-admin users can ONLY select their own operating unit(s)
            ou_ids = set()
            if hasattr(user, 'operating_unit_ids') and user.operating_unit_ids:
                ou_ids.update(user.operating_unit_ids.ids)
            if hasattr(user, 'default_operating_unit_id') and user.default_operating_unit_id:
                ou_ids.add(user.default_operating_unit_id.id)
            if user.employee_id and user.employee_id.default_operating_unit_id:
                ou_ids.add(user.employee_id.default_operating_unit_id.id)
            all_ous = self.env['operating.unit'].browse(list(ou_ids))

        for rec in self:
            rec.allowed_operating_unit_ids = all_ous

    @api.constrains('requesting_operating_unit')
    def _check_requesting_operating_unit(self):
        user = self.env.user
        is_hr_admin = (
            self.env.is_superuser()
            or user.has_group('hr.group_hr_manager')
            or user.has_group('base.group_system')
        )
        if is_hr_admin:
            return
        for rec in self:
            if rec.requesting_operating_unit and rec.allowed_operating_unit_ids:
                if rec.requesting_operating_unit not in rec.allowed_operating_unit_ids:
                    allowed_names = ', '.join(rec.allowed_operating_unit_ids.mapped('name'))
                    raise ValidationError(_(
                        "Access Restriction:\n"
                        "You can only select your own operating unit (%(units)s) as the Requesting Operating Unit. "
                        "Only employees with Admin access in Employee module can select other operating units."
                    ) % {'units': allowed_names})

    def _get_operating_unit_job_ids(self, operating_unit):
        """Returns hr.job records that belong to the specified operating unit:
        1. Planned positions defined in operating.unit.job.position
        2. Positions currently occupied by active employees in this operating unit
        3. Positions tied to departments linked to this operating unit
        """
        if not operating_unit:
            return self.env['hr.job'].sudo().search([('active', '=', True)])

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

        if job_ids:
            return self.env['hr.job'].sudo().browse(list(job_ids))
        return self.env['hr.job'].sudo().browse()

    @api.depends('requesting_operating_unit')
    def _compute_allowed_job_ids(self):
        for rec in self:
            if rec.requesting_operating_unit:
                jobs = rec._get_operating_unit_job_ids(rec.requesting_operating_unit)
                rec.allowed_job_ids = [(6, 0, jobs.ids)]
            else:
                rec.allowed_job_ids = [(6, 0, [])]

    @api.onchange('requesting_operating_unit')
    def _onchange_requesting_operating_unit(self):
        if self.requesting_operating_unit:
            jobs = self._get_operating_unit_job_ids(self.requesting_operating_unit)
            self.allowed_job_ids = [(6, 0, jobs.ids)]
            if self.acting_position and self.acting_position not in jobs:
                self.acting_position = False
                self.acting_job_position = False
                emp = self.employee_name or self.acting_employee
                self.job_grade1 = (emp.job_grade if emp and emp.job_grade else self.job_grade) or False
                self.job_category1 = False
            self.acting_work_unit = self.requesting_operating_unit.name
            return {'domain': {'acting_position': [('id', 'in', jobs.ids), ('active', '=', True)]}}
        else:
            self.allowed_job_ids = [(6, 0, [])]
            self.acting_position = False
            self.acting_job_position = False
            self.acting_work_unit = False
            return {'domain': {'acting_position': [('id', 'in', []), ('active', '=', True)]}}

    @api.constrains('requesting_operating_unit', 'acting_position')
    def _check_acting_position_operating_unit(self):
        for rec in self:
            if rec.delegation_id:
                continue
            if rec.requesting_operating_unit and rec.acting_position:
                allowed_jobs = rec._get_operating_unit_job_ids(rec.requesting_operating_unit)
                if rec.acting_position not in allowed_jobs:
                    raise ValidationError(_(
                        "The selected Vacant Position '%(job)s' does not belong to %(ou)s. "
                        "Please select a job position within the requesting operating unit."
                    ) % {
                        'job': rec.acting_position.display_name or rec.acting_position.name,
                        'ou': rec.requesting_operating_unit.name,
                    })

    def _is_people_operation_approver(self):
        """Check if current user is authorized to review or approve acting requests:
        1. Superuser / HR Manager
        2. Employee ID 4561 (Mahlet Mulatu Libassie) or identification_id 4561
        3. Coach ID is 4561
        4. Operating unit is under People Operation Directorate (OU 1003)
        """
        user = self.env.user
        if self.env.is_superuser() or user.has_group('hr.group_hr_manager'):
            return True
        emp = user.employee_id
        if not emp:
            return False
        if emp.id == 4561 or getattr(emp, 'identification_id', '') == '4561':
            return True
        if emp.coach_id and (emp.coach_id.id == 4561 or getattr(emp.coach_id, 'identification_id', '') == '4561'):
            return True
        if emp.default_operating_unit_id:
            if emp.default_operating_unit_id.id == 1003:
                return True
            ou_name = (emp.default_operating_unit_id.name or '').lower()
            if any(term in ou_name for term in ['people operation', 'human resource']):
                return True
        return False

    def _compute_can_review_or_approve(self):
        is_approver = self._is_people_operation_approver()
        for rec in self:
            rec.can_review_or_approve = is_approver

    def _get_acting_notification_partners(self):
        """Collect partner IDs strictly for:
        1. The Requestor (create_uid / employee who initiated the request)
        2. Employee ID 4561 and any employee whose coach_id is 4561 in hr.employee
        """
        partners = set()
        for rec in self:
            rec_sudo = rec.sudo()
            # 1. Requestor
            if rec_sudo.create_uid and rec_sudo.create_uid.partner_id:
                partners.add(rec_sudo.create_uid.partner_id.id)
            if rec_sudo.acting_employee and rec_sudo.acting_employee.user_id and rec_sudo.acting_employee.user_id.partner_id:
                partners.add(rec_sudo.acting_employee.user_id.partner_id.id)
            elif rec_sudo.acting_employee and rec_sudo.acting_employee.work_contact_id:
                partners.add(rec_sudo.acting_employee.work_contact_id.id)

        # 2. Employees from hr.employee where id = 4561 or coach_id = 4561
        authorized_emps = self.env['hr.employee'].sudo().search([
            '|',
            ('id', '=', 4561),
            ('coach_id', '=', 4561),
        ])
        for emp in authorized_emps:
            if emp.user_id and emp.user_id.partner_id:
                partners.add(emp.user_id.partner_id.id)
            elif emp.work_contact_id:
                partners.add(emp.work_contact_id.id)

        return list(partners)

    def _get_people_operation_partners(self):
        """Collect partner IDs for People Operation Directorate staff and Coach 4561."""
        partners = set()
        # Employee 4561 & direct coach 4561
        approvers = self.env['hr.employee'].sudo().search([
            '|', '|',
            ('id', '=', 4561),
            ('identification_id', '=', '4561'),
            ('coach_id', '=', 4561),
        ])
        for emp in approvers:
            if emp.user_id and emp.user_id.partner_id:
                partners.add(emp.user_id.partner_id.id)
            elif emp.work_contact_id:
                partners.add(emp.work_contact_id.id)

        # Operating Unit 1003 (People Operation Management Directorate)
        ou_emps = self.env['hr.employee'].sudo().search([
            ('default_operating_unit_id', '=', 1003),
        ])
        for emp in ou_emps:
            if emp.user_id and emp.user_id.partner_id:
                partners.add(emp.user_id.partner_id.id)

        # HR Managers
        for p in self._get_hr_partners():
            partners.add(p)

        return list(partners)

    @api.depends('start_date')
    def _compute_payment_date_start(self):
        for rec in self:
            if rec.start_date:
                rec.payment_date_start = rec.start_date + timedelta(days=30)
            else:
                rec.payment_date_start = False

    @api.depends('state')
    def _compute_status(self):
        for rec in self:
            rec.status = rec.state or 'draft'

    @api.depends('acting_position', 'acting_position.employee_category', 'acting_position.name', 'acting_job_position', 'acting_job_position.employee_category', 'acting_job_position.name', 'job_category1')
    def _compute_is_managerial(self):
        mgr_keywords = ('manager', 'director', 'chief', 'head', 'vice president', 'president')
        for rec in self:
            job = rec.acting_position or rec.acting_job_position
            is_mgr = False
            if job:
                if hasattr(job, 'employee_category') and job.employee_category:
                    cat_str = str(job.employee_category).strip().lower()
                    if 'managerial' in cat_str and 'non' not in cat_str:
                        is_mgr = True
                elif getattr(job, 'is_managerial', False):
                    is_mgr = True
                elif getattr(job, 'name', False):
                    jname = job.name.lower()
                    if any(k in jname for k in mgr_keywords):
                        is_mgr = True
                elif getattr(job, 'grade', False) and getattr(job.grade, 'category', False):
                    gcat = str(job.grade.category.name if hasattr(job.grade.category, 'name') else job.grade.category).lower()
                    if 'managerial' in gcat and 'non' not in gcat:
                        is_mgr = True
            if not is_mgr and rec.job_category1:
                cat_str = (rec.job_category1.name if hasattr(rec.job_category1, 'name') else str(rec.job_category1)).lower()
                if 'managerial' in cat_str and 'non' not in cat_str:
                    is_mgr = True
            rec.is_managerial = is_mgr

    @api.model
    def _register_hook(self):
        super()._register_hook()
        try:
            with self.env.cr.savepoint(flush=False):
                self.env.cr.execute("SELECT pg_try_advisory_xact_lock(hashtext('hr_employee_custom_supp_hook'))")
                if not self.env.cr.fetchone()[0]:
                    return
                self._backfill_missing_managerial_allowances()
                self._recompute_proportional_payouts_once()
        except Exception as exc:
            _logger.warning("supplementary_role _register_hook skipped cleanly: %s", exc)

    def _has_all_stored_columns(self):
        """Return True only if every stored column of supplementary_role exists in PostgreSQL."""
        cr = self.env.cr
        cr.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'supplementary_role'
        """)
        existing_cols = {row[0] for row in cr.fetchall()}
        required_cols = {
            fname for fname, field in self._fields.items()
            if field.store and field.column_type
        }
        return required_cols.issubset(existing_cols)

    @api.model
    def _recompute_proportional_payouts_once(self):
        """One-time recomputation of existing approved managerial payouts to apply payroll-cycle proportional/split schedule."""
        if not self._has_all_stored_columns():
            return
        cr = self.env.cr
        cr.execute("""
            SELECT 1 FROM information_schema.columns
            WHERE table_name = 'hr_supplementary_payout'
              AND column_name = 'rate_summary'
        """)
        if not cr.fetchone():
            return
        ICP = self.env['ir.config_parameter'].sudo()
        flag_key = 'hr_employee_custom.acting_payout_proration_v3'
        if ICP.get_param(flag_key):
            return
        roles = self.sudo().search([
            ('is_managerial', '=', True),
            ('state', 'in', ('approved', 'revoked')),
        ])
        for rec in roles:
            if rec.state == 'revoked':
                rev_d = rec.revoked_date or rec.end_date
                if rec.start_date and rev_d and rev_d < rec.start_date:
                    continue
                rec._compute_and_apply_managerial_benefits(effective_end_date=rev_d)
            else:
                rec._compute_and_apply_managerial_benefits()
        ICP.set_param(flag_key, '1')

    @api.model
    def _backfill_missing_managerial_allowances(self):
        """One-time backfill for approved acting roles whose job lacked employee_category."""
        if not self._has_all_stored_columns():
            return
        ICP = self.env['ir.config_parameter'].sudo()
        flag_key = 'hr_employee_custom.backfill_managerial_allowances_v1'
        if ICP.get_param(flag_key):
            return
        recs = self.sudo().search([('is_managerial', '=', False)])
        if recs:
            recs._compute_is_managerial()
        approved_missing = self.sudo().search([
            ('is_managerial', '=', True),
            ('state', '=', 'approved'),
            ('supplementary_payouts', '=', False),
        ])
        for rec in approved_missing:
            if not rec.job_category1:
                rec.job_category1 = 'Managerial'
            rec._compute_and_apply_managerial_benefits()
        ICP.set_param(flag_key, '1')

    @api.model
    def _find_active_approved_acting(self, employee, exclude_ids=None, start_date=None, end_date=None):
        """Return any existing Approved (non-revoked) supplementary.role for `employee`
        that is currently active (not ended before today) or overlaps [start_date, end_date].
        """
        if not employee:
            return self.browse()
        emp_id = employee.id if hasattr(employee, 'id') else int(employee)
        domain = [
            ('state', '=', 'approved'),
            ('status', '!=', 'revoked'),
            '|',
            ('employee_name', '=', emp_id),
            ('acting_employee', '=', emp_id),
        ]
        if exclude_ids:
            domain.append(('id', 'not in', list(exclude_ids)))
        candidates = self.sudo().search(domain, order='start_date desc, id desc')
        if not candidates:
            return candidates

        today = fields.Date.context_today(self)
        new_start = fields.Date.to_date(start_date) if start_date else None
        new_end = fields.Date.to_date(end_date) if end_date else None

        for existing in candidates:
            if not existing.end_date or existing.end_date >= today:
                return existing
            if new_start or new_end:
                s_ok = not existing.start_date or not new_end or existing.start_date <= new_end
                e_ok = not existing.end_date or not new_start or existing.end_date >= new_start
                if s_ok and e_ok:
                    return existing
        return self.browse()

    @api.model
    def _format_active_acting_message(self, employee, existing):
        emp_name = employee.name if hasattr(employee, 'name') else _('Selected employee')
        pos = existing.acting_position or existing.acting_job_position
        pos_name = (pos.display_name or pos.name) if pos else _('Acting Position')
        period = ''
        if existing.start_date and existing.end_date:
            period = _(" (%(start)s to %(end)s)") % {'start': existing.start_date, 'end': existing.end_date}
        elif existing.start_date:
            period = _(" (from %(start)s)") % {'start': existing.start_date}
        return _(
            "Employee '%(emp)s' already has an active approved acting position: "
            "'%(pos)s' (Ref: %(ref)s)%(period)s.\n\n"
            "An employee cannot be assigned another acting position until the current approved acting role is revoked or ends."
        ) % {
            'emp': emp_name,
            'pos': pos_name,
            'ref': existing.reference or str(existing.id),
            'period': period,
        }

    @api.constrains('employee_name', 'acting_employee', 'state', 'start_date', 'end_date')
    def _check_no_active_approved_acting(self):
        for rec in self:
            if rec.state in ('revoked', 'close_acting_position') or rec.status == 'revoked':
                continue
            emp = rec.employee_name or rec.acting_employee
            if not emp:
                continue
            exclude = [rec.id] if rec.id else []
            existing = rec._find_active_approved_acting(
                emp,
                exclude_ids=exclude,
                start_date=rec.start_date,
                end_date=rec.end_date,
            )
            if existing:
                raise ValidationError(rec._format_active_acting_message(emp, existing))

    def _auto_compute_managerial_benefits(self):
        pass

    def action_submit(self):
        self._check_no_active_approved_acting()
        for rec in self:
            rec.state = 'submitted'
            rec.status = 'submitted'
            ref, emp_name, vacant_pos, unit = rec._get_summary_info()
            recipients = set(rec._get_acting_notification_partners())
            cat_label = 'Managerial' if rec.is_managerial else 'Non-Managerial'
            msg = (
                f"Dear Colleague,\n\n"
                f"Supplementary / Acting Role request {ref} has been SUBMITTED:\n"
                f"• Acting Employee: {emp_name}\n"
                f"• Vacant Position: {vacant_pos}\n"
                f"• Position Category: {cat_label}\n"
                f"• Work Unit: {unit}\n\n"
                f"Kindly review and evaluate."
            )
            rec._send_stage_notification(recipients, f"Acting Role Submitted: {ref}", msg)

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Request Submitted'),
                'message': _('Supplementary role request has been submitted to People Operation for review.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_under_review(self):
        for rec in self:
            if not rec._is_people_operation_approver():
                raise UserError(_("Only authorized employees under the People Operation Management Directorate (or Coach ID 4561) can move this request to Under Review."))
            rec.state = 'under_review'
            rec.status = 'under_review'

            # Synchronize linked Service Request to 'in_progress'
            sr = rec.service_request_id or (self.env['employee.service.request'].sudo().search([('reference', '=', rec.sr_ref)], limit=1) if rec.sr_ref else False)
            if sr and sr.status == 'submitted':
                sr.sudo().write({'status': 'in_progress'})
            ref, emp_name, vacant_pos, unit = rec._get_summary_info()
            recipients = set(rec._get_acting_notification_partners())
            cat_label = 'Managerial' if rec.is_managerial else 'Non-Managerial'
            msg = (
                f"Dear Colleague,\n\n"
                f"Supplementary / Acting Role request {ref} for {emp_name} ({vacant_pos}, {cat_label}) "
                f"is now UNDER REVIEW by People Operation Directorate."
            )
            rec._send_stage_notification(recipients, f"Acting Role Under Review: {ref}", msg)

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Under Review'),
                'message': _('Supplementary role request is now under review.'),
                'type': 'info',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def _apply_acting_position_to_employee(self):
        """Applies the acting/supplementary position to the employee profile and active contract.
        NOTE: For supplementary/acting role, only the position changes; the employee's substantive
        grade DOES NOT change (e.g., Abebe with Grade XII acting as Manager with Grade XIV keeps Grade XII)."""
        for rec in self:
            if rec.delegation_id:
                continue
            emp = rec.employee_name or rec.acting_employee
            acting_pos = rec.acting_position or rec.acting_job_position
            if not emp or not acting_pos:
                continue

            substantive_grade = rec.job_grade.id if rec.job_grade else (emp.job_grade.id if emp.job_grade else False)
            emp_vals = {
                'job_position': acting_pos.id,
                'job_id': acting_pos.id,
            }
            if 'job_name' in emp._fields and acting_pos.name:
                emp_vals['job_name'] = acting_pos.name
            if 'job_title' in emp._fields and acting_pos.name:
                emp_vals['job_title'] = acting_pos.name
            if substantive_grade and 'job_grade' in emp._fields:
                emp_vals['job_grade'] = substantive_grade
            if rec.requesting_operating_unit and 'default_operating_unit_id' in emp._fields:
                emp_vals['default_operating_unit_id'] = rec.requesting_operating_unit.id
            if acting_pos.department_id and 'department_id' in emp._fields:
                emp_vals['department_id'] = acting_pos.department_id.id

            emp.sudo().with_context(in_job_history_logging=True).write(emp_vals)

            # Also synchronize active contracts / versions (hr.version)
            contracts = self.env['hr.version'].sudo().search([
                ('employee_id', '=', emp.id),
                ('state', 'in', ['open', 'draft', 'probation']),
            ])
            if contracts:
                c_vals = {}
                v_fields = contracts._fields
                if 'job_id' in v_fields:
                    c_vals['job_id'] = acting_pos.id
                if 'job_position' in v_fields:
                    c_vals['job_position'] = acting_pos.id
                if substantive_grade and 'job_grade' in v_fields:
                    c_vals['job_grade'] = substantive_grade
                if rec.requesting_operating_unit and 'operating_unit_id' in v_fields:
                    c_vals['operating_unit_id'] = rec.requesting_operating_unit.id
                if acting_pos.department_id and 'department_id' in v_fields:
                    c_vals['department_id'] = acting_pos.department_id.id
                if c_vals:
                    contracts.write(c_vals)

    def _revert_to_substantive_position(self):
        """Reverts the employee profile and active contract back to substantive position."""
        for rec in self:
            if rec.delegation_id:
                continue
            emp = rec.employee_name or rec.acting_employee
            orig_pos = rec.current_job_position
            if not emp or not orig_pos:
                continue

            rev_vals = {
                'job_position': orig_pos.id,
                'job_id': orig_pos.id,
            }
            if 'job_name' in emp._fields and orig_pos.name:
                rev_vals['job_name'] = orig_pos.name
            if 'job_title' in emp._fields and orig_pos.name:
                rev_vals['job_title'] = orig_pos.name
            if rec.job_grade and 'job_grade' in emp._fields:
                rev_vals['job_grade'] = rec.job_grade.id
            if rec.current_work_unit and 'default_operating_unit_id' in emp._fields:
                rev_vals['default_operating_unit_id'] = rec.current_work_unit.id
            if orig_pos.department_id and 'department_id' in emp._fields:
                rev_vals['department_id'] = orig_pos.department_id.id

            emp.sudo().with_context(in_job_history_logging=True).write(rev_vals)

            contracts = self.env['hr.version'].sudo().search([
                ('employee_id', '=', emp.id),
                ('state', 'in', ['open', 'draft', 'probation']),
            ])
            if contracts:
                c_vals = {}
                v_fields = contracts._fields
                if 'job_id' in v_fields:
                    c_vals['job_id'] = orig_pos.id
                if 'job_position' in v_fields:
                    c_vals['job_position'] = orig_pos.id
                if rec.job_grade and 'job_grade' in v_fields:
                    c_vals['job_grade'] = rec.job_grade.id
                if rec.current_work_unit and 'operating_unit_id' in v_fields:
                    c_vals['operating_unit_id'] = rec.current_work_unit.id
                if orig_pos.department_id and 'department_id' in v_fields:
                    c_vals['department_id'] = orig_pos.department_id.id
                if 'acting_allowance' in v_fields:
                    c_vals['acting_allowance'] = 0.0
                if c_vals:
                    contracts.write(c_vals)

    def _resolve_assumed_position_grade(self, sr=False):
        """Resolve the salary grade (employee.grade) of the assumed acting/delegated position."""
        self.ensure_one()
        assumed_pos = (
            self.acting_position
            or self.acting_job_position
            or (sr.acting_vacant_position_id if sr else False)
            or (self.delegation_id.delegated_position_id if self.delegation_id else False)
        )
        work_unit = (
            self.requesting_operating_unit
            or (sr._get_requester_work_unit() if sr and hasattr(sr, '_get_requester_work_unit') else False)
            or (self.delegation_id.delegated_operating_unit_id if self.delegation_id else False)
        )

        # 1. Direct grade on hr.job
        if assumed_pos and getattr(assumed_pos, 'grade', False):
            return assumed_pos.grade

        # 2. Operating Unit Job Position mapping in the target work unit
        OUJobPos = self.env['operating.unit.job.position'].sudo()
        if assumed_pos and work_unit:
            ou_job = OUJobPos.search([
                ('operating_unit_id', '=', work_unit.id),
                ('job_position_id', '=', assumed_pos.id),
                ('active', '=', True),
                ('job_grade_id', '!=', False),
            ], limit=1)
            if ou_job and ou_job.job_grade_id:
                return ou_job.job_grade_id

        # 3. Grade of replaced employee or delegator (specific to the vacated role)
        if sr and sr.replaced_employee_id and getattr(sr.replaced_employee_id, 'job_grade', False):
            return sr.replaced_employee_id.job_grade
        if self.delegation_id and self.delegation_id.employee_id and getattr(self.delegation_id.employee_id, 'job_grade', False):
            return self.delegation_id.employee_id.job_grade

        # 4. Bank-wide operating.unit.job.position mapping for the position
        if assumed_pos:
            ou_job_any = OUJobPos.search([
                ('job_position_id', '=', assumed_pos.id),
                ('active', '=', True),
                ('job_grade_id', '!=', False),
            ], limit=1)
            if ou_job_any and ou_job_any.job_grade_id:
                return ou_job_any.job_grade_id

            # 5. Active employee holding this job position
            emp_holder = self.env['hr.employee'].sudo().search([
                ('job_id', '=', assumed_pos.id),
                ('active', '=', True),
                ('job_grade', '!=', False),
            ], limit=1)
            if emp_holder and emp_holder.job_grade:
                return emp_holder.job_grade
        return False

    def _get_grade_increment_steps(self, grade):
        """Return sorted unique positive salary steps (base + increment steps) for a grade."""
        if not grade:
            return []
        steps = []
        base = float(getattr(grade, 'base_salary', 0.0) or 0.0)
        if base > 0:
            steps.append(base)
        inc_recs = getattr(grade, 'increment_id', False)
        if inc_recs:
            inc_row = inc_recs[0]
            for seq in range(1, 11):
                amt = float(getattr(inc_row, f'amount_{seq}', 0.0) or 0.0)
                if amt > 0:
                    steps.append(amt)
        elif base > 0:
            from .hr_wage_history import round_half_up_wage
            raw_base = float(getattr(grade, 'actual_base_salary', 0.0) or 0.0) or base
            factor = float(getattr(grade, 'salary_factor', 0.0) or 0.0)
            if factor > 1.0:
                amt = raw_base
                for _seq in range(1, 11):
                    amt = amt * factor
                    steps.append(round_half_up_wage(amt))
        return sorted({round(s, 2) for s in steps if s > 0})

    def _get_next_grade_increment_salary(self, grade, current_salary):
        """Determine the next salary increment step strictly above current_salary within grade."""
        if not grade:
            return 0.0
        steps = self._get_grade_increment_steps(grade)
        curr = float(current_salary or 0.0)
        if not steps:
            return 0.0

        for step_val in steps:
            if step_val > curr + 0.01:
                return round(step_val, 2)

        # If employee salary is at/above the 10th step, extend geometrically if salary_factor > 1
        factor = float(getattr(grade, 'salary_factor', 0.0) or 0.0)
        if factor > 1.0:
            candidate = steps[-1]
            for _ in range(20):
                candidate = round(candidate * factor, 2)
                if candidate > curr + 0.01:
                    return candidate
        return round(steps[-1], 2)

    def _get_acting_policy_rates(self):
        """Return configured allowance rate tuple (month_1, month_2, month_3, month_4_plus)."""
        self.ensure_one()
        company = (self.requesting_operating_unit.company_id if self.requesting_operating_unit and hasattr(self.requesting_operating_unit, 'company_id') and self.requesting_operating_unit.company_id else False) or self.env.company
        policy = self.env['hr.acting.policy'].get_policy(company)
        r1 = self.first_month if self.first_month not in (False, None) else (policy.acting_first_month_rate or 0.0)
        r2 = self.second_month if self.second_month not in (False, None) else (policy.acting_second_month_rate if policy.acting_second_month_rate is not False else 0.25)
        r3 = self.third_month if self.third_month not in (False, None) else (policy.acting_third_month_rate if policy.acting_third_month_rate is not False else 0.25)
        r4 = self.more_than_four if self.more_than_four not in (False, None) else (policy.acting_fourth_month_rate if policy.acting_fourth_month_rate is not False else 0.50)
        return float(r1), float(r2), float(r3), float(r4)

    def _get_acting_payroll_config(self, company=False):
        """Return (payment_day, standard_month_days, cutoff_mode) from HR Acting Policy configuration."""
        comp = company or self.env.company
        policy = self.env['hr.acting.policy'].get_policy(comp)
        payment_day = int(policy.acting_payroll_payment_day or 23)
        payment_day = max(1, min(31, payment_day))
        std_days = float(policy.acting_standard_month_days or 30.0)
        if std_days <= 0:
            std_days = 30.0
        cutoff_mode = policy.acting_payroll_cutoff_mode or 'calendar_month'
        return payment_day, std_days, cutoff_mode

    def _build_acting_rate_windows(self, start_date, end_date):
        """Build contiguous acting-month rate windows [(w_start, w_end, month_idx, rate), ...] covering [start_date, end_date]."""
        self.ensure_one()
        if not start_date or not end_date or end_date < start_date:
            return []
        r1, r2, r3, r4 = self._get_acting_policy_rates()
        windows = []
        month_idx = 1
        curr_start = start_date
        while curr_start <= end_date:
            anniv_end = (start_date + relativedelta(months=month_idx)) - timedelta(days=1)
            w_end = min(end_date, anniv_end)
            if w_end < curr_start:
                w_end = curr_start
            rate = r1 if month_idx == 1 else (r2 if month_idx == 2 else (r3 if month_idx == 3 else r4))
            windows.append((curr_start, w_end, month_idx, rate))
            if w_end >= end_date:
                break
            curr_start = w_end + timedelta(days=1)
            month_idx += 1
        return windows

    def _resolve_payroll_coverage_periods(self, start_date, end_date, company=False):
        """Resolve configured hr.payroll.period records overlapping [start_date, end_date], filling any missing months using the 23rd monthly payroll cycle."""
        comp = company or self.env.company
        payment_day, _std_days, cutoff_mode = self._get_acting_payroll_config(company=comp)
        resolved = []
        configured_months = set()

        if 'hr.payroll.period' in self.env:
            PayrollPeriod = self.env['hr.payroll.period'].sudo()
            domain = [
                ('date_from', '<=', end_date),
                ('date_to', '>=', start_date),
            ]
            if 'period_type' in PayrollPeriod._fields:
                domain.append(('period_type', '=', 'hr_period'))
            if comp and 'company_id' in PayrollPeriod._fields:
                domain.append(('company_id', '=', comp.id))
            periods = PayrollPeriod.search(domain, order='date_from asc, id asc')
            for p in periods:
                if not p.date_from or not p.date_to:
                    continue
                last_dom = (p.date_to.replace(day=1) + relativedelta(months=1) - timedelta(days=1)).day
                pay_dt = p.payment_date or p.date_to.replace(day=min(payment_day, last_dom))
                resolved.append({
                    'period_id': p.id,
                    'name': p.name,
                    'date_from': p.date_from,
                    'date_to': p.date_to,
                    'payment_date': pay_dt,
                })
                anchor = p.payment_date or p.date_to
                configured_months.add((anchor.year, anchor.month))

        # Generate synthetic monthly payroll periods aligned to payment_day (23rd) for months without explicit records
        def _build_synthetic_cycle(anchor_month_first):
            last_dom = (anchor_month_first + relativedelta(months=1) - timedelta(days=1)).day
            pay_dt = anchor_month_first.replace(day=min(payment_day, last_dom))
            if cutoff_mode == 'payment_cycle':
                prev_first = anchor_month_first - relativedelta(months=1)
                prev_last_dom = (anchor_month_first - timedelta(days=1)).day
                prev_pay_dt = prev_first.replace(day=min(payment_day, prev_last_dom))
                p_from = prev_pay_dt + timedelta(days=1)
                p_to = pay_dt
            else:
                p_from = anchor_month_first
                p_to = anchor_month_first.replace(day=last_dom)
            return {
                'period_id': False,
                'name': anchor_month_first.strftime('%B %Y'),
                'date_from': p_from,
                'date_to': p_to,
                'payment_date': pay_dt,
            }

        cursor = start_date.replace(day=1)
        limit_month = (end_date.replace(day=1) + relativedelta(months=1))
        while cursor <= limit_month:
            cand = _build_synthetic_cycle(cursor)
            if cand['date_to'] >= start_date and cand['date_from'] <= end_date:
                key = (cand['payment_date'].year, cand['payment_date'].month)
                overlaps_existing = any(
                    not (cand['date_to'] < r['date_from'] or cand['date_from'] > r['date_to'])
                    for r in resolved
                )
                if key not in configured_months and not overlaps_existing:
                    resolved.append(cand)
            elif cand['date_from'] > end_date:
                break
            cursor = cursor + relativedelta(months=1)

        resolved.sort(key=lambda item: (item['date_from'], item['date_to']))
        return resolved

    @staticmethod
    def _allocate_period_segment_days(p_from, p_to, seg_slices, standard_days=30.0):
        """Map active segments inside a payroll coverage period onto standardized monthly payroll days."""
        if not seg_slices:
            return []
        std_int = max(1, int(round(standard_days)))
        total_cal_days = max(1, (p_to - p_from).days + 1)
        is_calendar_month = bool(p_from.day == 1 and (p_to + timedelta(days=1)).day == 1)

        active_start = seg_slices[0][0]
        active_end = seg_slices[-1][1]

        if active_start == p_from and active_end == p_to:
            total_std = std_int
        elif is_calendar_month and active_start > p_from and active_end == p_to:
            total_std = max(1, std_int - (active_start.day - 1))
        elif is_calendar_month and active_start == p_from and active_end < p_to:
            total_std = min(std_int, active_end.day)
        elif not is_calendar_month and active_start > p_from and active_end == p_to and total_cal_days in (28, 29, 30, 31):
            missed_start = max(0, (active_start - p_from).days)
            total_std = max(1, std_int - missed_start)
        elif not is_calendar_month and active_start == p_from and active_end < p_to and total_cal_days in (28, 29, 30, 31):
            missed_end = max(0, (p_to - active_end).days)
            total_std = max(1, std_int - missed_end)
        else:
            active_cal = max(1, (active_end - active_start).days + 1)
            if total_cal_days in (28, 29, 30, 31):
                total_std = min(std_int, active_cal)
            else:
                total_std = min(std_int, max(1, int(round(active_cal / float(total_cal_days) * standard_days))))

        if len(seg_slices) == 1:
            return [total_std]

        allocations = []
        remaining = total_std
        active_cal_total = max(1, sum((s[1] - s[0]).days + 1 for s in seg_slices))
        for idx, (s_start, s_end, _m_idx, _rate) in enumerate(seg_slices):
            if idx == len(seg_slices) - 1:
                allocations.append(max(0, remaining))
            else:
                seg_cal = (s_end - s_start).days + 1
                if is_calendar_month:
                    days = min(remaining, seg_cal)
                else:
                    days = min(remaining, max(0, int(round(seg_cal / float(active_cal_total) * total_std))))
                allocations.append(days)
                remaining -= days
        return allocations

    def _compute_period_payout_breakdown(self, start_date, end_date, monthly_basis, company=False):
        """Calculate proportional and split-rate payouts across payroll periods covering [start_date, end_date]."""
        self.ensure_one()
        if not start_date or not end_date or end_date < start_date:
            return []
        _pay_day, std_days, _mode = self._get_acting_payroll_config(company=company)
        daily_rate = float(monthly_basis or 0.0) / std_days if std_days > 0 else 0.0
        rate_windows = self._build_acting_rate_windows(start_date, end_date)
        periods = self._resolve_payroll_coverage_periods(start_date, end_date, company=company)

        results = []
        for p in periods:
            p_from, p_to = p['date_from'], p['date_to']
            seg_slices = []
            for w_start, w_end, m_idx, rate in rate_windows:
                s_start = max(p_from, w_start)
                s_end = min(p_to, w_end)
                if s_start <= s_end:
                    seg_slices.append((s_start, s_end, m_idx, rate))
            if not seg_slices:
                continue

            day_allocs = self._allocate_period_segment_days(p_from, p_to, seg_slices, standard_days=std_days)
            line_vals = []
            total_payout = 0.0
            paid_days_total = 0
            all_days_total = 0
            summary_parts = []
            for (s_start, s_end, m_idx, rate), seg_days in zip(seg_slices, day_allocs):
                seg_amount = round(daily_rate * seg_days * rate, 2)
                total_payout += seg_amount
                all_days_total += seg_days
                if rate > 0:
                    paid_days_total += seg_days
                rate_pct = int(round(rate * 100)) if abs(rate * 100 - round(rate * 100)) < 1e-6 else round(rate * 100, 2)
                summary_parts.append(f"{seg_days}d @ {rate_pct}%")
                line_vals.append({
                    'acting_month_index': m_idx,
                    'segment_start_date': s_start,
                    'segment_end_date': s_end,
                    'eligible_days': seg_days,
                    'allowance_rate': rate,
                    'monthly_base': round(monthly_basis or 0.0, 2),
                    'daily_rate': round(daily_rate, 6),
                    'segment_amount': seg_amount,
                })

            total_payout = round(total_payout, 2)
            eff_days = paid_days_total if paid_days_total > 0 else all_days_total
            if monthly_basis > 0 and eff_days > 0:
                eff_factor = round(total_payout / (monthly_basis * (eff_days / std_days)), 6)
            else:
                eff_factor = seg_slices[-1][3]

            results.append({
                'hr_period_id': p['period_id'] or 0,
                'hr_period_name': p['name'],
                'payment_date': p['payment_date'],
                'period_start_date': p_from,
                'period_end_date': p_to,
                'start_date': seg_slices[0][0],
                'end_date': seg_slices[-1][1],
                'effective_days': eff_days,
                'factor': eff_factor,
                'monthly_allowance_basis': round(monthly_basis or 0.0, 2),
                'daily_allowance': round(daily_rate, 6),
                'rate_summary': " + ".join(summary_parts),
                'payout_value': total_payout,
                'status': True,
                'line_vals': line_vals,
            })
        return results

    def _compute_and_apply_managerial_benefits(self, effective_end_date=False):
        """Calculates and records Acting Allowance Benefits for Managerial acting/delegation roles.

        Policy Rules:
        1. Compare employee's current salary against the base salary of the assumed position's grade:
           - Scenario 1 (Current Salary < Assumed Position's Grade Base Salary):
               Applicable Salary = Assumed Position's Grade Base Salary
               Allowance Basis   = Assumed Grade Base Salary - Current Salary
           - Scenario 2 (Current Salary >= Assumed Position's Grade Base Salary):
               Applicable Salary = Next Salary Increment Step within Employee's Current Grade
               Allowance Basis   = Next Increment-Step Salary - Current Salary
        2. Payout Schedule Percentage Rules (configurable on policy/record):
           - Month 1: 0% (no payment)
           - Months 2 & 3: 25% of Allowance Basis per month
           - Month 4 onward: 50% of Allowance Basis per month
        3. Payroll Cycle Alignment & Segment Splitting:
           - Aligns payouts with monthly payroll coverage periods (23rd payment cycle).
           - Splits any payroll period where an acting-month rate change occurs into proportional daily segments.
        """
        for rec in self:
            if not rec.is_managerial:
                continue

            sr = rec.service_request_id or (
                self.env['employee.service.request'].sudo().search([('reference', '=', rec.sr_ref)], limit=1)
                if rec.sr_ref else False
            )

            # 1. Resolve Employee Current Salary and Current Grade
            emp = (
                rec.employee_name
                or rec.acting_employee
                or (sr.suggested_employee_id if sr else False)
                or (rec.delegation_id.delegate_id if rec.delegation_id else False)
            )
            emp_current_salary = 0.0
            if sr and sr.suggested_salary:
                emp_current_salary = float(sr.suggested_salary)
            elif emp and hasattr(emp, 'get_experience_letter_salary_info'):
                emp_current_salary = float(emp.get_experience_letter_salary_info().get('amount', 0.0))
            if not emp_current_salary and rec.existing_basic:
                emp_current_salary = float(rec.existing_basic)

            current_grade = False
            if emp and getattr(emp, 'job_grade', False):
                current_grade = emp.job_grade
            elif emp and getattr(emp, 'grade_id', False):
                current_grade = emp.grade_id
            elif rec.job_grade:
                current_grade = rec.job_grade
            elif sr and sr.suggested_employee_id and getattr(sr.suggested_employee_id, 'job_grade', False):
                current_grade = sr.suggested_employee_id.job_grade
            elif emp:
                active_ver = self.env['hr.version'].sudo().search([
                    ('employee_id', '=', emp.id),
                    ('state', 'in', ['open', 'probation', 'draft']),
                ], order='id desc', limit=1)
                if active_ver and getattr(active_ver, 'job_grade', False):
                    current_grade = active_ver.job_grade
            if not current_grade and rec.job_grade1:
                current_grade = rec.job_grade1

            # 2. Resolve Assumed Position's Grade and its Base Salary
            assumed_grade = rec._resolve_assumed_position_grade(sr=sr)
            assumed_grade_base = float(assumed_grade.base_salary or 0.0) if assumed_grade else 0.0
            if not assumed_grade_base and sr and sr.replaced_salary:
                assumed_grade_base = float(sr.replaced_salary)
            elif not assumed_grade_base and rec.acting_basic:
                assumed_grade_base = float(rec.acting_basic)

            # 3. Apply Scenario 1 vs Scenario 2
            is_step_basis = bool(emp_current_salary >= assumed_grade_base) if (assumed_grade_base > 0 or emp_current_salary > 0) else False
            if not is_step_basis:
                scenario = 'assumed_grade_base'
                applicable_salary = round(assumed_grade_base, 2)
                acting_diff = round(max(0.0, applicable_salary - emp_current_salary), 2)
                basic_diff = acting_diff
                step_increment_val = 0.0
                next_inc_salary = 0.0
            else:
                scenario = 'current_grade_next_step'
                next_inc_salary = rec._get_next_grade_increment_salary(current_grade, emp_current_salary)
                applicable_salary = round(next_inc_salary, 2)
                acting_diff = round(max(0.0, applicable_salary - emp_current_salary), 2)
                basic_diff = 0.0
                step_increment_val = acting_diff

            rec.assumed_grade_id = assumed_grade.id if assumed_grade else False
            rec.assumed_grade_base_salary = round(assumed_grade_base, 2)
            rec.acting_basic = round(assumed_grade_base, 2)
            rec.existing_basic = round(emp_current_salary, 2)
            rec.base_salary = round(emp_current_salary, 2)
            rec.next_increment_salary = round(next_inc_salary, 2)
            rec.applicable_salary_amount = applicable_salary
            rec.allowance_calculation_scenario = scenario
            rec.basic_difference = basic_diff
            rec.step_increment_value = step_increment_val
            rec.acting_basic_per_month = acting_diff
            rec.is_step_increment_applicable = is_step_basis

            # 4. Generate Payroll-Aligned Proportional & Split Payout Schedule
            start_date = rec.start_date or fields.Date.today()
            end_date = effective_end_date or rec.end_date or (start_date + relativedelta(months=1))
            if end_date < start_date:
                end_date = start_date

            company = (
                (emp.company_id if emp and getattr(emp, 'company_id', False) else False)
                or (rec.requesting_operating_unit.company_id if rec.requesting_operating_unit and hasattr(rec.requesting_operating_unit, 'company_id') and rec.requesting_operating_unit.company_id else False)
                or self.env.company
            )

            # Rebuild payout schedule cleanly on calculation/recalculation
            if rec.supplementary_payouts:
                rec.supplementary_payouts.with_context(line_unlink=True).unlink()

            computed_periods = rec._compute_period_payout_breakdown(
                start_date, end_date, acting_diff, company=company
            )

            payout_cmds = []
            for pd in computed_periods:
                line_cmds = [(0, 0, lv) for lv in pd['line_vals']]
                payout_cmds.append((0, 0, {
                    'hr_period_id': pd['hr_period_id'],
                    'hr_period_name': pd['hr_period_name'],
                    'payment_date': pd['payment_date'],
                    'period_start_date': pd['period_start_date'],
                    'period_end_date': pd['period_end_date'],
                    'start_date': pd['start_date'],
                    'end_date': pd['end_date'],
                    'effective_days': pd['effective_days'],
                    'factor': pd['factor'],
                    'monthly_allowance_basis': pd['monthly_allowance_basis'],
                    'daily_allowance': pd['daily_allowance'],
                    'rate_summary': pd['rate_summary'],
                    'payout_value': pd['payout_value'],
                    'status': pd['status'],
                    'line_ids': line_cmds,
                }))

            if payout_cmds:
                rec.write({'supplementary_payouts': payout_cmds})
            _logger.info(
                "Managerial Acting Benefits computed for %s: scenario=%s, current=%s, assumed_base=%s, applicable=%s, basis=%s, payouts=%d",
                rec.reference, scenario, emp_current_salary, assumed_grade_base, applicable_salary, acting_diff, len(payout_cmds),
            )

    @api.model
    def get_acting_payout_for_period(self, employee_id, period_id=False, date_from=False, date_to=False, payment_date=False, company=False, exclude_payslip_id=False):
        """Resolve and return payable acting allowance amount and matching payout records for an employee in a payroll period."""
        if not employee_id:
            return 0.0, self.env['hr.supplementary.payout']
        Payout = self.env['hr.supplementary.payout'].sudo()
        roles = self.sudo().search([
            ('is_managerial', '=', True),
            ('state', 'in', ('approved', 'revoked')),
            '|', ('employee_name', '=', employee_id), ('acting_employee', '=', employee_id),
        ])
        if not roles:
            return 0.0, Payout

        d_from = fields.Date.to_date(date_from) if date_from else False
        d_to = fields.Date.to_date(date_to) if date_to else False
        pay_d = fields.Date.to_date(payment_date) if payment_date else False
        if not pay_d and period_id and 'hr.payroll.period' in self.env:
            p_rec = self.env['hr.payroll.period'].sudo().browse(int(period_id))
            if p_rec.exists():
                pay_d = p_rec.payment_date
                d_from = d_from or p_rec.date_from
                d_to = d_to or p_rec.date_to

        matched = Payout
        total_amount = 0.0
        for role in roles:
            # Ensure schedule exists if role was approved without payouts populated yet
            if role.state == 'approved' and not role.supplementary_payouts:
                role._compute_and_apply_managerial_benefits()
            role_payouts = role.supplementary_payouts.filtered(lambda p: p.status)
            target = Payout
            if period_id:
                target = role_payouts.filtered(lambda p: p.hr_period_id == int(period_id))
            if not target and d_from and d_to:
                target = role_payouts.filtered(
                    lambda p: (
                        (p.period_start_date and p.period_end_date and not (p.period_end_date < d_from or p.period_start_date > d_to))
                        or (not p.period_start_date and p.start_date and p.end_date and not (p.end_date < d_from or p.start_date > d_to))
                    )
                )
            if not target and pay_d:
                target = role_payouts.filtered(lambda p: p.payment_date == pay_d)

            for p in target:
                matched |= p
                total_amount += float(p.payout_value or 0.0)

        return round(total_amount, 2), matched

    def action_approve(self):
        self._check_no_active_approved_acting()
        for rec in self:
            if not rec._is_people_operation_approver():
                raise UserError(_("Only authorized employees under the People Operation Management Directorate (or Coach ID 4561) can approve Supplementary Role requests."))

            # Apply Managerial Acting Allowance Benefits Calculation if Managerial
            if rec.is_managerial:
                rec._compute_and_apply_managerial_benefits()
            # Record acting role in hr.job.history cleanly via ORM
            emp = rec.employee_name or rec.acting_employee
            substantive_grade = rec.job_grade.id if rec.job_grade else (emp.job_grade.id if emp and emp.job_grade else False)
            if emp:
                try:
                    self.env['hr.job.history'].sudo().create({
                        'employee_id': emp.id,
                        'from_job_id': emp.job_position.id if emp.job_position else False,
                        'to_job_id': rec.acting_position.id if rec.acting_position else (rec.acting_job_position.id if rec.acting_job_position else False),
                        'from_grade_id': substantive_grade,
                        'to_grade_id': substantive_grade,
                        'from_operating_unit_id': emp.default_operating_unit_id.id if emp.default_operating_unit_id else False,
                        'to_operating_unit_id': rec.requesting_operating_unit.id if rec.requesting_operating_unit else False,
                        'job_history_start_date': rec.start_date,
                        'job_history_end_date': rec.end_date,
                        'reason_for_change': 'acting_role',
                    })
                except Exception as e:
                    _logger.warning("Failed to create acting job history for employee %s: %s", emp.id, e)
            # Apply acting position to employee profile & contract
            rec._apply_acting_position_to_employee()

            rec.state = 'approved'
            rec.status = 'approved'

            # Synchronize linked Service Request to 'completed'
            sr = rec.service_request_id or (self.env['employee.service.request'].sudo().search([('reference', '=', rec.sr_ref)], limit=1) if rec.sr_ref else False)
            if sr and sr.status in ('submitted', 'in_progress'):
                sr.sudo().write({'status': 'completed'})

            ref, emp_name, vacant_pos, unit = rec._get_summary_info()
            start_date = rec.start_date.strftime('%Y-%m-%d') if rec.start_date else 'N/A'
            end_date = rec.end_date.strftime('%Y-%m-%d') if rec.end_date else 'N/A'
            cat_label = 'Managerial' if rec.is_managerial else 'Non-Managerial'

            appr_msg = (
                f"Dear Colleague,\n\n"
                f"Supplementary / Acting Role assignment {ref} has been APPROVED.\n\n"
                f"• Employee: {emp_name}\n"
                f"• Acting Position: {vacant_pos}\n"
                f"• Category: {cat_label}\n"
                f"• Start Date: {start_date}\n"
                f"• End Date: {end_date}\n\n"
                f"The acting position history has been activated in the employee profile."
            )
            recipients = set(rec._get_acting_notification_partners())
            rec._send_stage_notification(recipients, f"Supplementary Role Approved: {ref}", appr_msg)

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Supplementary Role Approved'),
                'message': _('Supplementary Role approved and notifications sent to all stakeholders.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_reset_draft(self):
        for rec in self:
            if rec.state == 'approved':
                rec._revert_to_substantive_position()
            rec.state = 'draft'
            rec.status = 'draft'

            # Synchronize linked Service Request to 'draft'
            sr = rec.service_request_id or (self.env['employee.service.request'].sudo().search([('reference', '=', rec.sr_ref)], limit=1) if rec.sr_ref else False)
            if sr:
                sr.sudo().write({'status': 'draft'})
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Reset to Draft'),
                'message': _('Supplementary Role reset to Draft.'),
                'type': 'warning',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_print_acting_letter(self):
        self.ensure_one()
        if self.state != 'approved':
            raise UserError(_("You can only print the Acting Letter once the request is approved."))
        if self.is_managerial:
            return self.env.ref('hr_employee_custom.action_acting_assignment_managerial').report_action(self)
        else:
            return self.env.ref('hr_employee_custom.action_acting_assignment').report_action(self)

    def action_send_acting_letter(self):
        self.ensure_one()
        if self.state != 'approved':
            raise UserError(_("You can only send the Acting Letter once the request is approved."))

        emp = self.acting_employee or self.employee_name
        sr = self.service_request_id or (self.env['employee.service.request'].sudo().search([('reference', '=', self.sr_ref)], limit=1) if self.sr_ref else False)

        mgr = False
        if sr and sr.employee_id:
            mgr = sr.employee_id
        elif self.requesting_operating_unit and self.requesting_operating_unit.manager_id:
            mgr = self.requesting_operating_unit.manager_id
        elif emp and emp.parent_id:
            mgr = emp.parent_id

        emp_sudo = emp.sudo() if emp else False
        mgr_sudo = mgr.sudo() if mgr else False
        emp_email = (emp_sudo.work_email or (emp_sudo.user_id.email if emp_sudo.user_id else False) or (emp_sudo.user_id.partner_id.email if (emp_sudo.user_id and emp_sudo.user_id.partner_id) else False)) if emp_sudo else False
        mgr_email = (mgr_sudo.work_email or (mgr_sudo.user_id.email if mgr_sudo.user_id else False) or (mgr_sudo.user_id.partner_id.email if (mgr_sudo.user_id and mgr_sudo.user_id.partner_id) else False)) if mgr_sudo else False

        if not emp_email and not mgr_email:
            missing = []
            if not emp_email:
                missing.append(f"Suggested Employee ({emp.name if emp else 'N/A'})")
            if not mgr_email:
                missing.append(f"Requestor Work Unit Manager ({mgr.name if mgr else 'N/A'})")
            raise UserError(_("Unable to send email. The following recipient(s) do not have a configured Work Email:\n• %s\nPlease update their employee profile with a valid Work Email.") % "\n• ".join(missing))

        # 1. Render official report PDF
        report_xmlid = 'hr_employee_custom.action_acting_assignment_managerial' if self.is_managerial else 'hr_employee_custom.action_acting_assignment'
        report = self.env.ref(report_xmlid)
        pdf_content, _report_format = self.env['ir.actions.report']._render_qweb_pdf(report, [self.id])

        # 2. Create Attachment
        ref_clean = (self.reference or str(self.id)).replace('/', '_')
        filename = f"Acting_Assignment_Letter_{ref_clean}.pdf"
        attachment = self.env['ir.attachment'].sudo().create({
            'name': filename,
            'type': 'binary',
            'datas': base64.b64encode(pdf_content),
            'res_model': 'supplementary.role',
            'res_id': self.id,
            'mimetype': 'application/pdf',
        })

        def _clean_email(email):
            if not email or not str(email).strip():
                return False
            e = str(email).strip()
            # If domain was mistakenly configured as @bunna.com instead of @bunnabanksc.com, auto-correct to valid domain
            if e.lower().endswith('@bunna.com'):
                e = e[:-10] + '@bunnabanksc.com'
            return e

        # 3. Recipients
        email_list = []
        c_emp_email = _clean_email(emp_email)
        c_mgr_email = _clean_email(mgr_email)
        if c_emp_email:
            email_list.append(c_emp_email)
        if c_mgr_email and c_mgr_email not in email_list:
            email_list.append(c_mgr_email)
        email_to = ', '.join(email_list)

        vacant_pos_name = (
            self.acting_position.name if self.acting_position
            else (self.acting_job_position.name if self.acting_job_position else 'Acting Position')
        )
        emp_name = emp.name if emp else 'Colleague'
        mgr_name = mgr.name if mgr else 'Work Unit Manager'
        start_str = self.start_date.strftime('%b %d, %Y') if self.start_date else 'N/A'
        end_str = self.end_date.strftime('%b %d, %Y') if self.end_date else 'N/A'
        unit_name = self.requesting_operating_unit.name if self.requesting_operating_unit else 'Bunna Bank'

        subject = f"Acting Assignment Letter: {emp_name} - {vacant_pos_name} ({self.reference})"
        body_html = Markup(f"""
        <div style="font-family: Arial, sans-serif; font-size: 14px; color: #333333; line-height: 1.6;">
            <p>Dear <b>{escape(emp_name)}</b> and <b>{escape(mgr_name)}</b>,</p>
            <p>Please find attached the official <b>Acting Assignment Letter</b> for the approved role at Bunna Bank.</p>
            <table style="border-collapse: collapse; margin: 15px 0; font-size: 13px; min-width: 320px;">
                <tr><td style="padding: 6px 12px; font-weight: bold; background-color: #f7f7f7; border: 1px solid #ddd;">Reference:</td><td style="padding: 6px 12px; border: 1px solid #ddd;">{escape(self.reference or '')}</td></tr>
                <tr><td style="padding: 6px 12px; font-weight: bold; background-color: #f7f7f7; border: 1px solid #ddd;">Acting Employee:</td><td style="padding: 6px 12px; border: 1px solid #ddd;">{escape(emp_name)}</td></tr>
                <tr><td style="padding: 6px 12px; font-weight: bold; background-color: #f7f7f7; border: 1px solid #ddd;">Acting Position:</td><td style="padding: 6px 12px; border: 1px solid #ddd;">{escape(vacant_pos_name)}</td></tr>
                <tr><td style="padding: 6px 12px; font-weight: bold; background-color: #f7f7f7; border: 1px solid #ddd;">Work Unit:</td><td style="padding: 6px 12px; border: 1px solid #ddd;">{escape(unit_name)}</td></tr>
                <tr><td style="padding: 6px 12px; font-weight: bold; background-color: #f7f7f7; border: 1px solid #ddd;">Duration:</td><td style="padding: 6px 12px; border: 1px solid #ddd;">{start_str} to {end_str}</td></tr>
            </table>
            <p>The official approved letter is attached as a PDF document for your records and compliance.</p>
            <p style="margin-top: 20px;">Best regards,<br/><b>People Operation Management Directorate</b><br/>Bunna Bank S.C.</p>
        </div>
        """)

        # Determine verified outgoing sender
        MailServer = self.env['ir.mail_server'].sudo()
        mail_server = MailServer.search([('active', '=', True)], order='sequence, id', limit=1)
        default_from = (
            self.env['ir.config_parameter'].sudo().get_param('mail.default.from')
            or (mail_server.smtp_user if mail_server else False)
        )
        user_name = self.env.user.name or 'Bunna Bank HR'
        user_email = self.env.user.email

        # When sending through an authenticated SMTP server, the envelope sender must match the authenticated account
        # while keeping the user's name as the display header and setting Reply-To to the user's email:
        if default_from:
            formatted_from = f'"{user_name}" <{default_from}>'
        else:
            formatted_from = _clean_email(user_email) or self.env.company.email or 'noreply@bunnabanksc.com'

        reply_to = _clean_email(user_email) or default_from or formatted_from

        mail_values = {
            'subject': subject,
            'body_html': body_html,
            'email_to': email_to,
            'email_from': formatted_from,
            'reply_to': reply_to,
            'mail_server_id': mail_server.id if mail_server else False,
            'attachment_ids': [(6, 0, [attachment.id])],
            'auto_delete': False,
        }
        mail = self.env['mail.mail'].sudo().create(mail_values)
        mail.send(raise_exception=False)

        # Check if email delivery failed
        if mail.state == 'exception':
            fail_reason = mail.failure_reason or _('Unknown SMTP delivery error')
            _logger.error("Failed sending acting letter email (mail.mail id: %s): %s", mail.id, fail_reason)
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Email Delivery Failed'),
                    'message': _('The Acting Assignment Letter was generated, but outgoing email delivery failed: %s') % fail_reason,
                    'type': 'danger',
                    'sticky': True,
                }
            }

        # Internal discuss / bus toast notification
        recipients_pids = []
        if emp_sudo and emp_sudo.user_id and emp_sudo.user_id.partner_id:
            recipients_pids.append(emp_sudo.user_id.partner_id.id)
        if mgr_sudo and mgr_sudo.user_id and mgr_sudo.user_id.partner_id and mgr_sudo.user_id.partner_id.id not in recipients_pids:
            recipients_pids.append(mgr_sudo.user_id.partner_id.id)
        if recipients_pids:
            try:
                self._send_stage_notification(recipients_pids, subject, f"Dear Colleague,\n\nThe official Acting Assignment Letter ({self.reference}) has been sent to your work email ({email_to}).")
            except Exception as e:
                _logger.warning("Failed to send stage notification for acting letter: %s", e)

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Acting Letter Sent'),
                'message': _('The Acting Assignment Letter has been sent successfully to %(recipients)s.') % {'recipients': email_to},
                'type': 'success',
                'sticky': False,
            }
        }

    def notify(self):
        for rec in self:
            ref, emp_name, vacant_pos, unit = rec._get_summary_info()

            # 1. Notify Committee Members
            committee_pids = rec._get_committee_partners()
            if committee_pids:
                com_msg = (
                    f"Dear Committee Member,\n\n"
                    f"A New Supplementary / Acting Role request has been submitted for your evaluation:\n"
                    f"• Reference No: {ref}\n"
                    f"• Acting Employee: {emp_name}\n"
                    f"• Vacant Position: {vacant_pos}\n"
                    f"• Operating Unit: {unit}\n\n"
                    f"Kindly review and evaluate the assignment."
                )
                rec._send_stage_notification(committee_pids, f"Acting Role Evaluation Request: {ref}", com_msg)

            # 2. Notify Employee & Coach/Creator
            stakeholder_pids = rec._get_stakeholder_partners()
            if stakeholder_pids:
                stk_msg = (
                    f"Dear Colleague,\n\n"
                    f"Supplementary Role request {ref} for {emp_name} "
                    f"(Acting as {vacant_pos}) has been submitted to the Evaluation Committee."
                )
                rec._send_stage_notification(stakeholder_pids, f"Acting Role Submitted: {ref}", stk_msg)

            rec.state = "notify"

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Notification Sent'),
                'message': _('Committee members and stakeholders have been notified for stage: Notify Committee.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def evaluate(self):
        for rec in self:
            n = 0
            current_user = self.env.user
            for val in rec.sup_delg_team:
                if val.status == "unavailable":
                    if current_user.id == val.employee_name.id:
                        raise ValidationError(_("Sorry! You cannot evaluate this request as you are marked unavailable."))
                    elif val.alternate_committee_member and current_user.id == val.alternate_committee_member.id:
                        val.approve = True
                        n += 1
                        break
                else:
                    if val.employee_name and (val.employee_name.id == current_user.id or val.employee_name.name == current_user.name):
                        val.approve = True
                        n += 1
                        break

            # If user is admin/HR manager, allow evaluating unapproved member line
            if n == 0 and (self.env.is_superuser() or current_user.has_group('hr.group_hr_manager')):
                unapproved = rec.sup_delg_team.filtered(lambda t: not t.approve)
                if unapproved:
                    unapproved[0].approve = True
                    n += 1
                elif not rec.sup_delg_team:
                    n += 1

            if n == 0:
                raise ValidationError(_("Sorry! You are not assigned to evaluate this request."))

            cnt = sum(1 for vals in rec.sup_delg_team if vals.approve)
            mem_cnt = len(rec.sup_delg_team)

            if cnt >= mem_cnt:
                rec.state = "evaluate"
                # Notify Stakeholders & HR that all evaluations are complete
                ref, emp_name, vacant_pos, unit = rec._get_summary_info()

                eval_msg = (
                    f"Dear HR Team & Supervisor,\n\n"
                    f"All Evaluation Committee members have completed their evaluation for Supplementary Role {ref} "
                    f"(Employee: {emp_name}, Acting Position: {vacant_pos}).\n\n"
                    f"The request is now ready for Benefits and Allowance calculation."
                )
                recipients = set(rec._get_stakeholder_partners() + rec._get_hr_partners())
                rec._send_stage_notification(recipients, f"Supplementary Role Evaluated: {ref}", eval_msg)

                return {
                    'type': 'ir.actions.client',
                    'tag': 'display_notification',
                    'params': {
                        'title': _('Evaluation Completed'),
                        'message': _('All committee evaluations are complete. HR and stakeholders have been notified.'),
                        'type': 'success',
                        'sticky': False,
                        'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                    }
                }
            else:
                return {
                    'type': 'ir.actions.client',
                    'tag': 'display_notification',
                    'params': {
                        'title': _('Evaluation Recorded'),
                        'message': _('Your evaluation has been recorded (%s/%s committee members completed).') % (cnt, mem_cnt),
                        'type': 'info',
                        'sticky': False,
                        'next': {'type': 'ir.actions.client', 'tag': 'reload'},
                    }
                }

    @api.onchange('acting_employee')
    def _onchange_acting_employee_info(self):
        if self.acting_employee:
            emp = self.acting_employee
            self.employee_name = emp
            self.employee_id = emp.identification_id if hasattr(emp, 'identification_id') else str(emp.id)
            self.current_job_position = emp.job_position
            self.current_work_unit = emp.default_operating_unit_id
            if emp.job_grade:
                self.job_grade = emp.job_grade
                self.job_grade1 = emp.job_grade
            if emp.job_position and hasattr(emp.job_position, 'employee_category') and emp.job_position.employee_category:
                self.job_category = emp.job_position.employee_category
            elif emp.job_grade and hasattr(emp.job_grade, 'category') and emp.job_grade.category:
                self.job_category = emp.job_grade.category.category_name
            else:
                self.job_category = 'Non Managerial'

            if not self.requesting_operating_unit and emp.default_operating_unit_id:
                self.requesting_operating_unit = emp.default_operating_unit_id

            if self.acting_position and hasattr(self.acting_position, 'department_id') and self.acting_position.department_id.operating_unit_id:
                self.acting_work_unit = self.acting_position.department_id.operating_unit_id.name
            elif self.requesting_operating_unit:
                self.acting_work_unit = self.requesting_operating_unit.name
            elif emp.default_operating_unit_id:
                self.acting_work_unit = emp.default_operating_unit_id.name

        emp = self.employee_name or self.acting_employee
        if emp:
            exclude = [self._origin.id] if self._origin and self._origin.id else []
            existing = self._find_active_approved_acting(
                emp, exclude_ids=exclude, start_date=self.start_date, end_date=self.end_date
            )
            if existing:
                return {
                    'warning': {
                        'title': _("Already Has Active Acting Position"),
                        'message': self._format_active_acting_message(emp, existing),
                    }
                }
        if emp and self.acting_position:
            return self._validate_acting_sequence_warning()

    @api.onchange('employee_name')
    def _onchange_employee_name_info(self):
        if self.employee_name:
            emp = self.employee_name
            if not self.acting_employee:
                self.acting_employee = emp
            self.employee_id = emp.identification_id if hasattr(emp, 'identification_id') else str(emp.id)
            self.current_job_position = emp.job_position
            self.current_work_unit = emp.default_operating_unit_id
            if emp.job_grade:
                self.job_grade = emp.job_grade
                self.job_grade1 = emp.job_grade
            if emp.job_position and hasattr(emp.job_position, 'employee_category') and emp.job_position.employee_category:
                self.job_category = emp.job_position.employee_category
            elif emp.job_grade and hasattr(emp.job_grade, 'category') and emp.job_grade.category:
                self.job_category = emp.job_grade.category.category_name
            else:
                self.job_category = 'Non Managerial'

            if not self.requesting_operating_unit and emp.default_operating_unit_id:
                self.requesting_operating_unit = emp.default_operating_unit_id

        emp = self.employee_name or self.acting_employee
        if emp:
            exclude = [self._origin.id] if self._origin and self._origin.id else []
            existing = self._find_active_approved_acting(
                emp, exclude_ids=exclude, start_date=self.start_date, end_date=self.end_date
            )
            if existing:
                return {
                    'warning': {
                        'title': _("Already Has Active Acting Position"),
                        'message': self._format_active_acting_message(emp, existing),
                    }
                }
        if emp and self.acting_position:
            return self._validate_acting_sequence_warning()

    @api.onchange('acting_position')
    def _onchange_acting_position_info(self):
        if self.acting_position:
            pos = self.acting_position
            self.acting_job_position = pos
            # For supplementary role, acting job grade must be taken from the current grade of employee
            emp = self.employee_name or self.acting_employee
            if emp and emp.job_grade:
                self.job_grade1 = emp.job_grade
            elif self.job_grade:
                self.job_grade1 = self.job_grade
            else:
                self.job_grade1 = False

            if hasattr(pos, 'employee_category') and pos.employee_category:
                self.job_category1 = pos.employee_category
            elif pos.grade and hasattr(pos.grade, 'category') and pos.grade.category:
                self.job_category1 = pos.grade.category.category_name
            else:
                self.job_category1 = 'Non Managerial'

            if hasattr(pos, 'department_id') and pos.department_id.operating_unit_id:
                self.acting_work_unit = pos.department_id.operating_unit_id.name
            elif self.requesting_operating_unit:
                self.acting_work_unit = self.requesting_operating_unit.name

        if (self.employee_name or self.acting_employee) and self.acting_position:
            return self._validate_acting_sequence_warning()

    def _validate_acting_sequence_warning(self):
        emp = self.employee_name or self.acting_employee
        emp_grade = self.job_grade or (emp.job_grade if emp else False)
        target_grade = (
            (self.acting_position.grade if (self.acting_position and self.acting_position.grade) else False)
            or (self.acting_job_position.grade if (self.acting_job_position and self.acting_job_position.grade) else False)
            or self._resolve_assumed_position_grade()
        )
        if emp_grade and target_grade and hasattr(emp_grade, 'is_eligible_acting_grade'):
            if not emp_grade.is_eligible_acting_grade(target_grade):
                pos = self.acting_position or self.acting_job_position
                pos_name = (pos.display_name or pos.name) if pos else ''
                emp_name = emp.name if emp else ''
                return {
                    'warning': {
                        'title': _("Acting Sequence Warning"),
                        'message': emp_grade.format_acting_sequence_message(target_grade, emp_name, pos_name),
                    }
                }
        return {}

    @api.constrains('employee_name', 'acting_employee', 'acting_position', 'job_grade')
    def _check_acting_grade_sequence(self):
        for rec in self:
            if rec.delegation_id:
                continue
            emp = rec.employee_name or rec.acting_employee
            emp_grade = rec.job_grade or (emp.job_grade if emp else False)
            target_grade = (
                (rec.acting_position.grade if (rec.acting_position and rec.acting_position.grade) else False)
                or (rec.acting_job_position.grade if (rec.acting_job_position and rec.acting_job_position.grade) else False)
                or rec._resolve_assumed_position_grade()
            )
            if emp_grade and target_grade and hasattr(emp_grade, 'is_eligible_acting_grade'):
                if not emp_grade.is_eligible_acting_grade(target_grade):
                    pos = rec.acting_position or rec.acting_job_position
                    pos_name = (pos.display_name or pos.name) if pos else ''
                    emp_name = emp.name if emp else ''
                    raise ValidationError(
                        emp_grade.format_acting_sequence_message(target_grade, emp_name, pos_name)
                    )

    def close_acting_position(self):
        for rec in self:
            rec._revert_to_substantive_position()
            rec.state = "close_acting_position"
            rec.status = "revoked"

            ref, emp_name, vacant_pos, unit = rec._get_summary_info()

            close_msg = (
                f"Dear Colleague,\n\n"
                f"Supplementary / Acting Role {ref} has been CLOSED / REVOKED.\n\n"
                f"Employee {emp_name} has completed the acting role in {vacant_pos} "
                f"and reverted to their substantive position."
            )
            recipients = set(rec._get_stakeholder_partners() + rec._get_hr_partners())
            rec._send_stage_notification(recipients, f"Supplementary Role Closed: {ref}", close_msg)

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Acting Position Closed'),
                'message': _('Acting position closed and notifications sent to all stakeholders.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def action_open_revoke_wizard(self):
        self.ensure_one()
        if self.state != 'approved':
            raise UserError(_("Only Approved acting assignments can be revoked."))
        if not self.can_review_or_approve:
            raise UserError(_("You do not have permission to revoke this Acting / Supplementary Role assignment."))

        emp = self.employee_name or self.acting_employee
        acting_pos = self.acting_position or self.acting_job_position
        return {
            'name': _('Revoke Acting / Supplementary Role'),
            'type': 'ir.actions.act_window',
            'res_model': 'supplementary.role.revoke.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_supplementary_role_id': self.id,
                'default_employee_id': emp.id if emp else False,
                'default_acting_position_id': acting_pos.id if acting_pos else False,
                'default_revoked_date': fields.Date.context_today(self),
            }
        }

    def _cancel_or_prorate_payouts(self, rev_date):
        """Clear active contract acting allowance and recalculate/cancel unpaid payouts up to rev_date."""
        for rec in self:
            rev_d = rev_date or fields.Date.context_today(rec)
            emp = rec.employee_name or rec.acting_employee
            if emp:
                contracts = self.env['hr.version'].sudo().search([
                    ('employee_id', '=', emp.id),
                    ('state', 'in', ['open', 'draft', 'probation']),
                ])
                if contracts and 'acting_allowance' in contracts._fields:
                    contracts.write({'acting_allowance': 0.0})

            if rec.is_managerial and rec.start_date:
                if rev_d < rec.start_date:
                    if rec.supplementary_payouts:
                        rec.supplementary_payouts.sudo().write({'status': False, 'payout_value': 0.0, 'effective_days': 0})
                else:
                    rec.sudo()._compute_and_apply_managerial_benefits(effective_end_date=rev_d)
                continue

            unstarted_payouts = self.env['hr.supplementary.payout']
            for payout in rec.supplementary_payouts:
                if not payout.start_date or not payout.status:
                    continue
                if payout.start_date > rev_d:
                    unstarted_payouts |= payout
                elif payout.start_date == rev_d or (payout.end_date and payout.start_date < rev_d <= payout.end_date):
                    prefix = (payout.hr_period_name or '').split(' (')[0].strip() or _('Period')
                    period_label = f"{prefix} ({payout.start_date.strftime('%b %d')} - {rev_d.strftime('%b %d, %Y')})"
                    if payout.start_date == rev_d:
                        payout.sudo().write({
                            'hr_period_name': period_label,
                            'end_date': rev_d,
                            'effective_days': 0,
                            'status': False,
                            'payout_value': 0.0,
                        })
                    else:
                        _pay_d, std_days, _mode = rec._get_acting_payroll_config()
                        std_int = max(1, int(round(std_days)))
                        prorated_days = min(std_int, max(0, (rev_d - payout.start_date).days + 1))
                        old_days = min(std_int, max(1, payout.effective_days or ((payout.end_date - payout.start_date).days + 1)))
                        prorated_val = round((payout.payout_value / old_days) * prorated_days, 2) if old_days > 0 else 0.0
                        payout.sudo().write({
                            'hr_period_name': period_label,
                            'end_date': rev_d,
                            'effective_days': prorated_days,
                            'payout_value': prorated_val,
                            'status': bool(prorated_days > 0 and payout.status),
                        })
            if unstarted_payouts:
                unstarted_payouts.sudo().with_context(line_unlink=True).unlink()

    def action_revoke_acting_role(self, revoked_date, reason):
        for rec in self:
            if rec.state != 'approved':
                raise UserError(_("Only Approved acting assignments can be revoked."))
            if not rec.can_review_or_approve:
                raise UserError(_("You do not have permission to revoke this Acting / Supplementary Role assignment."))

            rev_d = revoked_date or fields.Date.context_today(rec)
            bounded_end = max(rec.start_date, rev_d) if rec.start_date else rev_d

            # 1. Revert Employee Profile & Contract (substantive position, grade, work unit)
            rec._revert_to_substantive_position()

            # 2. Cancel / Prorate future scheduled monthly payouts & clear contract allowance
            rec._cancel_or_prorate_payouts(rev_d)

            # 4. Update acting history record end date to rev_d and record return in hr.job.history
            emp = rec.employee_name or rec.acting_employee
            orig_pos = rec.current_job_position
            substantive_grade = rec.job_grade.id if rec.job_grade else (emp.job_grade.id if emp and emp.job_grade else False)
            if emp and 'hr.job.history' in self.env:
                acting_pos_id = rec.acting_position.id if rec.acting_position else (rec.acting_job_position.id if rec.acting_job_position else False)
                try:
                    # A. Update existing acting assignment job history record end date to rev_d
                    # so that the duration is counted up to the terminated date instead of the initial end date
                    hist_domain = [
                        ('employee_id', '=', emp.id),
                        ('reason_for_change', '=', 'acting_role'),
                    ]
                    if rec.delegation_id:
                        hist_domain = [('delegation_id', '=', rec.delegation_id.id)]
                    elif acting_pos_id:
                        hist_domain.append(('to_job_id', '=', acting_pos_id))
                    acting_hist = self.env['hr.job.history'].sudo().search(hist_domain, order='id desc', limit=1)
                    if acting_hist:
                        hist_end = max(acting_hist.job_history_start_date, rev_d) if acting_hist.job_history_start_date else rev_d
                        acting_hist.sudo().write({
                            'job_history_end_date': hist_end,
                        })

                    # B. Record return movement to substantive position (not needed for delegation-linked roles)
                    if not rec.delegation_id:
                        self.env['hr.job.history'].sudo().create({
                            'employee_id': emp.id,
                            'from_job_id': acting_pos_id,
                            'to_job_id': orig_pos.id if orig_pos else False,
                            'from_grade_id': substantive_grade,
                            'to_grade_id': substantive_grade,
                            'from_operating_unit_id': rec.requesting_operating_unit.id if rec.requesting_operating_unit else False,
                            'to_operating_unit_id': rec.current_work_unit.id if rec.current_work_unit else False,
                            'job_history_start_date': rev_d,
                            'reason_for_change': 'acting_role',
                            'reason_for_movement': 'acting_termination',
                            'remarks': _("Acting assignment revoked/terminated on %s. Reason: %s") % (rev_d, reason or _("N/A")),
                        })
                except Exception as e:
                    _logger.warning("Failed to update/create job history on acting revocation: %s", e)

            # 5. Synchronize linked Service Request if present
            sr = rec.service_request_id or (
                self.env['employee.service.request'].sudo().search([('reference', '=', rec.sr_ref)], limit=1)
                if rec.sr_ref else False
            )
            if sr:
                try:
                    existing_comments = sr.sr_comments or ""
                    revocation_note = _("\n[Acting Role Revoked on %s: %s]") % (rev_d, reason or _("N/A"))
                    sr_vals = {
                        'sr_comments': (existing_comments + revocation_note).strip(),
                    }
                    if sr.acting_end_date != bounded_end:
                        sr_vals['acting_end_date'] = bounded_end
                    sr.sudo().with_context(syncing_end_date=True).write(sr_vals)
                except Exception:
                    pass

            # 6. Update record state, date, reason, and set end_date to bounded_end
            rec.with_context(syncing_end_date=True).write({
                'state': 'revoked',
                'status': 'revoked',
                'end_date': bounded_end,
                'revoked_date': rev_d,
                'revocation_reason': reason,
                'revoked_by_user_id': self.env.user.id,
            })

            # 6b. Synchronize linked Delegation Request end_date, duration, and state when revoked here
            if rec.delegation_id and rec.delegation_id.state != 'cancelled':
                deleg = rec.delegation_id.sudo()
                del_end = bounded_end
                if deleg.start_date and del_end < deleg.start_date:
                    del_end = deleg.start_date
                if deleg.end_date and del_end > deleg.end_date:
                    del_end = deleg.end_date
                deleg.with_context(skip_delegation_sync=True).write({
                    'state': 'cancelled',
                    'active': False,
                    'end_date': del_end,
                    'cancellation_date': rev_d,
                    'cancellation_reason': reason,
                    'cancelled_by_id': self.env.user.id,
                })
                deleg._sync_delegation_hierarchy()

            # 7. Notify stakeholders
            ref, emp_name, vacant_pos, unit = rec._get_summary_info()
            revoke_msg = (
                f"Acting / Supplementary Role Revoked\n\n"
                f"• Reference: {ref}\n"
                f"• Employee: {emp_name}\n"
                f"• Acting Position: {vacant_pos}\n"
                f"• Effective Revocation Date: {rev_d}\n"
                f"• Reason: {reason or 'N/A'}\n"
                f"• Revoked By: {self.env.user.name}\n\n"
                f"The employee has reverted to their substantive position and all acting allowances and benefits have been removed."
            )
            try:
                recipients = set(rec._get_stakeholder_partners() + rec._get_hr_partners())
                rec._send_stage_notification(recipients, f"Supplementary Role Revoked: {ref}", revoke_msg)
            except Exception:
                pass

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Acting Role Revoked'),
                'message': _('Acting role has been revoked. Allowances/benefits removed and employee reverted to substantive position.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            }
        }

    def action_print_acting_termination_letter(self):
        self.ensure_one()
        if self.state != 'revoked':
            raise UserError(_("You can only print the Termination Letter once the acting role is revoked."))
        return self.env.ref('hr_employee_custom.action_acting_termination').report_action(self)

    def get_termination_letter_cc_list(self):
        """Build CC recipient list for Acting Termination Letter:
        1. IT - Security Management Directorate
        2. Current branch / work unit of the employee
        3. Respective parent unit work unit (only for out-of-head-office units; head office units do NOT add parent unit)
        """
        self.ensure_one()
        cc_items = []

        # 1. IT - Security Management Directorate
        it_sec = self.env['operating.unit'].sudo().search([
            ('name', 'ilike', 'IT Security Management Directorate')
        ], limit=1)
        if it_sec:
            cc_items.append(it_sec.name)
        else:
            cc_items.append("IT - Security Management Directorate")

        # 2. Current branch / work unit of the employee
        emp = self.employee_name or self.acting_employee
        current_unit = self.current_work_unit or (emp.default_operating_unit_id if emp else False) or self.requesting_operating_unit

        if current_unit:
            cc_items.append(current_unit.name)

            # Check if current work unit is Head Office
            is_head_office = (
                current_unit.work_unit_type == 'head_office' or
                'head office' in (current_unit.name or '').lower()
            )

            # If out of head office, add its respective parent unit work unit
            if not is_head_office and current_unit.parent_unit:
                parent_name = current_unit.parent_unit.name
                if parent_name and parent_name not in cc_items:
                    cc_items.append(parent_name)

        # 3. If acting work unit was different, also include it if not present
        if self.requesting_operating_unit and self.requesting_operating_unit != current_unit:
            req_unit = self.requesting_operating_unit
            if req_unit.name not in cc_items:
                cc_items.append(req_unit.name)
            is_req_ho = (
                req_unit.work_unit_type == 'head_office' or
                'head office' in (req_unit.name or '').lower()
            )
            if not is_req_ho and req_unit.parent_unit and req_unit.parent_unit.name not in cc_items:
                cc_items.append(req_unit.parent_unit.name)

        # 4. Any manually selected cc_workunits from the form
        if self.cc_workunits:
            for extra in self.cc_workunits:
                if extra.name and extra.name not in cc_items:
                    cc_items.append(extra.name)

        # Deduplicate while preserving order
        unique_cc = []
        for c in cc_items:
            if c and c not in unique_cc:
                unique_cc.append(c)

        return unique_cc

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('reference') or vals.get('reference') == _('New'):
                vals['reference'] = self.env['ir.sequence'].next_by_code('supplementary.role') or _('New')
            emp_id = vals.get('employee_name') or vals.get('acting_employee')
            if emp_id:
                emp = self.env['hr.employee'].browse(emp_id)
                if emp.job_grade:
                    if not vals.get('job_grade'):
                        vals['job_grade'] = emp.job_grade.id
                    # For supplementary role, acting job grade must be taken from the current grade of employee
                    vals['job_grade1'] = emp.job_grade.id
        return super().create(vals_list)

    def write(self, vals):
        res = super().write(vals)
        if ('end_date' in vals or 'duration' in vals or 'start_date' in vals) and not self.env.context.get('syncing_end_date'):
            for rec in self:
                sr = rec.service_request_id or (self.env['employee.service.request'].sudo().search([('reference', '=', rec.sr_ref)], limit=1) if rec.sr_ref else False)
                if sr and sr.acting_end_date != rec.end_date:
                    sr.sudo().with_context(syncing_end_date=True).write({'acting_end_date': rec.end_date})
        recompute_keys = {'start_date', 'duration', 'end_date', 'first_month', 'second_month', 'third_month', 'more_than_four'}
        if recompute_keys.intersection(vals.keys()):
            for rec in self:
                if rec.is_managerial and rec.state == 'approved':
                    rec._compute_and_apply_managerial_benefits()
        for rec in self:
            emp = rec.employee_name or rec.acting_employee
            if emp and emp.job_grade:
                updates = {}
                if not rec.job_grade or rec.job_grade != emp.job_grade:
                    updates['job_grade'] = emp.job_grade.id
                if not rec.job_grade1 or rec.job_grade1 != emp.job_grade:
                    updates['job_grade1'] = emp.job_grade.id
                if updates:
                    super(Supplementary_details, rec).write(updates)
        return res

    def approve(self):
        self._check_no_active_approved_acting()
        for rec in self:
            if rec.is_managerial:
                rec._compute_and_apply_managerial_benefits()
            # Record acting role in hr.job.history cleanly via ORM
            emp = rec.employee_name or rec.acting_employee
            substantive_grade = rec.job_grade.id if rec.job_grade else (emp.job_grade.id if emp and emp.job_grade else False)
            if emp:
                try:
                    self.env['hr.job.history'].sudo().create({
                        'employee_id': emp.id,
                        'from_job_id': emp.job_position.id if emp.job_position else False,
                        'to_job_id': rec.acting_position.id if rec.acting_position else (rec.acting_job_position.id if rec.acting_job_position else False),
                        'from_grade_id': substantive_grade,
                        'to_grade_id': substantive_grade,
                        'from_operating_unit_id': emp.default_operating_unit_id.id if emp.default_operating_unit_id else False,
                        'to_operating_unit_id': rec.requesting_operating_unit.id if rec.requesting_operating_unit else False,
                        'job_history_start_date': rec.start_date,
                        'job_history_end_date': rec.end_date,
                        'reason_for_change': 'acting_role',
                    })
                except Exception as e:
                    _logger.warning("Failed to create acting job history for employee %s: %s", emp.id, e)
            rec._apply_acting_position_to_employee()

            rec.state = "approved"
            rec.status = "approved"

            ref, emp_name, vacant_pos, unit = rec._get_summary_info()
            start_date = rec.start_date.strftime('%Y-%m-%d') if rec.start_date else 'N/A'
            end_date = rec.end_date.strftime('%Y-%m-%d') if rec.end_date else 'N/A'

            appr_msg = (
                f"Dear Colleague,\n\n"
                f"Supplementary / Acting Role assignment {ref} has been APPROVED.\n\n"
                f"• Employee: {emp_name}\n"
                f"• Acting Position: {vacant_pos}\n"
                f"• Start Date: {start_date}\n"
                f"• End Date: {end_date}\n\n"
                f"The acting position history has been activated in the employee profile."
            )
            recipients = set(rec._get_acting_notification_partners())
            rec._send_stage_notification(recipients, f"Supplementary Role Approved: {ref}", appr_msg)

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Supplementary Role Approved'),
                'message': _('Supplementary Role approved and notifications sent to all stakeholders.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def populate_benefits(self):
        for rec in self:
            rec.state = "populate_benefits"

            ref, emp_name, vacant_pos, unit = rec._get_summary_info()

            ben_msg = (
                f"Dear Colleague,\n\n"
                f"Benefits have been populated for Supplementary Role {ref} "
                f"({emp_name} acting as {vacant_pos}).\n\n"
                f"Please proceed to calculate Allowance Payouts."
            )
            recipients = set(rec._get_stakeholder_partners() + rec._get_hr_partners())
            rec._send_stage_notification(recipients, f"Supplementary Role Benefits Populated: {ref}", ben_msg)

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Benefits Populated'),
                'message': _('Benefits populated successfully and notifications sent.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }

    def populate_acting_Allowance(self):
        for rec in self:
            rec.state = "populate_acting_Allowance"

            ref, emp_name, vacant_pos, unit = rec._get_summary_info()

            allow_msg = (
                f"Dear Colleague,\n\n"
                f"Acting Allowance Payouts have been computed for Supplementary Role {ref} "
                f"({emp_name} acting as {vacant_pos}).\n\n"
                f"The request is ready for final Approval."
            )
            recipients = set(rec._get_stakeholder_partners() + rec._get_hr_partners())
            rec._send_stage_notification(recipients, f"Supplementary Role Allowance Computed: {ref}", allow_msg)

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Allowance Payouts Computed'),
                'message': _('Allowance payouts populated successfully and notifications sent.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            }
        }


class job_multi_record(models.Model):
    _name = "hr.supplementary.salary"
    _description = "Supplementary Salary Details"
    _rec_name = "internal_name"
    supplementary_id2 = fields.Many2one('supplementary.role', string="Salary", help='Select corresponding Salary')
    internal_name = fields.Char(string='Internal Name', help='Internal Name')
    old_value = fields.Float("Old Value")
    new_value = fields.Float("New Value")

class job_multi_record_payout(models.Model):
    _name = "hr.supplementary.payout"
    _description = "Supplementary Salary Payout"
    _order = "period_start_date asc, start_date asc, id asc"

    supplementary_id3 = fields.Many2one('supplementary.role', string="Acting / Supplementary Role", help='Select corresponding Acting / Supplementary Role', ondelete='cascade')
    employee_id = fields.Many2one(
        'hr.employee',
        string="Employee",
        compute="_compute_employee_and_refs",
        store=True,
        index=True,
    )
    acting_reference = fields.Char(
        string="Request Reference",
        compute="_compute_employee_and_refs",
        store=True,
    )
    hr_period_id = fields.Integer(string="Period Id", index=True)
    hr_period_name = fields.Char(string="Payroll Period")
    payment_date = fields.Date(string="Payroll Payment Date")
    period_start_date = fields.Date(string="Period Start Date")
    period_end_date = fields.Date(string="Period End Date")
    start_date = fields.Date(string="Effective Start Date")
    end_date = fields.Date(string="Effective End Date")
    effective_days = fields.Integer(string="Eligible Days")
    factor = fields.Float(string="Effective Rate")
    monthly_allowance_basis = fields.Float(string="Monthly Allowance Base")
    daily_allowance = fields.Float(string="Daily Allowance", digits=(16, 4))
    rate_summary = fields.Char(string="Rate Breakdown")
    payout_value = fields.Float("Final Payable Allowance")
    status = fields.Boolean("Active", default=True)
    line_ids = fields.One2many('hr.supplementary.payout.line', 'payout_id', string="Segment Breakdown")

    @api.depends(
        'supplementary_id3', 'supplementary_id3.employee_name', 'supplementary_id3.acting_employee',
        'supplementary_id3.reference', 'supplementary_id3.sr_ref', 'supplementary_id3.delegation_id',
        'supplementary_id3.delegation_id.name',
    )
    def _compute_employee_and_refs(self):
        for rec in self:
            sup = rec.supplementary_id3
            emp = (sup.employee_name or sup.acting_employee) if sup else False
            rec.employee_id = emp.id if emp else False
            if sup:
                rec.acting_reference = (
                    (sup.delegation_id.name if sup.delegation_id else False)
                    or sup.sr_ref
                    or sup.reference
                    or ''
                )
            else:
                rec.acting_reference = ''


class HrSupplementaryPayoutLine(models.Model):
    _name = "hr.supplementary.payout.line"
    _description = "Acting Allowance Segment Audit Line"
    _order = "segment_start_date asc, id asc"

    payout_id = fields.Many2one('hr.supplementary.payout', string="Payroll Payout", required=True, ondelete='cascade', index=True)
    acting_month_index = fields.Integer(string="Acting Month #")
    segment_start_date = fields.Date(string="Segment Start", required=True)
    segment_end_date = fields.Date(string="Segment End", required=True)
    eligible_days = fields.Integer(string="Eligible Days")
    allowance_rate = fields.Float(string="Allowance Rate")
    monthly_base = fields.Float(string="Monthly Base")
    daily_rate = fields.Float(string="Daily Allowance", digits=(16, 4))
    segment_amount = fields.Float(string="Proportional Amount")

class SupplementaryDelegation(models.Model):
    _name = "supplementary.delegation.team"
    _description = "Supplementary Delegation Team"

    role = fields.Selection([("chair_person", "Chair Person"), ("member", "Member"), ("secretary", "Secretary"),
                             ("member_secretary", "Member & Secretary")], string="Role")
    employee_name = fields.Many2one("res.users", string="Employee Name")
    operating_unit = fields.Char(string="Operating Unit", related="employee_name.employee_id.default_operating_unit_id.name")
    status = fields.Selection([("active", "Active"), ("unavailable", "Un Available")], string="status")
    alternate_committee_member = fields.Many2one("res.users", string="Alternate Approver")
    alter_operating_unit = fields.Char(string="Alt. Operating Unit",
                                       related="alternate_committee_member.employee_id.default_operating_unit_id.name")
    approve = fields.Boolean(string="Approve", readonly=True)
    supp_role_del_id = fields.Many2one("supplementary.role", string="Supplementary Delegation Team")


class HrEmployeeSupplementaryInherit(models.Model):
    _inherit = 'hr.employee'

    supplementary_count = fields.Integer(
        string='Supplementary Count',
        compute='_compute_supplementary_count',
    )

    def _compute_supplementary_count(self):
        for employee in self:
            employee.supplementary_count = self.env['supplementary.role'].search_count(
                [('employee_name', '=', employee.id)]
            )
