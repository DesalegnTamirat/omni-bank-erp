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
    payment_date_start = fields.Date(
        string="Payment Date Start",
        compute="_compute_payment_date_start",
        store=True,
        readonly=True,
        help="Payment start date for acting employee, which begins after 30 days from the acting start date."
    )
    end_date = fields.Date("End Date")
    status = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Submitted'),
        ('under_review', 'Under Review'),
        ('approved', 'Approved'),
        ('revoked', 'Revoked'),
    ], string="Status", default='draft', compute='_compute_status', store=True)
    first_month = fields.Float('First month', default=0.00)
    second_month = fields.Float('Second Month', default=0.25)
    third_month = fields.Float('Third Month', default=0.25)
    more_than_four = fields.Float('More Than Four', default=0.50)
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
        help="True when suggested employee basic salary is greater than or equal to replaced employee basic salary."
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

    @api.constrains('start_date', 'end_date')
    def _check_acting_duration(self):
        for rec in self:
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
            employees = [e for e in (rec.employee_name, rec.acting_employee) if e]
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
            if rec.create_uid and rec.create_uid.partner_id:
                partners.add(rec.create_uid.partner_id.id)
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
            # 1. Requestor
            if rec.create_uid and rec.create_uid.partner_id:
                partners.add(rec.create_uid.partner_id.id)
            if rec.acting_employee and rec.acting_employee.user_id and rec.acting_employee.user_id.partner_id:
                partners.add(rec.acting_employee.user_id.partner_id.id)
            elif rec.acting_employee and rec.acting_employee.work_contact_id:
                partners.add(rec.acting_employee.work_contact_id.id)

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

    @api.depends('acting_position', 'acting_position.employee_category', 'acting_job_position', 'acting_job_position.employee_category', 'job_category1')
    def _compute_is_managerial(self):
        for rec in self:
            job = rec.acting_position or rec.acting_job_position
            is_mgr = False
            if job:
                if hasattr(job, 'employee_category') and job.employee_category:
                    cat_str = str(job.employee_category).strip().lower()
                    if 'managerial' in cat_str and 'non' not in cat_str:
                        is_mgr = True
                elif hasattr(job, 'is_managerial'):
                    is_mgr = bool(job.is_managerial)
                elif hasattr(job, 'name') and job.name:
                    jname = job.name.lower()
                    if any(k in jname for k in ['manager', 'director', 'chief', 'head', 'vice president', 'president']):
                        is_mgr = True
            elif rec.job_category1:
                cat_str = (rec.job_category1.name if hasattr(rec.job_category1, 'name') else str(rec.job_category1)).lower()
                if 'managerial' in cat_str and 'non' not in cat_str:
                    is_mgr = True
            rec.is_managerial = is_mgr

    def _auto_compute_managerial_benefits(self):
        pass

    def action_submit(self):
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

    def _compute_and_apply_managerial_benefits(self):
        """Calculates and records Acting Allowance Benefits for Managerial acting roles upon Approval.
        Policy Rules:
        1. If Basic Salary of Replaced Employee > Basic Salary of Suggested Employee:
           - Difference = Replaced Salary - Suggested Salary
           - Month 1: Free / No payment (0.00)
           - Months 2 & 3: 25% of difference each
           - Remaining Months (Month 4+): 50% of difference each
        2. If Basic Salary of Suggested Employee >= Basic Salary of Replaced Employee:
           - Payout basis = 1 Step Increment of the target position's job grade
           - Month 1: Free / No payment (0.00)
           - Months 2 & 3: 25% of 1 Step Increment each
           - Remaining Months (Month 4+): 50% of 1 Step Increment each
        """
        for rec in self:
            if not rec.is_managerial:
                continue

            sr = rec.service_request_id or (
                self.env['employee.service.request'].sudo().search([('reference', '=', rec.sr_ref)], limit=1)
                if rec.sr_ref else False
            )

            # 1. Resolve Replaced Employee Basic Salary
            replaced_salary = 0.0
            if sr and sr.replaced_salary:
                replaced_salary = float(sr.replaced_salary)
            elif rec.acting_basic:
                replaced_salary = float(rec.acting_basic)
            elif sr and sr.replaced_employee_id:
                if hasattr(sr.replaced_employee_id, 'get_experience_letter_salary_info'):
                    replaced_salary = float(sr.replaced_employee_id.get_experience_letter_salary_info().get('amount', 0.0))
            elif rec.delegation_id and rec.delegation_id.employee_id:
                delegator = rec.delegation_id.employee_id.sudo()
                if hasattr(delegator, 'get_experience_letter_salary_info'):
                    replaced_salary = float(delegator.get_experience_letter_salary_info().get('amount', 0.0))

            # 2. Resolve Suggested Employee Basic Salary
            suggested_salary = 0.0
            emp = rec.employee_name or rec.acting_employee or (sr.suggested_employee_id if sr else False)
            if sr and sr.suggested_salary:
                suggested_salary = float(sr.suggested_salary)
            elif rec.existing_basic:
                suggested_salary = float(rec.existing_basic)
            elif emp and hasattr(emp, 'get_experience_letter_salary_info'):
                suggested_salary = float(emp.get_experience_letter_salary_info().get('amount', 0.0))

            # 3. Resolve Current Grade of Suggested Employee & 1 Step Increment
            current_grade = False
            if emp and emp.job_grade:
                current_grade = emp.job_grade
            elif rec.job_grade:
                current_grade = rec.job_grade
            elif rec.job_grade1:
                current_grade = rec.job_grade1
            elif sr and sr.suggested_employee_id and sr.suggested_employee_id.job_grade:
                current_grade = sr.suggested_employee_id.job_grade

            one_step_increment = 0.0
            if current_grade:
                # Priority A: Grade increments table
                if hasattr(current_grade, 'increment_id') and current_grade.increment_id:
                    inc_row = current_grade.increment_id[0]
                    if inc_row.amount_1 and current_grade.base_salary:
                        one_step_increment = round(float(inc_row.amount_1) - float(current_grade.base_salary), 2)
                    elif inc_row.amount_2 and inc_row.amount_1:
                        one_step_increment = round(float(inc_row.amount_2) - float(inc_row.amount_1), 2)
                # Priority B: Base salary * (salary_factor - 1.0)
                if not one_step_increment and current_grade.base_salary and current_grade.salary_factor and current_grade.salary_factor > 1.0:
                    one_step_increment = round(float(current_grade.base_salary) * (float(current_grade.salary_factor) - 1.0), 2)

            # Fallback for one step increment using employee contract factor if not defined on grade
            if not one_step_increment and emp:
                c = self.env['hr.version'].sudo().search([('employee_id', '=', emp.id), ('state', '=', 'open')], limit=1)
                if c and c.wage and c.factor and c.factor > 1.0:
                    one_step_increment = round(float(c.wage) * (float(c.factor) - 1.0), 2)

            # 4. Determine Allowance Basis & Flags
            is_step_basis = bool(suggested_salary and replaced_salary and suggested_salary >= replaced_salary)
            if not is_step_basis:
                acting_diff = round(max(0.0, replaced_salary - suggested_salary), 2)
                basic_diff = acting_diff
                step_increment_val = 0.0
            else:
                acting_diff = one_step_increment
                basic_diff = 0.0
                step_increment_val = one_step_increment

            rec.acting_basic = replaced_salary
            rec.existing_basic = suggested_salary
            rec.base_salary = suggested_salary
            rec.basic_difference = basic_diff
            rec.step_increment_value = step_increment_val
            rec.acting_basic_per_month = acting_diff
            rec.is_step_increment_applicable = is_step_basis

            # 5. Generate Monthly Payout Schedule
            start_date = rec.start_date or fields.Date.today()
            end_date = rec.end_date or (start_date + relativedelta(months=1))
            if end_date <= start_date:
                end_date = start_date + relativedelta(months=1)

            # Unlink any previous payouts (line_unlink avoids audit_trail blocking child regeneration)
            rec.supplementary_payouts.with_context(line_unlink=True).unlink()

            payout_vals = []
            curr_start = start_date
            month_idx = 1

            while curr_start < end_date:
                next_start = min(curr_start + relativedelta(months=1), end_date)
                period_end = next_start if next_start == end_date else (next_start - timedelta(days=1))
                days = (period_end - curr_start).days + 1

                # Payout factor progression (same policy whether difference or 1-step increment):
                # Month 1: 0% (free / no payment)
                # Months 2 & 3: 25% of allowance basis
                # Month 4 onwards: 50% of allowance basis
                if month_idx == 1:
                    factor = 0.00
                elif month_idx in (2, 3):
                    factor = 0.25
                else:
                    factor = 0.50
                payout_amt = round(acting_diff * factor, 2)

                payout_vals.append((0, 0, {
                    'hr_period_name': f"Month {month_idx} ({curr_start.strftime('%b %d')} - {period_end.strftime('%b %d, %Y')})",
                    'start_date': curr_start,
                    'end_date': period_end,
                    'effective_days': days,
                    'factor': factor,
                    'payout_value': payout_amt,
                    'status': True,
                }))

                if next_start == end_date:
                    break
                curr_start = next_start
                month_idx += 1

            rec.supplementary_payouts = payout_vals
            _logger.info("Managerial Acting Benefits computed for %s: basis=%s (%s), payouts=%d",
                         rec.reference, acting_diff,
                         'difference' if replaced_salary > suggested_salary else '1_step',
                         len(payout_vals))

    def action_approve(self):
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

        emp_email = (emp.work_email or (emp.user_id.email if emp.user_id else False) or (emp.user_id.partner_id.email if (emp.user_id and emp.user_id.partner_id) else False)) if emp else False
        mgr_email = (mgr.work_email or (mgr.user_id.email if mgr.user_id else False) or (mgr.user_id.partner_id.email if (mgr.user_id and mgr.user_id.partner_id) else False)) if mgr else False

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
        if emp and emp.user_id and emp.user_id.partner_id:
            recipients_pids.append(emp.user_id.partner_id.id)
        if mgr and mgr.user_id and mgr.user_id.partner_id and mgr.user_id.partner_id.id not in recipients_pids:
            recipients_pids.append(mgr.user_id.partner_id.id)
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

        if (self.employee_name or self.acting_employee) and self.acting_position:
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

        if (self.employee_name or self.acting_employee) and self.acting_position:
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
        target_grade = self.acting_position.grade if (self.acting_position and self.acting_position.grade) else (self.acting_job_position.grade if (self.acting_job_position and self.acting_job_position.grade) else False)
        if emp_grade and target_grade and hasattr(emp_grade, 'is_eligible_acting_grade'):
            if not emp_grade.is_eligible_acting_grade(target_grade):
                curr_code = emp_grade.grade_name or emp_grade.grade_code
                tgt_code = target_grade.grade_name or target_grade.grade_code
                curr_num = emp_grade.get_grade_level_num() if hasattr(emp_grade, 'get_grade_level_num') else 0
                tgt_num = target_grade.get_grade_level_num() if hasattr(target_grade, 'get_grade_level_num') else 0
                msg = _(
                    "Acting Sequence Rule Notice:\n\n"
                    "Employee '%(emp)s' holds %(curr)s (Level %(cl)s), "
                    "which does NOT match the acting sequence for Grade %(tgt)s (Level %(tl)s).\n\n"
                    "Under the Acting Sequence Rules, acting is restricted to the next progression grade(s) "
                    "(e.g., VI ➔ VII/VIII, VII & VIII ➔ IX, IX ➔ X/XI, X ➔ XI/XII). "
                    "Assignments to lower, equal, or multi-step higher grades violate policy."
                ) % {
                    'emp': self.employee_name.name if self.employee_name else '',
                    'curr': curr_code,
                    'cl': curr_num,
                    'tgt': tgt_code,
                    'tl': tgt_num,
                }
                return {
                    'warning': {
                        'title': _("Acting Sequence Warning"),
                        'message': msg,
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
            target_grade = rec.acting_position.grade if (rec.acting_position and rec.acting_position.grade) else (rec.acting_job_position.grade if (rec.acting_job_position and rec.acting_job_position.grade) else False)
            if emp_grade and target_grade and hasattr(emp_grade, 'is_eligible_acting_grade'):
                if not emp_grade.is_eligible_acting_grade(target_grade):
                    curr_code = emp_grade.grade_name or emp_grade.grade_code
                    tgt_code = target_grade.grade_name or target_grade.grade_code
                    curr_num = emp_grade.get_grade_level_num() if hasattr(emp_grade, 'get_grade_level_num') else 0
                    tgt_num = target_grade.get_grade_level_num() if hasattr(target_grade, 'get_grade_level_num') else 0
                    raise ValidationError(_(
                        "Invalid Acting Assignment Sequence!\n\n"
                        "Employee '%(emp)s' has substantive Grade %(curr)s (Level %(cl)s), "
                        "which cannot act in vacant position Grade %(tgt)s (Level %(tl)s).\n\n"
                        "The Acting Sequence Rule permits upward progression to any higher job grade up to a maximum of 4 job grades difference "
                        "(e.g., Grade VI can act in Grade VII, VIII, IX, or X). "
                        "Assigning to equal, lower, or more than 4 grades higher is strictly prohibited."
                    ) % {
                        'emp': rec.employee_name.name if rec.employee_name else '',
                        'curr': curr_code,
                        'cl': curr_num,
                        'tgt': tgt_code,
                        'tl': tgt_num,
                    })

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
        """Clear active contract acting allowance and cancel/prorate scheduled monthly payouts from rev_date."""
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
            unstarted_payouts = self.env['hr.supplementary.payout']
            for payout in rec.supplementary_payouts:
                if not payout.start_date:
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
                        prorated_days = max(0, (rev_d - payout.start_date).days)
                        total_days = (payout.end_date - payout.start_date).days + 1
                        prorated_val = round((payout.payout_value / total_days) * prorated_days, 2) if total_days > 0 else 0.0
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
        if 'end_date' in vals and not self.env.context.get('syncing_end_date'):
            for rec in self:
                sr = rec.service_request_id or (self.env['employee.service.request'].sudo().search([('reference', '=', rec.sr_ref)], limit=1) if rec.sr_ref else False)
                if sr and sr.acting_end_date != rec.end_date:
                    sr.sudo().with_context(syncing_end_date=True).write({'acting_end_date': rec.end_date})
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
        for rec in self:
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
    supplementary_id3 = fields.Many2one('supplementary.role', string="Salary", help='Select corresponding Salary')
    hr_period_id = fields.Integer(string="Period Id")
    hr_period_name = fields.Char(string="Payroll Period ")
    start_date = fields.Date(string="Start Date")
    end_date = fields.Date(string="End Date")
    effective_days = fields.Integer(string="Effective Days")
    factor = fields.Float(string="Factor")
    payout_value = fields.Float("Payout")
    status = fields.Boolean("Status")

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
