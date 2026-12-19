# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError


class SupervisorFeedback(models.Model):
    _name = 'supervisor.feedback'
    _description = 'PMS Supervisor Feedback'
    _order = 'feedback_date desc, sequence_no desc, id desc'
    _inherit = ['mail.thread', 'mail.activity.mixin']

    sequence_no = fields.Integer(
        string='No.',
        readonly=True,
        copy=False,
        default=0,
    )
    name = fields.Char(
        string='Reference',
        compute='_compute_name',
        store=True,
    )
    employee_id = fields.Many2one(
        'hr.employee',
        string='Employee Full Name',
        required=True,
        index=True,
        tracking=True,
    )
    allowed_employee_ids = fields.Many2many(
        'hr.employee',
        compute='_compute_allowed_employee_ids',
        string='Allowed Employees',
    )
    employee_identification = fields.Char(
        string='Employee ID',
        compute='_compute_employee_details',
        store=True,
        readonly=True,
    )
    operating_unit_id = fields.Many2one(
        'operating.unit',
        string='Work Unit',
        compute='_compute_employee_details',
        store=True,
        readonly=False,
        index=True,
        tracking=True,
    )
    job_id = fields.Many2one(
        'hr.job',
        string='Current Job Position',
        compute='_compute_employee_details',
        store=True,
        readonly=False,
        index=True,
        tracking=True,
    )
    supervisor_id = fields.Many2one(
        'hr.employee',
        string='Supervisor / Manager',
        default=lambda self: self.env.user.employee_id,
        readonly=True,
        index=True,
        tracking=True,
    )
    fiscal_year_id = fields.Many2one(
        'performance.fiscal.year',
        string='Fiscal Year',
        index=True,
        tracking=True,
        default=lambda self: self._default_fiscal_year_id(),
    )
    appraisal_period_id = fields.Many2one(
        'appraisal.period',
        string='Appraisal Period',
        index=True,
        tracking=True,
    )
    feedback_date = fields.Date(
        string='Feedback Date',
        required=True,
        default=fields.Date.context_today,
        tracking=True,
    )
    key_strengths = fields.Text(
        string='Key Strengths',
        required=True,
        tracking=True,
    )
    areas_for_improvement = fields.Text(
        string='Weaknesses / Areas for Improvement',
        required=True,
        tracking=True,
    )
    overall_recommendation = fields.Text(
        string='Overall Supervisor Recommendation',
        required=True,
        tracking=True,
    )
    strengths_reply = fields.Text(
        string='Employee Response on Strengths',
        tracking=True,
    )
    weaknesses_reply = fields.Text(
        string='Employee Response on Weaknesses',
        tracking=True,
    )
    recommendation_reply = fields.Text(
        string='Employee Response on Recommendations',
        tracking=True,
    )
    employee_reply_date = fields.Datetime(
        string='Employee Replied On',
        readonly=True,
        copy=False,
        tracking=True,
    )
    state = fields.Selection(
        [
            ('draft', 'Draft'),
            ('submitted', 'Submitted'),
            ('replied', 'Employee Replied'),
        ],
        string='Status',
        default='submitted',
        required=True,
        index=True,
        tracking=True,
    )
    can_edit = fields.Boolean(
        string='Can Edit Feedback',
        compute='_compute_can_edit',
    )
    is_target_employee = fields.Boolean(
        string='Is Target Employee',
        compute='_compute_reply_permissions',
    )
    can_reply = fields.Boolean(
        string='Can Reply to Feedback',
        compute='_compute_reply_permissions',
    )

    def _default_fiscal_year_id(self):
        today = fields.Date.context_today(self)
        fy = self.env['performance.fiscal.year'].search([
            ('active', '=', True),
            ('date_start', '<=', today),
            ('date_end', '>=', today),
        ], limit=1)
        if not fy:
            fy = self.env['performance.fiscal.year'].search(
                [('active', '=', True)], order='date_start desc', limit=1
            )
        return fy.id if fy else False

    @api.model_create_multi
    def create(self, vals_list):
        max_no = self.sudo().search([], order='sequence_no desc', limit=1).sequence_no or 0
        for vals in vals_list:
            if not vals.get('sequence_no'):
                max_no += 1
                vals['sequence_no'] = max_no
        return super().create(vals_list)

    @api.depends('sequence_no', 'employee_id', 'appraisal_period_id', 'feedback_date')
    def _compute_name(self):
        for rec in self:
            emp_name = rec.employee_id.name or _('New Feedback')
            suffix = rec.appraisal_period_id.name or (
                str(rec.feedback_date) if rec.feedback_date else ''
            )
            prefix = f"FB-{rec.sequence_no:04d}" if rec.sequence_no else 'FB'
            parts = [p for p in [prefix, emp_name, suffix] if p]
            rec.name = ' - '.join(parts)

    @api.depends('employee_id')
    def _compute_employee_details(self):
        OperatingUnit = self.env['operating.unit'].sudo()
        for rec in self:
            emp = rec.sudo().employee_id
            if not emp:
                rec.employee_identification = False
                rec.operating_unit_id = False
                rec.job_id = False
                continue

            emp_code = (
                getattr(emp, 'employee_identification', False)
                or getattr(emp, 'identification_id', False)
                or getattr(emp, 'barcode', False)
                or str(emp.id)
            )
            rec.employee_identification = emp_code

            ou = OperatingUnit.search([('manager_id', '=', emp.id)], limit=1)
            if not ou and getattr(emp, 'default_operating_unit_id', False):
                ou = emp.default_operating_unit_id
            if not ou and getattr(emp, 'operating_unit_ids', False):
                ou = emp.operating_unit_ids[:1]
            if not ou and emp.department_id and getattr(emp.department_id, 'operating_unit_id', False):
                ou = emp.department_id.operating_unit_id
            rec.operating_unit_id = ou.id if ou else False

            job = emp.job_id or (emp.job_position if hasattr(emp, 'job_position') else False)
            rec.job_id = job.id if job else False

    def _is_global_feedback_admin(self):
        user = self.env.user
        return bool(
            user.has_group('performance_management.group_performance_admin')
            or user.has_group('performance_management.group_performance_hr')
            or user.has_group('performance_management.group_performance_planning')
            or user._is_admin()
        )

    def _get_subordinate_employees_domain(self):
        """Build domain matching employees whose parent_id (Manager) or coach_id (Coach) is the current user."""
        user = self.env.user
        user_emps = (user.sudo().employee_ids | user.sudo().employee_id).filtered(lambda e: e.id)
        if not user_emps:
            return [('id', '=', 0)]

        emp_ids = user_emps.ids
        return [
            ('active', '=', True),
            ('id', 'not in', emp_ids),
            '|',
            ('parent_id', 'in', emp_ids),
            ('coach_id', 'in', emp_ids),
        ]

    @api.depends('supervisor_id')
    @api.depends_context('uid')
    def _compute_allowed_employee_ids(self):
        Employee = self.env['hr.employee'].sudo()
        if (
            self.env.user.has_group('performance_management.group_performance_manager')
            or self._is_global_feedback_admin()
        ):
            emps = Employee.search(self._get_subordinate_employees_domain())
        else:
            emps = Employee.browse()
        for rec in self:
            rec.allowed_employee_ids = emps

    @api.depends('employee_id', 'supervisor_id', 'state')
    @api.depends_context('uid')
    def _compute_can_edit(self):
        user = self.env.user
        is_mgr = (
            user.has_group('performance_management.group_performance_manager')
            or self._is_global_feedback_admin()
        )
        user_emps = (user.sudo().employee_ids | user.sudo().employee_id).filtered(lambda e: e.id)
        for rec in self:
            if not is_mgr or rec.state == 'replied':
                rec.can_edit = False
            elif not rec.employee_id:
                rec.can_edit = True
            elif rec.employee_id in user_emps:
                rec.can_edit = False
            else:
                rec.can_edit = rec._is_employee_under_user(rec.employee_id, user_emps)

    @api.depends('employee_id', 'employee_id.user_id', 'state')
    @api.depends_context('uid')
    def _compute_reply_permissions(self):
        user = self.env.user
        user_emps = (user.sudo().employee_ids | user.sudo().employee_id).filtered(lambda e: e.id)
        user_emp_ids = set(user_emps.ids)
        for rec in self:
            emp = rec.sudo().employee_id
            is_target = bool(
                emp and (
                    (emp.user_id and emp.user_id.id == user.id)
                    or emp.id in user_emp_ids
                )
            )
            rec.is_target_employee = is_target
            rec.can_reply = bool(is_target and rec.state == 'submitted')

    def _is_employee_under_user(self, emp, user_emps):
        if not emp or not user_emps:
            return False
        user_emp_ids = set(user_emps.ids)
        if emp.id in user_emp_ids:
            return False

        return bool(
            (emp.parent_id and emp.parent_id.id in user_emp_ids)
            or (emp.coach_id and emp.coach_id.id in user_emp_ids)
        )

    @api.onchange('fiscal_year_id')
    def _onchange_fiscal_year_id(self):
        if self.fiscal_year_id:
            periods = self.fiscal_year_id.line_ids.mapped('appraisal_period')
            if periods:
                if self.appraisal_period_id and self.appraisal_period_id not in periods:
                    self.appraisal_period_id = False
                return {'domain': {'appraisal_period_id': [('id', 'in', periods.ids)]}}
        return {'domain': {'appraisal_period_id': []}}

    @api.constrains('employee_id')
    def _check_supervisor_subordinate_authority(self):
        if self.env.su:
            return
        user = self.env.user
        if not (
            user.has_group('performance_management.group_performance_manager')
            or self._is_global_feedback_admin()
        ):
            raise ValidationError(
                _("Only Managers can add or modify Supervisor Feedback.")
            )

        user_emps = (user.sudo().employee_ids | user.sudo().employee_id).filtered(lambda e: e.id)
        if not user_emps:
            raise ValidationError(
                _("You must have an associated HR Employee record to give feedback.")
            )

        for rec in self:
            emp = rec.sudo().employee_id
            if not emp:
                continue
            if emp in user_emps:
                raise ValidationError(
                    _("You cannot submit supervisor feedback for yourself.")
                )
            if not rec._is_employee_under_user(emp, user_emps):
                raise ValidationError(
                    _(
                        "Permission Denied: You can only give feedback to employees whose Coach or Manager in HR Employee is you. "
                        "Employee '%s' is not under your management."
                    ) % emp.name
                )

    def action_submit(self):
        for rec in self:
            if not self.env.su and not rec.can_edit:
                raise UserError(_("Only the employee's manager/coach can submit this feedback."))
            rec.state = 'submitted'

    def action_draft(self):
        for rec in self:
            if rec.state == 'replied':
                raise UserError(_("Feedback cannot be reset to draft after the employee has submitted a reply."))
            if not self.env.su and not rec.can_edit:
                raise UserError(_("Only the employee's manager/coach can reset this feedback to draft."))
            rec.state = 'draft'

    def action_submit_reply(self):
        for rec in self:
            if not self.env.su and not rec.is_target_employee:
                raise UserError(_("Only the target employee (%s) can reply to this feedback.") % (rec.employee_id.name or ''))
            if rec.state != 'submitted':
                raise UserError(_("You can only submit a reply when the feedback is in Submitted status."))

            missing = []
            if not (rec.strengths_reply or '').strip():
                missing.append(_("Employee Response on Strengths"))
            if not (rec.weaknesses_reply or '').strip():
                missing.append(_("Employee Response on Weaknesses"))
            if not (rec.recommendation_reply or '').strip():
                missing.append(_("Employee Response on Recommendations"))
            if missing:
                raise ValidationError(
                    _("Please provide your response for all feedback sections before submitting:\n- %s")
                    % "\n- ".join(missing)
                )

            now = fields.Datetime.now()
            rec.write({
                'state': 'replied',
                'employee_reply_date': now,
            })
            rec.message_post(
                body=_(
                    "<strong>%s</strong> has submitted an employee response covering Strengths, Weaknesses, and Recommendations."
                ) % (rec.employee_id.name or _('Employee'))
            )

    def write(self, vals):
        if self.env.su:
            return super().write(vals)

        employee_reply_fields = {'strengths_reply', 'weaknesses_reply', 'recommendation_reply'}
        system_reply_fields = {'state', 'employee_reply_date'}
        all_reply_fields = employee_reply_fields | {'employee_reply_date'}
        non_tracking_chatter_fields = {'message_main_attachment_id'}

        user_emps = (self.env.user.sudo().employee_ids | self.env.user.sudo().employee_id).filtered(lambda e: e.id)
        for rec in self:
            keys = set(vals.keys()) - non_tracking_chatter_fields
            if not keys:
                continue

            if rec.is_target_employee:
                if rec.state != 'submitted':
                    raise UserError(_("You can no longer edit your response after the feedback reply is finalized."))
                allowed_emp_keys = employee_reply_fields | system_reply_fields
                if not keys.issubset(allowed_emp_keys):
                    raise UserError(_("Employees can only edit their feedback response fields (Strengths, Weaknesses, Recommendations)."))
                if 'state' in vals:
                    if vals['state'] != 'replied':
                        raise UserError(_("Employees cannot change the feedback status to '%s'.") % vals['state'])
                    s_rep = (vals.get('strengths_reply') if 'strengths_reply' in vals else rec.strengths_reply) or ''
                    w_rep = (vals.get('weaknesses_reply') if 'weaknesses_reply' in vals else rec.weaknesses_reply) or ''
                    r_rep = (vals.get('recommendation_reply') if 'recommendation_reply' in vals else rec.recommendation_reply) or ''
                    if not (s_rep.strip() and w_rep.strip() and r_rep.strip()):
                        raise ValidationError(_("Please respond to Strengths, Weaknesses, and Recommendations before submitting your reply."))
                    if 'employee_reply_date' not in vals:
                        vals['employee_reply_date'] = fields.Datetime.now()
            else:
                if not rec._is_employee_under_user(rec.sudo().employee_id, user_emps):
                    raise UserError(_("Permission Denied: Only the employee's manager/coach or the target employee can update this record."))
                if keys & all_reply_fields:
                    raise UserError(_("Managers cannot edit the employee's response fields."))
                if rec.state == 'replied':
                    raise UserError(_("This feedback has already been replied to by the employee and cannot be modified."))

        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            for rec in self:
                if rec.is_target_employee:
                    raise UserError(_("Employees are not permitted to delete Supervisor Feedback records."))
                if rec.state == 'replied':
                    raise UserError(_("Supervisor Feedback with a submitted employee reply cannot be deleted."))
        return super().unlink()
