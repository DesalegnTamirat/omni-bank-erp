import logging
from datetime import date, timedelta
from markupsafe import Markup
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError, UserError

_logger = logging.getLogger(__name__)



class HrEmployee(models.Model):
    """Extend hr.employee with a helper used by the delegation visibility
    ir.rule (security/security_delegation.xml). Kept as a plain method
    (not a compute) so it can be called directly from a domain_force
    expression: user.env['hr.employee']._get_delegation_visible_employee_ids()
    """
    _inherit = 'hr.employee'

    def _get_delegated_subordinate_ids(self):
        if not self:
            return []
        today = fields.Date.today()
        active_delegations = self.env['hr.employee.delegation'].sudo().search([
            ('delegate_id', 'in', self.ids),
            ('state', '=', 'submitted'),
            ('start_date', '<=', today),
            ('end_date', '>=', today),
        ])
        if not active_delegations:
            return []
        delegators = active_delegations.mapped('employee_id')
        subs = self.env['hr.employee'].sudo().search([
            '|',
            ('coach_id', 'in', delegators.ids),
            ('parent_id', 'in', delegators.ids)
        ])
        return subs.ids

    def _get_delegation_visible_employee_ids(self):
        user = self.env.user
        emp = getattr(user, 'employee_id', False)
        if not emp and hasattr(user, 'employee_ids') and user.employee_ids:
            emp = user.employee_ids[0]

        Delegation = self.env['hr.employee.delegation'].sudo()
        visible_ids = set()

        if emp:
            visible_ids.add(emp.id)

            # Direct and recursive indirect subordinates/coachees of own employee
            direct_and_indirect = self.env['hr.employee'].sudo().search([
                '|',
                ('coach_id', '=', emp.id),
                ('parent_id', '=', emp.id)
            ])
            visible_ids.update(direct_and_indirect.ids)

            # Recursive subordinates traversing hierarchy downward
            current_level = direct_and_indirect
            visited = set(direct_and_indirect.ids)
            visited.add(emp.id)
            while current_level:
                sub_level = self.env['hr.employee'].sudo().search([
                    '|',
                    ('coach_id', 'in', current_level.ids),
                    ('parent_id', 'in', current_level.ids)
                ])
                new_subs = sub_level.filtered(lambda e: e.id not in visited)
                if not new_subs:
                    break
                visible_ids.update(new_subs.ids)
                visited.update(new_subs.ids)
                current_level = new_subs

            # Active delegations where this employee is acting as delegate
            today = fields.Date.today()
            active_as_delegate = Delegation.search([
                ('delegate_id', '=', emp.id),
                ('state', '=', 'submitted'),
                ('start_date', '<=', today),
                ('end_date', '>=', today),
            ])
            if active_as_delegate:
                delegating_managers = active_as_delegate.mapped('employee_id')
                visible_ids.update(delegating_managers.ids)
                # Delegated subordinates of active manager
                delegated_subs = self.env['hr.employee'].sudo().search([
                    '|',
                    ('coach_id', 'in', delegating_managers.ids),
                    ('parent_id', 'in', delegating_managers.ids)
                ])
                visible_ids.update(delegated_subs.ids)

            # Delegations pending/approved where this employee is the direct coach approver
            coach_delegations = Delegation.search([
                ('coach_id', '=', emp.id),
                ('state', 'in', ('pending_approval', 'submitted', 'rejected')),
            ])
            if coach_delegations:
                visible_ids.update(coach_delegations.mapped('employee_id').ids)
                visible_ids.update(coach_delegations.mapped('delegate_id').ids)

        visible_ids.discard(False)
        return list(visible_ids)








class HrEmployeeDelegation(models.Model):
    _name = "hr.employee.delegation"
    _description = "Manager Employee Delegation"
    _inherit = ['mail.thread', 'mail.activity.mixin', 'archive.mixin']
    _order = "id desc"
    _rec_name = "name"


    name = fields.Char(
        string="Reference",
        required=True,
        copy=False,
        readonly=True,
        default=lambda self: _('Draft'),
        tracking=True
    )

    employee_id = fields.Many2one(
        'hr.employee',
        string="Manager / Delegator",
        required=True,
        default=lambda self: self._default_employee_id(),
        tracking=True
    )
    manager_job_id = fields.Many2one(
        'hr.job',
        string="Job Position",
        related="employee_id.job_position",
        compute_sudo=True,
        readonly=True
    )
    manager_department_id = fields.Many2one(
        'hr.department',
        string="Department",
        related="employee_id.department_id",
        compute_sudo=True,
        readonly=True
    )
    coach_id = fields.Many2one(
        'hr.employee',
        string="Direct Coach",
        compute="_compute_coach_id",
        store=True,
        compute_sudo=True,
        readonly=True,
        tracking=True,
        help="Direct coach of the requesting employee who must approve or reject this delegation request."
    )
    delegated_position_id = fields.Many2one(
        'hr.job',
        string="Delegated Position",
        compute="_compute_delegated_org_details",
        store=True,
        compute_sudo=True,
        readonly=True,
    )
    delegated_operating_unit_id = fields.Many2one(
        'operating.unit',
        string="Delegated Operating Unit",
        compute="_compute_delegated_org_details",
        store=True,
        compute_sudo=True,
        readonly=True,
    )

    absence_reason = fields.Char(
        string="Reason for Absence",
        help="Reason or details for delegation (e.g. Mission, Training, Leave)",
        tracking=True
    )
    start_date = fields.Date(
        string="Start Date",
        required=True,
        default=fields.Date.context_today,
        tracking=True
    )
    end_date = fields.Date(
        string="End Date",
        compute="_compute_end_date",
        inverse="_inverse_end_date",
        store=True,
        readonly=False,
        required=True,
        default=fields.Date.context_today,
        tracking=True
    )
    duration_days = fields.Integer(
        string="Duration (Days)",
        default=1,
        tracking=True,
        help="Inclusive calendar duration of the delegation period in days."
    )
    is_long_term_delegation = fields.Boolean(
        string="Over 30 Days (Acting / Supplementary Role)",
        compute="_compute_is_long_term_delegation",
        store=True,
        help="True when delegation duration exceeds 30 days and creates a linked Supplementary Role record upon approval. Experience / Job History is recorded upon approval for all durations."
    )
    supplementary_role_id = fields.Many2one(
        'supplementary.role',
        string="Supplementary Role Record",
        readonly=True,
        copy=False,
        tracking=True,
    )
    is_managerial_delegation = fields.Boolean(
        string="Is Managerial Assumed Position",
        related="supplementary_role_id.is_managerial",
        compute_sudo=True,
        readonly=True,
    )
    allowance_calculation_scenario = fields.Selection(
        related="supplementary_role_id.allowance_calculation_scenario",
        compute_sudo=True,
        readonly=True,
    )
    assumed_grade_id = fields.Many2one(
        'employee.grade',
        string="Assumed Position Grade",
        related="supplementary_role_id.assumed_grade_id",
        compute_sudo=True,
        readonly=True,
    )
    delegate_current_salary = fields.Float(
        string="Delegate Current Salary",
        related="supplementary_role_id.existing_basic",
        compute_sudo=True,
        readonly=True,
    )
    assumed_grade_base_salary = fields.Float(
        string="Assumed Position Grade Base Salary",
        related="supplementary_role_id.assumed_grade_base_salary",
        compute_sudo=True,
        readonly=True,
    )
    next_increment_salary = fields.Float(
        string="Current Grade Next Increment Salary",
        related="supplementary_role_id.next_increment_salary",
        compute_sudo=True,
        readonly=True,
    )
    applicable_salary_amount = fields.Float(
        string="Applicable Salary for Calculation",
        related="supplementary_role_id.applicable_salary_amount",
        compute_sudo=True,
        readonly=True,
    )
    acting_allowance_basis = fields.Float(
        string="Monthly Allowance Basis",
        related="supplementary_role_id.acting_basic_per_month",
        compute_sudo=True,
        readonly=True,
    )
    delegation_payout_ids = fields.One2many(
        related="supplementary_role_id.supplementary_payouts",
        string="Acting / Delegation Allowance Payouts",
        readonly=True,
    )
    job_history_id = fields.Many2one(
        'hr.job.history',
        string="Experience / Job History Record",
        readonly=True,
        copy=False,
        tracking=True,
    )
    extend_delegate = fields.Boolean(
        string="Extend Delegate",
        default=False,
        tracking=True,
        help="When ticked by the delegator or their coach, allows modifying the delegation end date."
    )
    can_extend_delegate = fields.Boolean(
        string="Can Extend Delegate",
        compute="_compute_can_extend_delegate",
        compute_sudo=True
    )
    include_sub_level_staff = fields.Boolean(
        string="Include Sub-level Staff",
        help="If enabled, indirect subordinates (subordinates of direct staff) will also be included in delegate options."
    )
    direct_coach_ids = fields.Many2many(
        'hr.employee',
        string="Direct Coaches",
        compute="_compute_direct_coach_ids",
        compute_sudo=True
    )
    filter_coach_id = fields.Many2one(
        'hr.employee',
        string="Filter by Direct Coach",
        domain="[('id', 'in', direct_coach_ids)]",
        help="Optional: Select a direct coach to narrow down sub-level staff to that specific team."
    )
    allowed_delegate_ids = fields.Many2many(
        'hr.employee',
        string="Allowed Delegates",
        compute="_compute_allowed_delegate_ids",
        compute_sudo=True
    )

    delegate_id = fields.Many2one(
        'hr.employee',
        string="Delegated Staff / Delegate",
        required=True,
        domain="[('id', 'in', allowed_delegate_ids)]",
        tracking=True
    )
    delegate_coach_name = fields.Char(
        string="Delegate's Direct Coach",
        compute="_compute_delegate_coach_name",
        store=True,
        compute_sudo=True,
        help="The direct manager/coach of the selected delegate."
    )
    delegate_job_id = fields.Many2one(
        'hr.job',
        string="Delegate Job Position",
        related="delegate_id.job_position",
        compute_sudo=True,
        readonly=True
    )


    notification_recipient_ids = fields.Many2many(
        'hr.employee',
        'hr_delegation_notification_rel',
        'delegation_id',
        'employee_id',
        string="The following employees will receive delegation notifications",
        help="Adjustable list of employees and leaders to receive delegation notice upon submission"
    )
    stakeholder_ids = fields.One2many(
        'hr.employee.delegation.stakeholder',
        'delegation_id',
        string="Employees to Notify",
        copy=True
    )


    is_active_delegation = fields.Boolean(
        string="Is Active Today",
        compute="_compute_is_active_delegation",
        search="_search_is_active_delegation"
    )
    is_manager_coach = fields.Boolean(
        string="Is Coach / Manager",
        compute="_compute_is_manager_coach",
        help="True if the selected delegating employee is a direct coach or manager of at least one staff member."
    )
    employee_display_name = fields.Char(
        string="Manager / Delegator Name",
        compute="_compute_display_names",
        compute_sudo=True,
        store=True
    )
    delegate_display_name = fields.Char(
        string="Delegate Name",
        compute="_compute_display_names",
        compute_sudo=True,
        store=True
    )
    manager_job_name = fields.Char(
        string="Job Position Name",
        compute="_compute_display_names",
        compute_sudo=True,
        store=True
    )
    manager_department_name = fields.Char(
        string="Department Name",
        compute="_compute_display_names",
        compute_sudo=True,
        store=True
    )
    delegate_job_name = fields.Char(
        string="Delegate Job Position Name",
        compute="_compute_display_names",
        compute_sudo=True,
        store=True
    )
    notification_recipients_display = fields.Html(
        string="Notification Recipients",
        compute="_compute_notification_recipients_display",
        compute_sudo=True,
        store=False
    )



    cancellation_reason = fields.Text(
        string="Cancellation Reason",
        readonly=True,
        copy=False,
        tracking=True
    )
    cancellation_date = fields.Date(
        string="Cancellation Date",
        readonly=True,
        copy=False,
        tracking=True
    )
    cancelled_by_id = fields.Many2one(
        'res.users',
        string="Cancelled By",
        readonly=True,
        copy=False,
        tracking=True
    )

    approved_by_id = fields.Many2one(
        'res.users',
        string="Approved By",
        readonly=True,
        copy=False,
        tracking=True
    )
    approved_date = fields.Datetime(
        string="Approval Date",
        readonly=True,
        copy=False,
        tracking=True
    )
    rejected_by_id = fields.Many2one(
        'res.users',
        string="Rejected By",
        readonly=True,
        copy=False,
        tracking=True
    )
    rejected_date = fields.Datetime(
        string="Rejection Date",
        readonly=True,
        copy=False,
        tracking=True
    )
    rejection_reason = fields.Text(
        string="Rejection Reason",
        readonly=True,
        copy=False,
        tracking=True
    )
    can_coach_approve = fields.Boolean(
        string="Can Coach Approve",
        compute="_compute_can_coach_approve"
    )

    leave_request_id = fields.Many2one(
        'leave.request',
        string="Related Leave Request",
        ondelete='cascade',
        readonly=True
    )
    state = fields.Selection(
        [
            ('draft', 'Draft'),
            ('pending_approval', 'Pending Coach Approval'),
            ('submitted', 'Approved'),
            ('rejected', 'Rejected'),
            ('cancelled', 'Cancelled'),
        ],
        string="Status",
        default='draft',
        tracking=True
    )
    is_requestor = fields.Boolean(
        string="Is Requestor",
        compute="_compute_is_requestor"
    )
    delegated_approval_count = fields.Integer(
        string="Pending Approvals",
        compute="_compute_delegated_approval_count"
    )

    def _compute_delegated_approval_count(self):
        current_uid = self.env.uid
        today = fields.Date.today()
        for rec in self:
            count = 0
            if rec.state == 'submitted' and rec.start_date and rec.end_date and rec.start_date <= today <= rec.end_date:
                if rec.delegate_id and rec.delegate_id.user_id.id == current_uid:
                    mgr_user = rec.employee_id.user_id
                    if mgr_user:
                        count += self.env['mail.activity'].sudo().search_count([
                            ('user_id', '=', mgr_user.id),
                            ('res_model', 'not in', ['hr.employee', 'hr.employee.delegation', 'hr.attendance', 'mail.channel', 'mail.activity', 'discuss.channel'])
                        ])

                    # Also count attendance preapprovals
                    if 'attendance.preapproval' in self.env:
                        subs = self.env['hr.employee'].sudo().search([
                            '|', ('parent_id', '=', rec.employee_id.id), ('coach_id', '=', rec.employee_id.id)
                        ])
                        if subs:
                            count += self.env['attendance.preapproval'].sudo().search_count([
                                ('employee_id', 'in', subs.ids),
                                ('state', '=', 'requested')
                            ])
            rec.delegated_approval_count = count

    def action_view_delegated_approvals(self):
        self.ensure_one()
        self.env['hr.delegated.approval']._refresh_delegated_approvals(delegation_id=self.id)
        return {
            'name': _("Delegated Approvals: %s") % self.name,
            'type': 'ir.actions.act_window',
            'res_model': 'hr.delegated.approval',
            'view_mode': 'list,form',
            'domain': [('delegation_id', '=', self.id)],
            'context': {'create': False, 'delete': False},
        }

    def _compute_is_requestor(self):
        current_uid = self.env.uid
        for rec in self:
            rec.is_requestor = bool(rec.employee_id and rec.employee_id.user_id.id == current_uid)

    @api.depends('employee_id', 'employee_id.coach_id', 'employee_id.parent_id')
    def _compute_coach_id(self):
        for rec in self:
            emp = rec.employee_id
            coach = False
            if emp:
                coach = emp.coach_id or emp.parent_id
                if coach and coach.id == emp.id:
                    coach = False
            rec.coach_id = coach.id if coach else False

    @api.depends('employee_id', 'employee_id.job_position', 'employee_id.job_id', 'employee_id.default_operating_unit_id')
    def _compute_delegated_org_details(self):
        for rec in self:
            emp = rec.employee_id
            pos = (emp.job_position or emp.job_id) if emp else False
            ou = emp.default_operating_unit_id if (emp and hasattr(emp, 'default_operating_unit_id')) else False
            rec.delegated_position_id = pos.id if pos else False
            rec.delegated_operating_unit_id = ou.id if ou else False

    @staticmethod
    def _compute_end_date_from_duration(start_val, days):
        """Return inclusive end date from a start date and day count."""
        start_d = fields.Date.to_date(start_val)
        return start_d + timedelta(days=int(days) - 1)

    @api.depends('start_date', 'duration_days')
    def _compute_end_date(self):
        for rec in self:
            if rec.start_date and rec.duration_days and rec.duration_days >= 1:
                rec.end_date = self._compute_end_date_from_duration(rec.start_date, rec.duration_days)
            elif rec.start_date and not rec.end_date:
                rec.end_date = rec.start_date

    def _inverse_end_date(self):
        for rec in self:
            if rec.start_date and rec.end_date and rec.end_date >= rec.start_date:
                days = (rec.end_date - rec.start_date).days + 1
                if rec.duration_days != days:
                    rec.duration_days = days

    @api.depends('duration_days', 'start_date', 'end_date')
    def _compute_is_long_term_delegation(self):
        for rec in self:
            days = rec.duration_days or 0
            if not days and rec.start_date and rec.end_date and rec.end_date >= rec.start_date:
                days = (rec.end_date - rec.start_date).days + 1
            rec.is_long_term_delegation = days > 30

    @api.onchange('start_date', 'duration_days')
    def _onchange_start_date_or_duration(self):
        if not self.start_date:
            return
        if self.duration_days is not False and self.duration_days < 1:
            self.duration_days = 1
            self.end_date = self.start_date
            self.is_long_term_delegation = False
            return {
                'warning': {
                    'title': _("Invalid Duration"),
                    'message': _("Duration (Days) must be at least 1 day."),
                }
            }
        days = self.duration_days or 1
        self.duration_days = days
        self.end_date = self._compute_end_date_from_duration(self.start_date, days)
        self.is_long_term_delegation = days > 30

    def _is_user_direct_coach(self):
        self.ensure_one()
        if self.env.su:
            return True
        rec_sudo = self.sudo()
        coach = rec_sudo.coach_id or (
            (rec_sudo.employee_id.coach_id or rec_sudo.employee_id.parent_id) if rec_sudo.employee_id else False
        )
        if not coach or (rec_sudo.employee_id and coach.id == rec_sudo.employee_id.id):
            return False
        user = self.env.user
        user_emp_ids = set()
        if hasattr(user, 'employee_ids') and user.employee_ids:
            user_emp_ids.update(user.employee_ids.ids)
        if getattr(user, 'employee_id', False):
            user_emp_ids.add(user.employee_id.id)
        return bool((coach.user_id and coach.user_id.id == user.id) or (coach.id in user_emp_ids))

    @api.depends_context('uid')
    @api.depends('state', 'coach_id', 'employee_id', 'employee_id.coach_id', 'employee_id.parent_id')
    def _compute_can_coach_approve(self):
        for rec in self:
            rec.can_coach_approve = bool(rec.state == 'pending_approval' and rec._is_user_direct_coach())

    def action_view_supplementary_role(self):
        self.ensure_one()
        if not self.supplementary_role_id:
            raise UserError(_("No linked Supplementary Role record exists for this delegation."))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Supplementary Role'),
            'res_model': 'supplementary.role',
            'res_id': self.supplementary_role_id.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def action_view_job_history(self):
        self.ensure_one()
        if not self.job_history_id:
            raise UserError(_("No linked Experience / Job History record exists for this delegation."))
        return {
            'type': 'ir.actions.act_window',
            'name': _('Job History'),
            'res_model': 'hr.job.history',
            'res_id': self.job_history_id.id,
            'view_mode': 'form',
            'target': 'current',
        }

    @api.depends_context('uid')
    @api.depends('employee_id', 'employee_id.coach_id', 'employee_id.parent_id')
    def _compute_can_extend_delegate(self):
        user = self.env.user
        current_emp_ids = set()
        if hasattr(user, 'employee_ids') and user.employee_ids:
            current_emp_ids.update(user.employee_ids.ids)
        if getattr(user, 'employee_id', False):
            current_emp_ids.add(user.employee_id.id)

        is_admin = (
            user._is_admin()
            or user.has_group('hr.group_hr_manager')
        )

        for rec in self:
            delegator = rec.employee_id
            if not delegator:
                rec.can_extend_delegate = is_admin
                continue

            is_delegator = (
                (delegator.id in current_emp_ids)
                or (delegator.user_id and delegator.user_id.id == user.id)
            )

            coach_emp_ids = set()
            coach_user_ids = set()
            if delegator.coach_id:
                coach_emp_ids.add(delegator.coach_id.id)
                if delegator.coach_id.user_id:
                    coach_user_ids.add(delegator.coach_id.user_id.id)
            if delegator.parent_id:
                coach_emp_ids.add(delegator.parent_id.id)
                if delegator.parent_id.user_id:
                    coach_user_ids.add(delegator.parent_id.user_id.id)

            is_coach = (
                bool(current_emp_ids.intersection(coach_emp_ids))
                or (user.id in coach_user_ids)
            )

            rec.can_extend_delegate = bool(is_admin or is_delegator or is_coach)


    def _ensure_mandatory_talent_director_notified(self):
        """Ensures that Director - Talent Management Directorate is present in stakeholder_ids."""
        for rec in self:
            has_talent_director = any(
                'Talent Management' in (s.job_name or '') or
                'Talent Management' in (s.department_name or '') or
                'Talent Management' in (s.category or '') or
                'People Operations Management' in (s.job_name or '') or
                'HR Director' in (s.job_name or '')
                for s in rec.stakeholder_ids
            )
            if not has_talent_director:
                director_emp = self.env['hr.employee'].sudo().search([
                    '|', '|', '|',
                    ('job_position.name', 'ilike', 'Talent Management'),
                    ('job_position.name', 'ilike', 'People Operations Management Director'),
                    ('job_position.name', 'ilike', 'HR Director'),
                    ('job_name', 'ilike', 'Talent Management')
                ], limit=1)
                if director_emp:
                    self.env['hr.employee.delegation.stakeholder'].sudo().create({
                        'delegation_id': rec.id,
                        'employee_id': director_emp.id,
                        'name': director_emp.name or _('Director - Talent Management Directorate'),
                        'work_email': director_emp.work_email or '',
                        'department_name': director_emp.department_id.name if director_emp.department_id else '',
                        'job_name': director_emp.job_position.name if director_emp.job_position else _('Director - Talent Management Directorate'),
                        'category': 'Talent Management Directorate',
                    })
                else:
                    self.env['hr.employee.delegation.stakeholder'].sudo().create({
                        'delegation_id': rec.id,
                        'name': _('Director - Talent Management Directorate'),
                        'job_name': _('Director - Talent Management Directorate'),
                        'category': 'Talent Management Directorate',
                    })

    def _sync_notification_recipients(self):
        for rec in self:
            emp_ids = rec.stakeholder_ids.mapped('employee_id').ids
            if emp_ids:
                rec.sudo().write({'notification_recipient_ids': [(6, 0, emp_ids)]})

    def _clear_pending_coach_activities(self):
        model = self.env.ref('hr_employee_custom.model_hr_employee_delegation', raise_if_not_found=False)
        if not model:
            return
        activities = self.env['mail.activity'].sudo().search([
            ('res_model_id', '=', model.id),
            ('res_id', 'in', self.ids),
        ])
        if activities:
            activities.unlink()

    def _send_coach_approval_request_notification(self):
        """Notify the requesting employee's direct coach upon submission for approval."""
        activity_type = self.env.ref('mail.mail_activity_data_todo', raise_if_not_found=False)
        model = self.env.ref('hr_employee_custom.model_hr_employee_delegation', raise_if_not_found=False)
        for rec in self:
            rec_sudo = rec.sudo()
            coach = rec_sudo.coach_id
            if not coach:
                continue
            partner = coach.user_id.partner_id if coach.user_id else False
            body = _(
                "<strong>Delegation Approval Requested</strong><br/>"
                "<strong>Reference:</strong> %(ref)s<br/>"
                "<strong>Requesting Employee:</strong> %(emp)s<br/>"
                "<strong>Delegated Employee:</strong> %(delegate)s<br/>"
                "<strong>Period:</strong> %(start)s to %(end)s (%(days)s days)<br/>"
                "<strong>Direct Coach Approver:</strong> %(coach)s<br/>"
                "<strong>Reason:</strong> %(reason)s<br/>"
                "<em>So Please approve this deligation request."
                "To Approve the deligation request Navigate Employee Module===>Employee Service=====>Deligation request</em>"
            ) % {
                'ref': rec_sudo.name,
                'emp': rec_sudo.employee_id.name,
                'delegate': rec_sudo.delegate_id.name if rec_sudo.delegate_id else 'N/A',
                'start': rec_sudo.start_date,
                'end': rec_sudo.end_date,
                'days': rec_sudo.duration_days,
                'coach': coach.name,
                'reason': rec_sudo.absence_reason or _('N/A'),
            }
            rec_sudo.message_post(
                body=Markup(body),
                partner_ids=partner.ids if partner else [],
                message_type='comment',
                subtype_xmlid='mail.mt_comment',
            )
            if partner:
                channel = rec._get_or_create_delegation_dm_channel(partner)
                if channel:
                    try:
                        channel.message_post(
                            body=Markup(body),
                            message_type='comment',
                            subtype_xmlid='mail.mt_comment',
                        )
                    except Exception as e:
                        _logger.warning("Delegation %s: failed to DM coach %s: %s", rec_sudo.name, coach.name, e)
            if activity_type and model and coach.user_id:
                try:
                    self.env['mail.activity'].sudo().create({
                        'activity_type_id': activity_type.id,
                        'summary': _("Approve Delegation Request: %s") % rec_sudo.name,
                        'note': _(
                            "%(emp)s has submitted a delegation request assigning responsibilities to "
                            "%(delegate)s (%(start)s to %(end)s). Please Approve or Reject."
                        ) % {
                            'emp': rec_sudo.employee_id.name,
                            'delegate': rec_sudo.delegate_id.name if rec_sudo.delegate_id else 'N/A',
                            'start': rec_sudo.start_date,
                            'end': rec_sudo.end_date,
                        },
                        'res_model_id': model.id,
                        'res_id': rec_sudo.id,
                        'user_id': coach.user_id.id,
                        'date_deadline': rec_sudo.start_date or fields.Date.today(),
                    })
                except Exception as e:
                    _logger.warning("Delegation %s: failed to create coach approval activity: %s", rec_sudo.name, e)

    def _send_rejection_notifications(self, reason):
        for rec in self:
            rec_sudo = rec.sudo()
            emp = rec_sudo.employee_id
            partner = emp.user_id.partner_id if (emp and emp.user_id) else False
            body = _(
                "<strong>Delegation Request Rejected</strong><br/>"
                "<strong>Reference:</strong> %(ref)s<br/>"
                "<strong>Requesting Employee:</strong> %(emp)s<br/>"
                "<strong>Delegated Employee:</strong> %(delegate)s<br/>"
                "<strong>Period:</strong> %(start)s to %(end)s<br/>"
                "<strong>Rejected By:</strong> %(rejected_by)s<br/>"
                "<strong>Rejection Reason:</strong> %(reason)s<br/>"
                "<em>This delegation remains inactive.</em>"
            ) % {
                'ref': rec_sudo.name,
                'emp': emp.name if emp else 'N/A',
                'delegate': rec_sudo.delegate_id.name if rec_sudo.delegate_id else 'N/A',
                'start': rec_sudo.start_date,
                'end': rec_sudo.end_date,
                'rejected_by': rec_sudo.rejected_by_id.name if rec_sudo.rejected_by_id else self.env.user.name,
                'reason': reason or _('N/A'),
            }
            rec_sudo.message_post(
                body=Markup(body),
                partner_ids=partner.ids if partner else [],
                message_type='comment',
                subtype_xmlid='mail.mt_comment',
            )
            if partner:
                channel = rec._get_or_create_delegation_dm_channel(partner)
                if channel:
                    try:
                        channel.message_post(
                            body=Markup(body),
                            message_type='comment',
                            subtype_xmlid='mail.mt_comment',
                        )
                    except Exception as e:
                        _logger.warning("Delegation %s: failed to DM requestor on rejection: %s", rec_sudo.name, e)

    def _sync_long_term_acting_records(self):
        """Create or update linked Experience / Job History records for all approved
        delegations (including <= 30 days), and linked Supplementary Role records when
        approved delegation duration exceeds 30 calendar days. Safe and idempotent."""
        SuppRole = self.env['supplementary.role'].sudo()
        JobHistory = self.env['hr.job.history'].sudo()
        for rec in self:
            if rec.state != 'submitted':
                continue
            if not rec.employee_id or not rec.delegate_id or not rec.start_date or not rec.end_date:
                continue

            delegator = rec.employee_id.sudo()
            delegate = rec.delegate_id.sudo()
            delegated_pos = rec.delegated_position_id or delegator.job_position or delegator.job_id
            delegated_ou = rec.delegated_operating_unit_id or (
                delegator.default_operating_unit_id if hasattr(delegator, 'default_operating_unit_id') else False
            )
            curr_pos = delegate.job_position or delegate.job_id
            curr_ou = delegate.default_operating_unit_id if hasattr(delegate, 'default_operating_unit_id') else False
            substantive_grade = delegate.job_grade if hasattr(delegate, 'job_grade') else False
            acting_grade = (
                (delegator.job_grade if hasattr(delegator, 'job_grade') and delegator.job_grade else False)
                or (delegated_pos.grade if delegated_pos and hasattr(delegated_pos, 'grade') and delegated_pos.grade else False)
                or substantive_grade
            )
            curr_cat = (
                curr_pos.employee_category
                if curr_pos and hasattr(curr_pos, 'employee_category') and curr_pos.employee_category
                else 'Non Managerial'
            )
            acting_cat = (
                delegated_pos.employee_category
                if delegated_pos and hasattr(delegated_pos, 'employee_category') and delegated_pos.employee_category
                else 'Non Managerial'
            )

            # 1. Supplementary Role ONLY when duration > 30 days (prevent duplicates by linked field or delegation_id search)
            supp = rec.sudo().supplementary_role_id or SuppRole.search([('delegation_id', '=', rec.id)], limit=1)
            if rec.duration_days > 30:
                supp_vals = {
                    'delegation_id': rec.id,
                    'requesting_operating_unit': delegated_ou.id if delegated_ou else False,
                    'acting_employee': delegate.id,
                    'employee_name': delegate.id,
                    'employee_id': (delegate.identification_id if hasattr(delegate, 'identification_id') and delegate.identification_id else False) or delegate.barcode or str(delegate.id),
                    'acting_position': delegated_pos.id if delegated_pos else False,
                    'acting_job_position': delegated_pos.id if delegated_pos else False,
                    'current_job_position': curr_pos.id if curr_pos else False,
                    'current_work_unit': curr_ou.id if curr_ou else False,
                    'acting_work_unit': delegated_ou.name if delegated_ou else '',
                    'job_grade': substantive_grade.id if substantive_grade else False,
                    'job_category': curr_cat,
                    'job_category1': acting_cat,
                    'acting_reason': rec.absence_reason or _("Delegation Assignment (%s)") % rec.name,
                    'start_date': rec.start_date,
                    'end_date': rec.end_date,
                    'state': 'approved',
                    'status': 'approved',
                }
                if supp:
                    # Update dates/details while preserving revoked historical state unless explicitly extended
                    update_vals = {
                        'requesting_operating_unit': supp_vals['requesting_operating_unit'],
                        'acting_employee': supp_vals['acting_employee'],
                        'employee_name': supp_vals['employee_name'],
                        'acting_position': supp_vals['acting_position'],
                        'acting_job_position': supp_vals['acting_job_position'],
                        'current_job_position': supp_vals['current_job_position'],
                        'current_work_unit': supp_vals['current_work_unit'],
                        'acting_work_unit': supp_vals['acting_work_unit'],
                        'job_grade': supp_vals['job_grade'],
                        'job_category': supp_vals['job_category'],
                        'job_category1': supp_vals['job_category1'],
                        'start_date': rec.start_date,
                        'end_date': rec.end_date,
                    }
                    if supp.state == 'revoked' and self.env.context.get('delegation_extended') and rec.end_date >= fields.Date.today():
                        update_vals.update({'state': 'approved', 'status': 'approved', 'revoked_date': False, 'revocation_reason': False, 'revoked_by_user_id': False})
                    if supp.state == 'approved' or self.env.context.get('delegation_extended'):
                        supp.sudo().with_context(syncing_end_date=True, syncing_from_delegation=True).write(update_vals)
                else:
                    supp = SuppRole.with_context(syncing_end_date=True, syncing_from_delegation=True).create(supp_vals)
                if supp and supp.state == 'approved' and supp.is_managerial:
                    supp.sudo()._compute_and_apply_managerial_benefits()
            elif supp and supp.state == 'approved':
                supp.sudo()._cancel_or_prorate_payouts(rec.start_date)
                supp.sudo().with_context(syncing_end_date=True, syncing_from_delegation=True).write({
                    'state': 'revoked',
                    'status': 'revoked',
                    'end_date': rec.end_date,
                    'revoked_date': fields.Date.today(),
                    'revocation_reason': _("Delegation duration reduced to %s days (<= 30 days).") % rec.duration_days,
                })

            # 2. Experience / Job History record ALWAYS for approved delegations (even <= 30 days)
            hist = rec.sudo().job_history_id or JobHistory.search([('delegation_id', '=', rec.id)], limit=1)
            pos_label = (delegated_pos.name if delegated_pos else False) or (delegator.job_title if hasattr(delegator, 'job_title') else '') or ''
            hist_vals = {
                'delegation_id': rec.id,
                'employee_id': delegate.id,
                'from_job_id': curr_pos.id if curr_pos else False,
                'to_job_id': delegated_pos.id if delegated_pos else False,
                'position': pos_label,
                'from_grade_id': substantive_grade.id if substantive_grade else False,
                'to_grade_id': acting_grade.id if acting_grade else False,
                'from_operating_unit_id': curr_ou.id if curr_ou else False,
                'to_operating_unit_id': delegated_ou.id if delegated_ou else False,
                'from_department_id': delegate.department_id.id if delegate.department_id else False,
                'to_department_id': delegator.department_id.id if delegator.department_id else False,
                'job_history_start_date': rec.start_date,
                'job_history_end_date': rec.end_date,
                'reason_for_change': 'acting_role',
                'reason_for_movement': 'acting_assignment',
            }
            if hist:
                hist.sudo().write({
                    'to_job_id': hist_vals['to_job_id'],
                    'position': hist_vals['position'],
                    'to_operating_unit_id': hist_vals['to_operating_unit_id'],
                    'to_department_id': hist_vals['to_department_id'],
                    'job_history_start_date': rec.start_date,
                    'job_history_end_date': rec.end_date,
                })
            else:
                hist = JobHistory.create(hist_vals)

            link_vals = {}
            if supp and rec.sudo().supplementary_role_id.id != supp.id:
                link_vals['supplementary_role_id'] = supp.id
            if rec.sudo().job_history_id.id != hist.id:
                link_vals['job_history_id'] = hist.id
            if link_vals:
                super(HrEmployeeDelegation, rec.sudo()).write(link_vals)

    def _terminate_long_term_acting_records(self, end_date=None, reason=None, revoked_by=None):
        """Update linked Supplementary Role and Job History when a >30-day delegation
        expires or is cancelled, preserving historical records."""
        SuppRole = self.env['supplementary.role'].sudo()
        JobHistory = self.env['hr.job.history'].sudo()
        for rec in self:
            eff_date = end_date or fields.Date.today()
            if rec.start_date and eff_date < rec.start_date:
                bounded_end = rec.start_date
            elif rec.end_date and eff_date > rec.end_date:
                bounded_end = rec.end_date
            else:
                bounded_end = eff_date

            supp = rec.sudo().supplementary_role_id or SuppRole.search([('delegation_id', '=', rec.id)], limit=1)
            if supp and supp.state != 'revoked':
                supp.sudo()._cancel_or_prorate_payouts(bounded_end)
                supp.sudo().with_context(syncing_end_date=True, syncing_from_delegation=True).write({
                    'state': 'revoked',
                    'status': 'revoked',
                    'end_date': bounded_end,
                    'revoked_date': eff_date,
                    'revoked_by_user_id': revoked_by.id if revoked_by else False,
                    'revocation_reason': reason or _("Delegation period ended on %s.") % eff_date,
                })

            hist = rec.sudo().job_history_id or JobHistory.search([('delegation_id', '=', rec.id)], limit=1)
            if hist:
                hist_end = max(hist.job_history_start_date, bounded_end) if hist.job_history_start_date else bounded_end
                if hist.job_history_end_date != hist_end:
                    hist.sudo().write({'job_history_end_date': hist_end})

    @api.model
    def _is_placeholder_reference(self, name):
        return not name or name in (_('New'), _('Draft'), 'New', 'Draft', '/', False)

    @api.model
    def _get_delegation_fiscal_year_prefix(self, ref_date=None):
        """Compute Bunna fiscal-year prefix (July–June cycle) from system date, e.g. 'BB/DR/26-27/'."""
        today = ref_date or date.today()
        start_year = today.year if (today.month, today.day) >= (7, 1) else today.year - 1
        end_year = start_year + 1
        return f"BB/DR/{str(start_year)[-2:]}-{str(end_year)[-2:]}/"

    @api.model
    def _next_delegation_reference(self):
        """Generate sequential delegation reference BB/DR/YY-YY/00001 with automatic fiscal-year rollover."""
        prefix = self._get_delegation_fiscal_year_prefix()
        seq_code = 'hr.employee.delegation'
        Sequence = self.env['ir.sequence'].sudo()
        seq = Sequence.search([('code', '=', seq_code)], limit=1)
        if not seq:
            seq = Sequence.create({
                'name': 'Employee Delegation Reference',
                'code': seq_code,
                'implementation': 'no_gap',
                'prefix': prefix,
                'padding': 5,
                'number_next': 1,
                'number_increment': 1,
                'company_id': False,
            })
        elif seq.prefix != prefix:
            self.env.cr.execute(
                "SELECT name FROM hr_employee_delegation WHERE name LIKE %s",
                (prefix + '%',),
            )
            max_num = 0
            for (ref_val,) in self.env.cr.fetchall():
                _, _, num_str = (ref_val or '').rpartition('/')
                try:
                    max_num = max(max_num, int(num_str))
                except ValueError:
                    pass
            seq.write({'prefix': prefix, 'number_next_actual': max_num + 1})
        return seq.next_by_id()

    def action_submit(self):
        for rec in self:
            rec_sudo = rec.sudo()
            if rec.state != 'draft':
                raise UserError(_("Only draft delegation requests can be submitted for coach approval."))
            if not rec_sudo.delegate_id:
                raise ValidationError(_("Please select a delegated staff member before submitting."))
            if not rec.is_manager_coach and not rec_sudo.leave_request_id:
                raise ValidationError(_("Only managerial employees with direct staff under them can submit delegation requests."))

            coach = rec_sudo.coach_id or (rec_sudo.employee_id.coach_id or rec_sudo.employee_id.parent_id if rec_sudo.employee_id else False)
            if not coach or (rec_sudo.employee_id and coach.id == rec_sudo.employee_id.id):
                raise ValidationError(_(
                    "No Direct Coach / Manager is configured for '%s'. "
                    "Every delegation request must be forwarded to your direct coach for approval."
                ) % (rec_sudo.employee_id.name if rec_sudo.employee_id else _('Employee')))

            # If stakeholder_ids is empty or only contains dummy blank rows, regenerate
            valid_stakeholders = rec_sudo.stakeholder_ids.filtered(
                lambda s: s.work_email or s.department_name or s.job_name or (s.name and s.name != _('Employee') and s.name != 'Employee')
            )
            if not valid_stakeholders and rec_sudo.employee_id:
                rec._set_default_notification_recipients()
            else:
                rec._ensure_mandatory_talent_director_notified()

            vals = {
                'state': 'pending_approval',
                'coach_id': coach.id,
                'rejected_by_id': False,
                'rejected_date': False,
                'rejection_reason': False,
            }
            if rec._is_placeholder_reference(rec.name):
                vals['name'] = rec._next_delegation_reference()
            rec.write(vals)
            rec._sync_notification_recipients()
            rec._send_coach_approval_request_notification()
        last_sudo = self[-1].sudo()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _("Submitted for Coach Approval"),
                'message': _("Delegation request %s has been forwarded to your direct coach (%s) for approval.") % (last_sudo.name, last_sudo.coach_id.name),
                'type': 'info',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            }
        }

    def action_coach_approve(self):
        today = fields.Date.today()
        for rec in self:
            rec_sudo = rec.sudo()
            if rec.state != 'pending_approval':
                raise UserError(_("Only delegation requests pending coach approval can be approved."))
            if not rec._is_user_direct_coach():
                raise UserError(_(
                    "Access Denied: Only the requesting employee's direct coach (%s) can approve this delegation request."
                ) % (rec_sudo.coach_id.name or _('Unassigned')))

            rec._clear_pending_coach_activities()
            approve_vals = {
                'state': 'submitted',
                'approved_by_id': self.env.user.id,
                'approved_date': fields.Datetime.now(),
                'rejected_by_id': False,
                'rejected_date': False,
                'rejection_reason': False,
            }
            if rec._is_placeholder_reference(rec.name):
                approve_vals['name'] = rec._next_delegation_reference()
            rec.with_context(from_coach_approval=True).write(approve_vals)
            rec._sync_notification_recipients()
            rec._send_delegation_notifications()
            rec._sync_long_term_acting_records()
            rec._sync_delegation_hierarchy()

            # Handle immediate expiry if approved after end_date already passed
            if rec_sudo.end_date and rec_sudo.end_date < today and rec_sudo.supplementary_role_id and rec_sudo.supplementary_role_id.state == 'approved':
                rec._terminate_long_term_acting_records(
                    end_date=rec_sudo.end_date,
                    reason=_("Delegation period expired on %s.") % rec_sudo.end_date,
                )

            acting_note = Markup("")
            if rec_sudo.duration_days > 30 and rec_sudo.supplementary_role_id:
                acting_note = Markup(
                    "<br/><strong>%s (%s %s):</strong> %s <b>%s</b> %s"
                ) % (
                    _("Duration > 30 Days"),
                    rec_sudo.duration_days,
                    _("days"),
                    _("Linked Supplementary Role"),
                    rec_sudo.supplementary_role_id.reference,
                    _("and Experience / Job History record created."),
                )
            elif rec_sudo.job_history_id:
                acting_note = Markup(
                    "<br/><strong>%s (%s %s):</strong> %s"
                ) % (
                    _("Experience Recorded"),
                    rec_sudo.duration_days,
                    _("days"),
                    _("Experience / Job History record created."),
                )
            rec_sudo.message_post(body=Markup(
                "<p>%s <b>%s</b>.%s</p>"
            ) % (
                _("Delegation request approved by Direct Coach"),
                self.env.user.name,
                acting_note,
            ))

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _("Delegation Approved"),
                'message': _("Delegation request %s has been approved and is now active.") % self[-1].name,
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            }
        }

    def action_open_reject_wizard(self):
        self.ensure_one()
        if self.state != 'pending_approval':
            raise UserError(_("Only delegation requests pending coach approval can be rejected."))
        if not self._is_user_direct_coach():
            raise UserError(_(
                "Access Denied: Only the requesting employee's direct coach (%s) can reject this delegation request."
            ) % (self.sudo().coach_id.name or _('Unassigned')))
        return {
            'name': _("Reject Delegation Request"),
            'type': 'ir.actions.act_window',
            'res_model': 'hr.employee.delegation.reject.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_delegation_id': self.id,
                'active_id': self.id,
            },
        }

    def action_coach_reject(self, reason=""):
        for rec in self:
            if rec.state != 'pending_approval':
                raise UserError(_("Only delegation requests pending coach approval can be rejected."))
            if not rec._is_user_direct_coach():
                raise UserError(_(
                    "Access Denied: Only the requesting employee's direct coach (%s) can reject this delegation request."
                ) % (rec.sudo().coach_id.name or _('Unassigned')))
            rec._clear_pending_coach_activities()
            rec.write({
                'state': 'rejected',
                'rejected_by_id': self.env.user.id,
                'rejected_date': fields.Datetime.now(),
                'rejection_reason': reason or '',
                'approved_by_id': False,
                'approved_date': False,
            })
            rec._send_rejection_notifications(reason)
            rec._sync_delegation_hierarchy()
        return True

    def action_reset_to_draft(self):
        for rec in self:
            if rec.state != 'rejected':
                raise UserError(_("Only rejected delegation requests can be reset to Draft."))
            rec.write({
                'state': 'draft',
                'rejected_by_id': False,
                'rejected_date': False,
                'rejection_reason': False,
            })
            rec.message_post(body=_("Delegation request reset to Draft by %s.") % self.env.user.name)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _("Reset to Draft"),
                'message': _("Delegation request %s has been reset to Draft.") % self[-1].name,
                'type': 'info',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }


    def action_delete_draft(self):
        for rec in self:
            if rec.state != 'draft':
                raise UserError(_("Only draft delegations can be deleted."))
        self.unlink()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Delegation Requests'),
            'res_model': 'hr.employee.delegation',
            'view_mode': 'list,form',
            'target': 'main',
        }

    def action_cancel_delegation(self):
        self.ensure_one()
        if self.state in ('draft', 'pending_approval'):
            prev_label = _("Pending") if self.state == 'pending_approval' else _("Draft")
            self._cancel_and_notify(
                reason=_("%s request cancelled/withdrawn by delegator.") % prev_label,
                cancellation_date=fields.Date.today(),
                cancelled_by=self.env.user
            )
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _("Delegation Cancelled"),
                    'message': _("Delegation request has been cancelled."),
                    'type': 'warning',
                    'sticky': False,
                    'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
                }
            }

        # For submitted/active delegations: open cancellation wizard
        return {
            'name': _("Cancel Delegation"),
            'type': 'ir.actions.act_window',
            'res_model': 'hr.employee.delegation.cancel.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_delegation_id': self.id,
                'active_id': self.id,
            }
        }

    def _cancel_and_notify(self, reason, cancellation_date, cancelled_by):
        for rec in self:
            was_submitted = (rec.state == 'submitted')
            cancel_d = cancellation_date or fields.Date.today()
            cancel_vals = {
                'state': 'cancelled',
                'active': False,
                'cancellation_reason': reason,
                'cancellation_date': cancel_d,
                'cancelled_by_id': cancelled_by.id,
            }
            if rec.end_date and cancel_d < rec.end_date:
                cancel_vals['end_date'] = max(rec.start_date, cancel_d) if rec.start_date else cancel_d
            rec.with_context(skip_delegation_sync=True).write(cancel_vals)

            # Unlink prior active delegation activities
            model = self.env.ref('hr_employee_custom.model_hr_employee_delegation', raise_if_not_found=False)
            if model:
                activities = self.env['mail.activity'].sudo().search([
                    ('res_model_id', '=', model.id),
                    ('res_id', '=', rec.id)
                ])
                activities.unlink()

            if was_submitted:
                rec._send_cancellation_notifications(reason, cancellation_date, cancelled_by)
                rec._terminate_long_term_acting_records(
                    end_date=cancellation_date,
                    reason=reason,
                    revoked_by=cancelled_by,
                )
            else:
                rec.message_post(body=_("Delegation request has been cancelled by %s.") % cancelled_by.name)

            rec._sync_delegation_hierarchy()



    def _send_cancellation_notifications(self, reason, cancellation_date, cancelled_by):
        for rec in self:
            recip_employees = rec.notification_recipient_ids
            if rec.delegate_id and rec.delegate_id not in recip_employees:
                recip_employees |= rec.delegate_id

            if not recip_employees:
                continue

            partners = recip_employees.sudo().mapped('user_id.partner_id').filtered(lambda p: p)

            body = _(
                "<strong>Managerial Delegation Cancelled</strong><br/>"
                "<strong>Manager:</strong> %(manager)s<br/>"
                "<strong>Former Delegate:</strong> %(delegate)s<br/>"
                "<strong>Scheduled Period:</strong> %(start)s to %(end)s<br/>"
                "<strong>Effective Cancellation Date:</strong> %(cancel_date)s<br/>"
                "<strong>Cancelled By:</strong> %(cancelled_by)s<br/>"
                "<strong>Reason:</strong> %(reason)s<br/>"
                "<em>Delegated authority has been revoked and regular reporting hierarchy restored.</em>"
            ) % {
                'manager': rec.employee_id.name,
                'delegate': rec.delegate_id.name,
                'start': rec.start_date,
                'end': rec.end_date,
                'cancel_date': cancellation_date,
                'cancelled_by': cancelled_by.name,
                'reason': reason,
            }

            if partners:
                rec.sudo().message_post(
                    body=Markup(body),
                    partner_ids=partners.ids,
                    message_type='comment',
                    subtype_xmlid='mail.mt_comment'
                )


            # Create In-App activity / Clock notification for Delegate and Stakeholders
            activity_type = self.env.ref('mail.mail_activity_data_todo', raise_if_not_found=False)
            model = self.env.ref('hr_employee_custom.model_hr_employee_delegation', raise_if_not_found=False)
            if activity_type and model:
                for emp in recip_employees:
                    if emp.user_id:
                        is_delegate = (emp.id == rec.delegate_id.id)
                        if is_delegate:
                            summary = _("Delegation Revoked: %s") % rec.name
                            note = _(
                                "Your delegated authority from %s has ended as of %s. Reason: %s"
                            ) % (rec.employee_id.name, cancellation_date, reason)
                        else:
                            summary = _("Delegation Cancelled: %s") % rec.name
                            note = _(
                                "Delegation from %s to %s has been cancelled effective %s. Reason: %s"
                            ) % (rec.employee_id.name, rec.delegate_id.name, cancellation_date, reason)

                        self.env['mail.activity'].sudo().create({
                            'activity_type_id': activity_type.id,
                            'summary': summary,
                            'note': note,
                            'res_model_id': model.id,
                            'res_id': rec.id,
                            'user_id': emp.user_id.id,
                            'date_deadline': cancellation_date,
                        })





    # -------------------------------------------------------------------------
    # DEFAULTS & COMPUTES
    # -------------------------------------------------------------------------


    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        emp_id = res.get('employee_id')
        if not emp_id:
            emp = self.env.user.employee_id.sudo() if self.env.user.employee_id else False
            if emp:
                res['employee_id'] = emp.id
                emp_id = emp.id
        else:
            emp = self.env['hr.employee'].sudo().browse(emp_id)

        if emp and 'stakeholder_ids' in fields_list:
            lines = self._get_default_stakeholder_lines(emp)
            res['stakeholder_ids'] = [(0, 0, l) for l in lines]
        return res

    def _default_employee_id(self):
        return self.env.user.employee_id.id if self.env.user.employee_id else False

    @api.depends('employee_id')
    def _compute_is_manager_coach(self):
        for rec in self:
            if not rec.employee_id:
                rec.is_manager_coach = False
                continue
            count = self.env['hr.employee'].sudo().search_count([
                '|',
                ('coach_id', '=', rec.employee_id.id),
                ('parent_id', '=', rec.employee_id.id)
            ])
            rec.is_manager_coach = bool(count > 0)

    @api.depends('employee_id', 'delegate_id')
    def _compute_display_names(self):
        """Use sudo to safely read employee names regardless of the viewer's hierarchy access."""
        for rec in self:
            emp = self.env['hr.employee'].sudo().browse(rec.employee_id.id) if rec.employee_id else False
            delegate = self.env['hr.employee'].sudo().browse(rec.delegate_id.id) if rec.delegate_id else False
            rec.employee_display_name = emp.name if emp else ''
            rec.delegate_display_name = delegate.name if delegate else ''
            rec.manager_job_name = emp.job_position.name if (emp and emp.job_position) else (emp.job_name if emp else '')
            rec.manager_department_name = emp.department_id.name if (emp and emp.department_id) else ''
            rec.delegate_job_name = delegate.job_position.name if (delegate and delegate.job_position) else (delegate.job_name if delegate else '')

    @api.depends('stakeholder_ids', 'stakeholder_ids.name', 'stakeholder_ids.work_email', 'stakeholder_ids.department_name', 'stakeholder_ids.job_name', 'stakeholder_ids.category')
    def _compute_notification_recipients_display(self):
        for rec in self:
            stakeholders = rec.stakeholder_ids
            if stakeholders:
                rows = "".join([
                    f"<tr><td><b>{s.name}</b></td><td>{s.work_email or '-'}</td><td>{s.department_name or '-'}</td><td>{s.job_name or '-'}</td><td><span class='badge bg-light text-dark'>{s.category or '-'}</span></td></tr>"
                    for s in stakeholders
                ])
                rec.notification_recipients_display = Markup(f"""
                    <table class="table table-sm table-striped">
                        <thead>
                            <tr>
                                <th>Employee Name</th>
                                <th>Work Email</th>
                                <th>Department</th>
                                <th>Job Position</th>
                                <th>Role / Category</th>
                            </tr>
                        </thead>
                        <tbody>{rows}</tbody>
                    </table>
                """)
            else:
                rec.notification_recipients_display = Markup("<p class='text-muted'>No notification employees assigned.</p>")




    @api.depends('employee_id', 'state')
    def _compute_direct_coach_ids(self):
        for rec in self:
            if not rec.employee_id or rec.state != 'draft':
                rec.direct_coach_ids = False
                continue
            direct_coaches = self.env['hr.employee'].sudo().search([
                '|',
                ('coach_id', '=', rec.employee_id.id),
                ('parent_id', '=', rec.employee_id.id)
            ])
            rec.direct_coach_ids = direct_coaches

    @api.depends('delegate_id', 'delegate_id.coach_id', 'delegate_id.parent_id')
    def _compute_delegate_coach_name(self):
        for rec in self:
            if rec.delegate_id:
                coach = rec.delegate_id.sudo().coach_id or rec.delegate_id.sudo().parent_id
                rec.delegate_coach_name = coach.name if coach else False
            else:
                rec.delegate_coach_name = False

    @api.depends('employee_id', 'delegate_id', 'include_sub_level_staff', 'filter_coach_id', 'start_date', 'end_date', 'state')
    def _compute_allowed_delegate_ids(self):
        for rec in self:
            if not rec.employee_id:
                rec.allowed_delegate_ids = False
                continue
            if rec.state != 'draft':
                rec.allowed_delegate_ids = rec.delegate_id
                continue


            # If user selected a specific direct coach to filter by
            if rec.include_sub_level_staff and rec.filter_coach_id:
                team_staff = self.env['hr.employee'].sudo().search([
                    '|',
                    ('coach_id', '=', rec.filter_coach_id.id),
                    ('parent_id', '=', rec.filter_coach_id.id)
                ])
                allowed_ids = set(team_staff.ids)
                allowed_ids.add(rec.filter_coach_id.id)
            else:
                # Fetch all direct coachees/subordinates
                direct_staff = self.env['hr.employee'].sudo().search([
                    '|',
                    ('coach_id', '=', rec.employee_id.id),
                    ('parent_id', '=', rec.employee_id.id)
                ])
                allowed_ids = set(direct_staff.ids)

                if rec.include_sub_level_staff and direct_staff:
                    # Recursively fetch indirect subordinates
                    current_level = direct_staff
                    visited = set(direct_staff.ids)
                    visited.add(rec.employee_id.id)

                    while current_level:
                        sub_staff = self.env['hr.employee'].sudo().search([
                            '|',
                            ('coach_id', 'in', current_level.ids),
                            ('parent_id', 'in', current_level.ids)
                        ])
                        new_sub_staff = sub_staff.filtered(lambda e: e.id not in visited)
                        if not new_sub_staff:
                            break
                        allowed_ids.update(new_sub_staff.ids)
                        visited.update(new_sub_staff.ids)
                        current_level = new_sub_staff

            # Exclude self
            allowed_ids.discard(rec.employee_id.id)

            # If dates are specified, exclude busy employees from active submitted delegations
            if rec.start_date and rec.end_date:
                rec_id = rec.id if isinstance(rec.id, int) else (
                    rec._origin.id if getattr(rec, '_origin', False) and isinstance(rec._origin.id, int) else False
                )
                busy_delegates = self.env['hr.employee.delegation'].sudo().search([
                    ('id', '!=', rec_id),
                    ('state', '=', 'submitted'),
                    ('start_date', '<=', rec.end_date),
                    ('end_date', '>=', rec.start_date),
                ])
                # Exclude employees currently acting as delegates in active submitted delegations
                allowed_ids.difference_update(busy_delegates.mapped('delegate_id.id'))
                # Exclude employees who have delegated their own authority
                allowed_ids.difference_update(busy_delegates.mapped('employee_id.id'))

            rec.allowed_delegate_ids = self.env['hr.employee'].sudo().browse(list(allowed_ids))



    @api.depends('start_date', 'end_date', 'state')
    def _compute_is_active_delegation(self):
        today = fields.Date.today()
        for rec in self:
            rec.is_active_delegation = bool(
                rec.state == 'submitted' and rec.start_date and rec.end_date and rec.start_date <= today <= rec.end_date
            )

    def _search_is_active_delegation(self, operator, value):
        today = fields.Date.today()
        if (operator in ('=', '==') and value) or (operator in ('!=', '<>') and not value):
            return [('state', '=', 'submitted'), ('start_date', '<=', today), ('end_date', '>=', today)]
        else:
            return ['|', '|', ('state', '!=', 'submitted'), ('start_date', '>', today), ('end_date', '<', today)]


    @api.onchange('employee_id')
    def _onchange_employee_id(self):
        if self.employee_id:
            lines = self._get_default_stakeholder_lines(self.employee_id)
            self.stakeholder_ids = [(5, 0, 0)] + [(0, 0, l) for l in lines]
            self.notification_recipient_ids = [(6, 0, [l['employee_id'] for l in lines if l.get('employee_id')])]

    @api.onchange('include_sub_level_staff', 'filter_coach_id', 'employee_id', 'start_date', 'end_date')
    def _onchange_delegate_options(self):
        # Preserve the assigned delegate when extending or editing dates on non-draft delegations
        if self.state != 'draft':
            return
        if not self.include_sub_level_staff and self.filter_coach_id:
            self.filter_coach_id = False
        self._compute_allowed_delegate_ids()
        allowed_ids = self.allowed_delegate_ids.ids
        delegate_id = (self.delegate_id._origin.id or self.delegate_id.id) if self.delegate_id else False
        if delegate_id and delegate_id not in allowed_ids:
            self.delegate_id = False
        return {
            'domain': {
                'delegate_id': [('id', 'in', allowed_ids)]
            }
        }

    def _get_default_stakeholder_lines(self, manager_employee):
        if not manager_employee:
            return []
        manager = manager_employee.sudo()
        lines = []

        # Fetch visible/accessible employee IDs for the current user environment
        accessible_emp_ids = set()
        if self.env.user and self.env.user.employee_id:
            accessible_emp_ids = set(self.env.user.employee_id._get_delegation_visible_employee_ids())

        def _emp_job_name(e):
            if not e:
                return ''
            if hasattr(e, 'job_position') and e.job_position:
                return e.job_position.name or ''
            if hasattr(e, 'job_id') and e.job_id:
                return e.job_id.name or ''
            if hasattr(e, 'job_name') and e.job_name:
                return e.job_name or ''
            return ''

        def _emp_dept_name(e):
            if not e or not e.department_id:
                return ''
            return e.department_id.name or ''

        # 1. Immediate Coach / Manager
        imm_coach = manager.coach_id or manager.parent_id
        if imm_coach and imm_coach.id != manager.id:
            emp_ref = imm_coach.id if imm_coach.id in accessible_emp_ids else False
            lines.append({
                'employee_id': emp_ref,
                'name': imm_coach.name or _('Direct Manager / Coach'),
                'work_email': imm_coach.work_email or '',
                'department_name': _emp_dept_name(imm_coach),
                'job_name': _emp_job_name(imm_coach),
                'category': 'Direct Manager / Coach',
            })

            # 2. Coach of Coach (Higher Leadership)
            coach_of_coach = imm_coach.coach_id or imm_coach.parent_id
            if coach_of_coach and coach_of_coach.id not in [manager.id, imm_coach.id]:
                emp_ref2 = coach_of_coach.id if coach_of_coach.id in accessible_emp_ids else False
                lines.append({
                    'employee_id': emp_ref2,
                    'name': coach_of_coach.name or _('Higher Leadership'),
                    'work_email': coach_of_coach.work_email or '',
                    'department_name': _emp_dept_name(coach_of_coach),
                    'job_name': _emp_job_name(coach_of_coach),
                    'category': 'Higher Leadership',
                })

        # 3. Direct Staff under manager
        direct_staff = self.env['hr.employee'].sudo().search([
            '|', ('coach_id', '=', manager.id), ('parent_id', '=', manager.id),
            ('id', '!=', manager.id)
        ])
        for st in direct_staff:
            emp_ref_st = st.id if st.id in accessible_emp_ids else False
            lines.append({
                'employee_id': emp_ref_st,
                'name': st.name or _('Direct Staff'),
                'work_email': st.work_email or '',
                'department_name': _emp_dept_name(st),
                'job_name': _emp_job_name(st),
                'category': 'Direct Staff',
            })

        # 4. Director - Talent Management Directorate / People Operations Management Director / HR Director
        talent_mgmt = self.env['hr.employee'].sudo().search([
            '|', '|', '|',
            ('job_position.name', 'ilike', 'Talent Management'),
            ('job_position.name', 'ilike', 'People Operations Management Director'),
            ('job_position.name', 'ilike', 'HR Director'),
            ('job_name', 'ilike', 'Talent Management')
        ])
        for tm in talent_mgmt:
            emp_ref_tm = tm.id if tm.id in accessible_emp_ids else False
            lines.append({
                'employee_id': emp_ref_tm,
                'name': tm.name or _('Director - Talent Management Directorate'),
                'work_email': tm.work_email or '',
                'department_name': _emp_dept_name(tm),
                'job_name': _emp_job_name(tm) or _('Director - Talent Management Directorate'),
                'category': 'Talent Management Directorate',
            })

        # 5. Chief People and Culture Officer
        cpc = self.env['hr.employee'].sudo().search([
            '|',
            ('job_position.name', 'ilike', 'Chief People and Culture'),
            ('job_name', 'ilike', 'Chief People and Culture')
        ])
        for c in cpc:
            emp_ref_c = c.id if c.id in accessible_emp_ids else False
            lines.append({
                'employee_id': emp_ref_c,
                'name': c.name or _('Chief People and Culture Officer'),
                'work_email': c.work_email or '',
                'department_name': _emp_dept_name(c),
                'job_name': _emp_job_name(c),
                'category': 'Corporate HR Leadership',
            })

        # Deduplicate lines by work_email or name + category
        seen_keys = set()
        unique_lines = []
        for l in lines:
            key = (l.get('employee_id'), (l.get('work_email') or '').strip().lower(), (l.get('name') or '').strip())
            if key not in seen_keys:
                seen_keys.add(key)
                unique_lines.append(l)
        return unique_lines

    def _get_default_notification_recipients(self):
        self.ensure_one()
        lines = self._get_default_stakeholder_lines(self.employee_id)
        return [l['employee_id'] for l in lines if l.get('employee_id')]

    def _set_default_notification_recipients(self):
        for rec in self:
            if not rec.employee_id:
                continue
            lines = self._get_default_stakeholder_lines(rec.employee_id)
            rec.stakeholder_ids.sudo().unlink()
            unique_lines = [(0, 0, l) for l in lines]
            recip_ids = [l['employee_id'] for l in lines if l.get('employee_id')]
            rec.sudo().write({
                'stakeholder_ids': unique_lines,
                'notification_recipient_ids': [(6, 0, recip_ids)]
            })

    def action_reset_default_recipients(self):
        for rec in self:
            rec._set_default_notification_recipients()




    # -------------------------------------------------------------------------
    # CONSTRAINS & VALIDATIONS
    # -------------------------------------------------------------------------
    @api.constrains('start_date', 'end_date', 'duration_days')
    def _check_delegation_dates(self):
        today = fields.Date.today()
        for rec in self:
            if rec.duration_days is not None and rec.duration_days < 1:
                raise ValidationError(_("Delegation duration (%s days) must be at least 1 day.") % rec.duration_days)
            if rec.end_date and rec.start_date and rec.end_date < rec.start_date:
                raise ValidationError(_("Delegation end date (%s) cannot be earlier than start date (%s).") % (rec.end_date, rec.start_date))

            # Validate start_date not in past for new manual records
            if rec.state == 'draft' and rec.start_date and rec.start_date < today:
                if not rec.leave_request_id and (self.env.context.get('check_past_date', True)):
                    raise ValidationError(_("Delegation start date (%s) cannot be in the past.") % rec.start_date)

    @api.constrains('employee_id')
    def _check_employee_is_coach(self):
        for rec in self:
            if rec.employee_id and not rec.is_manager_coach and not rec.leave_request_id:
                raise ValidationError(_(
                    "Employee '%s' is not listed as a direct coach or manager of any staff members. "
                    "Only managerial employees with direct staff under them can create delegation requests."
                ) % rec.employee_id.name)

    @api.constrains('employee_id', 'delegate_id')
    def _check_self_delegation(self):
        for rec in self:
            if rec.employee_id and rec.delegate_id and rec.employee_id.id == rec.delegate_id.id:
                raise ValidationError(_("An employee cannot delegate their authority to themselves."))

    @api.constrains('employee_id', 'delegate_id', 'start_date', 'end_date', 'state', 'active')
    def _check_no_overlapping_delegation(self):
        """Validates:
        1. A delegating manager (employee_id) cannot have multiple active/overlapping delegations.
        2. A delegate (delegate_id) cannot have multiple delegations assigned to them in the same period (duplicate delegation).
        3. Chained/Sub-delegation prevention: An employee who is currently an active delegate cannot delegate someone else.
        4. Selected delegate cannot already be delegating their own authority during this period.
        """
        for rec in self:
            if not (rec.employee_id and rec.delegate_id and rec.start_date and rec.end_date):
                continue
            if rec.state in ('cancelled', 'rejected') or not rec.active:
                continue

            # 1. Prevent duplicate/overlapping delegation by the same manager
            overlapping_manager = self.search([
                ('id', '!=', rec.id),
                ('employee_id', '=', rec.employee_id.id),
                ('state', 'not in', ('cancelled', 'rejected')),
                ('start_date', '<=', rec.end_date),
                ('end_date', '>=', rec.start_date),
            ], limit=1)
            if overlapping_manager:
                raise ValidationError(_(
                    "Manager '%(manager)s' already has an active delegation (%(ref)s, %(start)s to %(end)s) "
                    "that overlaps this period. Duplicate active delegations are not allowed."
                ) % {
                    'manager': rec.employee_id.name,
                    'ref': overlapping_manager.name,
                    'start': overlapping_manager.start_date,
                    'end': overlapping_manager.end_date,
                })

            # 2. Prevent duplicate delegation where the delegate is already assigned in this period
            overlapping_delegate = self.search([
                ('id', '!=', rec.id),
                ('delegate_id', '=', rec.delegate_id.id),
                ('state', 'not in', ('cancelled', 'rejected')),
                ('start_date', '<=', rec.end_date),
                ('end_date', '>=', rec.start_date),
            ], limit=1)
            if overlapping_delegate:
                raise ValidationError(_(
                    "Delegate '%(delegate)s' is already serving as a delegate in delegation (%(ref)s, %(start)s to %(end)s) "
                    "for '%(manager)s'. An employee cannot hold multiple overlapping active delegations."
                ) % {
                    'delegate': rec.delegate_id.name,
                    'ref': overlapping_delegate.name,
                    'start': overlapping_delegate.start_date,
                    'end': overlapping_delegate.end_date,
                    'manager': overlapping_delegate.employee_id.name,
                })

            # 3. Chained/Sub-delegation prevention: A delegated employee cannot delegate another person during their active delegation period
            serving_as_delegate = self.search([
                ('id', '!=', rec.id),
                ('delegate_id', '=', rec.employee_id.id),
                ('state', 'not in', ('cancelled', 'rejected')),
                ('start_date', '<=', rec.end_date),
                ('end_date', '>=', rec.start_date),
            ], limit=1)
            if serving_as_delegate:
                raise ValidationError(_(
                    "Employee '%(employee)s' cannot delegate authority because they are currently serving as a delegate "
                    "in delegation (%(ref)s, %(start)s to %(end)s) delegated by '%(manager)s'. "
                    "Delegated employees cannot sub-delegate authority during an active delegation period."
                ) % {
                    'employee': rec.employee_id.name,
                    'ref': serving_as_delegate.name,
                    'start': serving_as_delegate.start_date,
                    'end': serving_as_delegate.end_date,
                    'manager': serving_as_delegate.employee_id.name,
                })

            # 4. A chosen delegate cannot have already delegated their own authority during this period
            delegate_is_delegator = self.search([
                ('id', '!=', rec.id),
                ('employee_id', '=', rec.delegate_id.id),
                ('state', 'not in', ('cancelled', 'rejected')),
                ('start_date', '<=', rec.end_date),
                ('end_date', '>=', rec.start_date),
            ], limit=1)
            if delegate_is_delegator:
                raise ValidationError(_(
                    "Selected delegate '%(delegate)s' has delegated their own authority in delegation (%(ref)s, %(start)s to %(end)s). "
                    "An employee who has delegated their authority cannot be selected as a delegate during that period."
                ) % {
                    'delegate': rec.delegate_id.name,
                    'ref': delegate_is_delegator.name,
                    'start': delegate_is_delegator.start_date,
                    'end': delegate_is_delegator.end_date,
                })



    # -------------------------------------------------------------------------
    # CRUD HOOKS & NOTIFICATIONS
    # -------------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        is_hr = (
            self.env.user.has_group('hr.group_hr_manager')
            or self.env.user.has_group('base.group_system')
            or self.env.is_superuser()
        )

        for vals in vals_list:
            # Prevent bypassing coach approval on manual record creation
            if vals.get('state') == 'submitted' and not vals.get('leave_request_id') and not self.env.su:
                vals['state'] = 'draft'

            # Prevent non-coaches from creating delegation requests manually
            emp_id = vals.get('employee_id') or (self.env.user.employee_id.id if self.env.user.employee_id else False)
            if emp_id and not vals.get('leave_request_id') and not is_hr:
                count = self.env['hr.employee'].sudo().search_count([
                    '|',
                    ('coach_id', '=', emp_id),
                    ('parent_id', '=', emp_id)
                ])
                if count == 0:
                    emp = self.env['hr.employee'].sudo().browse(emp_id)
                    raise ValidationError(_(
                        "Employee '%s' is not listed as a direct coach or manager of any staff members. "
                        "Only managerial employees with direct staff under them can create delegation requests."
                    ) % (emp.name or _('User')))

            if self._is_placeholder_reference(vals.get('name')):
                vals['name'] = self._next_delegation_reference()

            # Synchronize start_date, duration_days, and end_date on create
            start_val = vals.get('start_date') or fields.Date.context_today(self)
            if 'end_date' in vals and 'duration_days' not in vals:
                start_d = fields.Date.to_date(start_val)
                end_d = fields.Date.to_date(vals['end_date'])
                if start_d and end_d and end_d >= start_d:
                    vals['duration_days'] = (end_d - start_d).days + 1
            elif 'duration_days' in vals:
                days = int(vals.get('duration_days') or 0)
                if days < 1:
                    raise ValidationError(_("Delegation duration (%s days) must be at least 1 day.") % days)
                vals['end_date'] = self._compute_end_date_from_duration(start_val, days)
            elif 'end_date' not in vals:
                vals['duration_days'] = vals.get('duration_days', 1)
                vals['end_date'] = self._compute_end_date_from_duration(start_val, vals['duration_days'])

        records = super().create(vals_list)
        for rec in records:
            valid_stakeholders = rec.stakeholder_ids.filtered(
                lambda s: s.work_email or s.department_name or s.job_name or (s.name and s.name != _('Employee') and s.name != 'Employee')
            )
            if not valid_stakeholders and rec.employee_id:
                rec._set_default_notification_recipients()
        return records


    def write(self, vals):
        if vals.get('state') == 'submitted' and not self.env.context.get('from_coach_approval') and not self.env.su:
            for rec in self:
                if rec.state != 'submitted' and not rec.leave_request_id:
                    raise UserError(_("Delegation requests can only become approved/active via Direct Coach approval."))

        if vals.get('state') in ('pending_approval', 'submitted') and not vals.get('name') and len(self) == 1:
            if self._is_placeholder_reference(self.name):
                vals['name'] = self._next_delegation_reference()

        if 'extend_delegate' in vals:
            for rec in self:
                if rec.state == 'submitted' and not rec.can_extend_delegate:
                    raise UserError(_("Only the delegator or their coach/manager can toggle 'Extend Delegate'."))

        if 'end_date' in vals and 'duration_days' not in vals:
            if len(self) > 1:
                for rec in self:
                    rec.write(dict(vals))
                return True
            if len(self) == 1:
                start_d = fields.Date.to_date(vals.get('start_date') or self.start_date)
                end_d = fields.Date.to_date(vals['end_date'])
                if start_d and end_d and end_d >= start_d:
                    vals['duration_days'] = (end_d - start_d).days + 1
        elif ('duration_days' in vals or 'start_date' in vals) and vals.get('state') != 'cancelled':
            if 'duration_days' in vals and int(vals.get('duration_days') or 0) < 1:
                raise ValidationError(_("Delegation duration (%s days) must be at least 1 day.") % vals.get('duration_days'))
            if len(self) > 1:
                for rec in self:
                    rec.write(dict(vals))
                return True
            if len(self) == 1:
                start_val = vals.get('start_date') or self.start_date
                days = vals.get('duration_days') if 'duration_days' in vals else (self.duration_days or 1)
                if start_val and days and int(days) >= 1:
                    vals['end_date'] = self._compute_end_date_from_duration(start_val, days)

        extended_recs = self.env['hr.employee.delegation']
        if 'end_date' in vals and vals.get('state') != 'cancelled':
            for rec in self:
                if rec.state == 'submitted':
                    is_extended = vals.get('extend_delegate', rec.extend_delegate)
                    if not is_extended:
                        raise UserError(_("Delegation end date cannot be modified unless 'Extend Delegate' is enabled."))
                    if not rec.can_extend_delegate:
                        raise UserError(_("Only the delegator or their coach/manager can extend the delegation end date."))
                    old_date = rec.end_date
                    new_date = vals.get('end_date')
                    if old_date and new_date and str(old_date) != str(new_date):
                        extended_recs |= rec
                        rec.message_post(body=_(
                            "Delegation End Date has been extended from <b>%s</b> to <b>%s</b>."
                        ) % (old_date, new_date))

        res = super().write(vals)
        if len(self) > 1 and vals.get('state') in ('pending_approval', 'submitted') and not vals.get('name'):
            for rec in self:
                if rec._is_placeholder_reference(rec.name):
                    super(HrEmployeeDelegation, rec).write({'name': rec._next_delegation_reference()})
        if extended_recs and not self.env.context.get('skip_delegation_sync'):
            extended_recs.with_context(delegation_extended=True)._sync_long_term_acting_records()
            extended_recs._sync_delegation_hierarchy()
        return res

    def unlink(self):
        for rec in self:
            if rec.state in ('pending_approval', 'submitted'):
                raise UserError(_("You cannot delete a pending or approved delegation. Please cancel it first."))
        return super().unlink()




    def _send_delegation_notifications(self):
        for rec in self:
            if rec.state != 'submitted':
                continue

            recip_tuples = []  # list of (emp_record_or_False, partner_record, display_name)
            seen_partner_ids = set()

            # Always notify delegate
            if rec.delegate_id:
                d_emp = rec.delegate_id.sudo()
                if d_emp.user_id and d_emp.user_id.partner_id:
                    p = d_emp.user_id.partner_id
                    seen_partner_ids.add(p.id)
                    recip_tuples.append((d_emp, p, d_emp.name))

            # Process stakeholder lines
            for st in rec.stakeholder_ids:
                emp = False
                partner = False
                display_name = st.name or _('Employee')
                if st.employee_id:
                    emp = st.employee_id.sudo()
                    display_name = emp.name
                    if emp.user_id and emp.user_id.partner_id:
                        partner = emp.user_id.partner_id
                elif st.work_email:
                    email_str = st.work_email.strip()
                    emp = self.env['hr.employee'].sudo().search([('work_email', '=ilike', email_str)], limit=1)
                    if emp:
                        display_name = emp.name
                        if emp.user_id and emp.user_id.partner_id:
                            partner = emp.user_id.partner_id
                    if not partner:
                        partner = self.env['res.partner'].sudo().search([('email', '=ilike', email_str)], limit=1)

                if partner and partner.id not in seen_partner_ids:
                    seen_partner_ids.add(partner.id)
                    recip_tuples.append((emp, partner, display_name))

            if not recip_tuples:
                continue

            all_partners = self.env['res.partner'].sudo().browse(list(seen_partner_ids))

            # Subscribe recipient partners as followers
            if all_partners:
                rec.sudo().message_subscribe(partner_ids=all_partners.ids)

            body = _(
                "<strong>Managerial Delegation Notice</strong><br/>"
                "<strong>Manager:</strong> %(manager)s<br/>"
                "<strong>Delegated Staff:</strong> %(delegate)s<br/>"
                "<strong>Period:</strong> %(start)s to %(end)s<br/>"
                "<strong>Reason:</strong> %(reason)s"
            ) % {
                'manager': rec.employee_id.name,
                'delegate': rec.delegate_id.name,
                'start': rec.start_date,
                'end': rec.end_date,
                'reason': rec.absence_reason or _('N/A'),
            }

            rec.sudo().message_post(
                body=Markup(body),
                partner_ids=all_partners.ids,
                message_type='comment',
                subtype_xmlid='mail.mt_comment'
            )

            # Send Direct 1-on-1 Discuss Channel message per recipient
            for emp, partner, display_name in recip_tuples:
                channel = rec._get_or_create_delegation_dm_channel(partner)
                if not channel:
                    _logger.error(
                        "Delegation %s: could not open/create a Discuss direct-message "
                        "channel with partner %s (id=%s); notification NOT delivered via Discuss.",
                        rec.name, partner.name, partner.id
                    )
                    continue

                if rec.delegate_id and emp and emp.id == rec.delegate_id.id:
                    # Specific Template for Delegated Employee
                    msg_body = f"""
                        <p>Dear {display_name},</p>
                        <p><b>{rec.employee_id.name}</b> has officially delegated you from <b>{rec.start_date}</b> to <b>{rec.end_date}</b>.</p>
                        <p><b>Delegation Details:</b></p>
                        <ul>
                            <li><b>Delegator:</b> {rec.employee_id.name}</li>
                            <li><b>Delegation Period:</b> {rec.start_date} to {rec.end_date}</li>
                            <li><b>Reason for Absence:</b> {rec.absence_reason or 'Official Mission / Managerial Operations'}</li>
                            <li><b>Status:</b> Approved / Active</li>
                        </ul>
                        <p>During this period, you are authorized to act on behalf of {rec.employee_id.name} for approvals and managerial operations under their jurisdiction.</p>
                        <p>Kindly review the delegation request in Bunna Bank ERP and process pending tasks accordingly.</p>
                        <p>Best regards,<br/>Bunna Bank</p>
                    """
                else:
                    # Specific Template for Notified Persons (Coaches, Directorate, Staff)
                    msg_body = f"""
                        <p>Dear {display_name},</p>
                        <p>Please be informed that <b>{rec.employee_id.name}</b> has officially delegated <b>{rec.delegate_id.name if rec.delegate_id else 'N/A'}</b> from <b>{rec.start_date}</b> to <b>{rec.end_date}</b>.</p>
                        <p><b>Delegation Details:</b></p>
                        <ul>
                            <li><b>Delegator:</b> {rec.employee_id.name}</li>
                            <li><b>Delegated Staff:</b> {rec.delegate_id.name if rec.delegate_id else 'N/A'}</li>
                            <li><b>Delegation Period:</b> {rec.start_date} to {rec.end_date}</li>
                            <li><b>Reason for Absence:</b> {rec.absence_reason or 'Official Mission / Managerial Operations'}</li>
                            <li><b>Status:</b> Approved / Active</li>
                        </ul>
                        <p>This is an automated notification for your records and operational awareness.</p>
                        <p>Best regards,<br/>Bunna Bank</p>
                    """

                try:
                    channel.message_post(
                        body=Markup(msg_body),
                        message_type='comment',
                        subtype_xmlid='mail.mt_comment',
                    )
                except Exception as e:
                    _logger.error(
                        "Delegation %s: failed to post Discuss direct message to partner %s: %s",
                        rec.name, partner.id, e
                    )



    def _get_or_create_delegation_dm_channel(self, partner):
        """Return a discuss.channel recordset for a 1-on-1 conversation with
        `partner`, compatible across Odoo discuss.channel API versions
        (Odoo 17+ uses `_get_or_create_chat`, older versions used
        `channel_get`). Always executed with sudo so it works regardless of
        the acting user's own Discuss/channel access rights.
        """
        self.ensure_one()
        Channel = self.env['discuss.channel'].sudo()
        channel = self.env['discuss.channel']
        try:
            if hasattr(Channel, '_get_or_create_chat'):
                channel = Channel._get_or_create_chat(partner.ids)
            elif hasattr(Channel, 'channel_get'):
                channel_info = Channel.channel_get(partner.ids)
                if channel_info and channel_info.get('id'):
                    channel = self.env['discuss.channel'].sudo().browse(channel_info['id'])
        except Exception as e:
            _logger.error(
                "Delegation %s: error opening Discuss DM channel with partner %s: %s",
                self.name, partner.id, e
            )
            return self.env['discuss.channel']
        return channel




    # -------------------------------------------------------------------------
    # TIME OFF / LEAVE HOOK
    # -------------------------------------------------------------------------
    @api.model
    def sync_delegation_from_leave(self, leave_record):
        """Creates or updates a delegation record automatically from a leave request."""
        if not leave_record or not leave_record.requester_name or not leave_record.delegated_name:
            return False

        start_dt = leave_record.start_date
        end_dt = leave_record.end_date
        if not start_dt or not end_dt:
            return False

        existing = self.search([
            ('leave_request_id', '=', leave_record.id)
        ], limit=1)

        vals = {
            'employee_id': leave_record.requester_name.id,
            'delegate_id': leave_record.delegated_name.id,
            'start_date': start_dt,
            'end_date': end_dt,
            'absence_reason': _("Leave (%s)") % (dict(leave_record._fields['leave_reason'].selection).get(leave_record.leave_reason, 'Leave') if hasattr(leave_record, 'leave_reason') and leave_record.leave_reason else 'Leave'),
            'leave_request_id': leave_record.id,
            'state': 'submitted',
        }


        # sudo(): this is a system-triggered sync (from a leave request that may be
        # created/approved by HR staff other than the delegating manager). The new
        # stricter create/write record rules on hr.employee.delegation only allow a
        # user to create/edit delegations where they are the delegator, so this
        # automated path must bypass those rules the same way it already bypasses
        # the "no past start date" check via context.
        if existing:
            res = existing.sudo().with_context(check_past_date=False).write(vals)
            existing._sync_long_term_acting_records()
            existing._sync_delegation_hierarchy()
            return existing
        else:
            res = self.sudo().with_context(check_past_date=False).create(vals)
            res._sync_long_term_acting_records()
            res._sync_delegation_hierarchy()
            return res

    @api.model
    def _cron_sync_delegation_hierarchy(self):
        """Cron action to automatically maintain manager hierarchy during delegations."""
        self.sudo()._sync_delegation_hierarchy()

    def _sync_delegation_hierarchy(self):
        """Maintains dynamic manager hierarchy based on active delegations.
        When Mr A delegates Mr B, all employees under Mr A (parent_id = Mr A)
        are automatically updated to Mr B for the duration of delegation.
        When delegation expires or is cancelled, their manager is restored to Mr A.
        """
        today = fields.Date.today()
        Employee = self.env['hr.employee'].sudo()

        # 1. Revert expired or cancelled delegations
        expired_subordinates = Employee.search([('active_delegation_id', '!=', False)])
        for emp in expired_subordinates:
            del_rec = emp.active_delegation_id
            if not del_rec or del_rec.state != 'submitted' or del_rec.start_date > today or del_rec.end_date < today:
                orig_mgr = emp.delegated_from_manager_id
                if orig_mgr:
                    emp.write({
                        'parent_id': orig_mgr.id,
                        'coach_id': orig_mgr.id,
                        'planning_parent_id': orig_mgr.id,
                        'delegated_from_manager_id': False,
                        'active_delegation_id': False,
                    })
                else:
                    emp.write({'active_delegation_id': False})

        # 1b. Update expired long-term delegations' Supplementary Role & Job History records
        expired_long_term = self.sudo().search([
            ('state', '=', 'submitted'),
            ('end_date', '<', today),
            ('supplementary_role_id', '!=', False),
            ('supplementary_role_id.state', '=', 'approved'),
        ])
        for del_rec in expired_long_term:
            supp_ref = del_rec.supplementary_role_id.reference
            del_rec._terminate_long_term_acting_records(
                end_date=del_rec.end_date,
                reason=_("Delegation period expired on %s.") % del_rec.end_date,
            )
            del_rec.sudo().message_post(body=Markup(_(
                "Delegation period expired on <b>%s</b>. Supplementary Role <b>%s</b> "
                "has been updated to Revoked with historical records preserved."
            ) % (del_rec.end_date, supp_ref)))

        # 2. Apply active submitted delegations
        active_delegations = self.sudo().search([
            ('state', '=', 'submitted'),
            ('start_date', '<=', today),
            ('end_date', '>=', today),
        ])
        for del_rec in active_delegations:
            delegator = del_rec.employee_id  # Mr A
            delegate = del_rec.delegate_id    # Mr B
            if not delegator or not delegate:
                continue

            subordinates = Employee.search([
                '|',
                ('parent_id', '=', delegator.id),
                ('delegated_from_manager_id', '=', delegator.id)
            ])
            for sub in subordinates:
                if sub.id == delegate.id:
                    continue
                if not sub.delegated_from_manager_id:
                    sub.delegated_from_manager_id = delegator.id
                sub.write({
                    'active_delegation_id': del_rec.id,
                    'parent_id': delegate.id,
                    'coach_id': delegate.id,
                    'planning_parent_id': delegate.id,
                })


class HrEmployeeDelegationStakeholder(models.Model):
    _name = "hr.employee.delegation.stakeholder"
    _description = "Delegation Notification Employee"
    _order = "id asc"

    delegation_id = fields.Many2one('hr.employee.delegation', string="Delegation", ondelete='cascade', required=True)
    employee_id = fields.Many2one('hr.employee', string="Employee Reference", ondelete='set null')
    name = fields.Char(string="Employee Name", required=True, default=lambda self: _('Employee'))
    work_email = fields.Char(string="Work Email")
    department_name = fields.Char(string="Department")
    job_name = fields.Char(string="Job Position")
    category = fields.Char(string="Role / Category", default="Direct Staff")

    @api.onchange('employee_id')
    def _onchange_employee_id(self):
        if self.employee_id:
            emp = self.employee_id.sudo()
            self.name = emp.name or _('Employee')
            self.work_email = emp.work_email or ''
            self.department_name = emp.department_id.name if emp.department_id else ''
            self.job_name = emp.job_position.name if (hasattr(emp, 'job_position') and emp.job_position) else (emp.job_name or '')
            self.category = "Selected Employee"

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('employee_id'):
                emp = self.env['hr.employee'].sudo().browse(vals['employee_id'])
                if not vals.get('name'):
                    vals['name'] = emp.name or _('Employee')
                if not vals.get('work_email'):
                    vals['work_email'] = emp.work_email or ''
                if not vals.get('department_name') and emp.department_id:
                    vals['department_name'] = emp.department_id.name or ''
                if not vals.get('job_name'):
                    vals['job_name'] = emp.job_position.name if (hasattr(emp, 'job_position') and emp.job_position) else (emp.job_name or '')
            elif not vals.get('name'):
                vals['name'] = _('Employee')
        return super().create(vals_list)

    def write(self, vals):
        if 'employee_id' in vals and vals.get('employee_id'):
            emp = self.env['hr.employee'].sudo().browse(vals['employee_id'])
            if 'name' not in vals or not vals.get('name'):
                vals['name'] = emp.name or _('Employee')
            if 'work_email' not in vals:
                vals['work_email'] = emp.work_email or ''
            if 'department_name' not in vals and emp.department_id:
                vals['department_name'] = emp.department_id.name or ''
            if 'job_name' not in vals:
                vals['job_name'] = emp.job_position.name if (hasattr(emp, 'job_position') and emp.job_position) else (emp.job_name or '')
        elif 'name' in vals and not vals.get('name'):
            vals['name'] = _('Employee')
        return super().write(vals)

