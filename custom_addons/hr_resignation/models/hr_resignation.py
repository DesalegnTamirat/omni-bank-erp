from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError
from datetime import timedelta
import os
import base64
import time
import requests
import logging
_logger = logging.getLogger(__name__)
_CBS_OD_LAST_WARN_TS = 0.0
_CLEARANCE_DONE_STATES = ('cleared',)
_SEPARATED_RESIGNATION_STATES = ('settled', 'completed')
_APPROVED_RESIGNATION_STATES = (
    'approved', 'release_date_set', 'handover_completed',
    'clearance_in_progress', 'cleared', 'settled', 'completed',
)


class HrResignation(models.Model):
    """
    HR Resignation Request
    Manages the end-to-end workflow of an employee's separation from the company,
    including request submission, manager  review, HR approval, clearance tasks,
    exit interviews, and final settlement.
    """
    _name = 'hr.resignation'
    _description = 'HR Resignation Request'
    _inherit = ['mail.thread', 'mail.activity.mixin']

    _rec_name = 'name'
    _order = 'id desc'

    # A tuple of clearance states considered as 'completed'
    _clearance_done_states = ('cleared',)

    def init(self):
        super().init()
        self.env.cr.execute(
            "CREATE INDEX IF NOT EXISTS hr_resignation_emp_state_idx "
            "ON hr_resignation (employee_id, state)"
        )

    # ── Identity ──────────────────────────────────────────────────────
    active = fields.Boolean(string='Active', default=True, index=True, tracking=True)
    deleted_by_id = fields.Many2one('res.users', string='Deleted By', readonly=True, copy=False)
    deleted_date = fields.Datetime(string='Deleted Date', readonly=True, copy=False)
    external_guarantee_ids = fields.One2many(
        'hr.resignation.external.guarantee', 'resignation_id',
        string='External Guarantees', copy=False,
    )
    external_guarantee_display = fields.Html(
        string='External Guarantees Summary',
        compute='_compute_external_guarantee_display',
    )

    @api.depends('employee_id', 'external_guarantee_ids', 'external_guarantee_ids.organization_name', 'external_guarantee_ids.guaranteed_person')
    def _compute_external_guarantee_display(self):
        for rec in self:
            items = []
            for g in rec.external_guarantee_ids:
                items.append(f"<li><strong>{g.guaranteed_person or ''}</strong> — {g.organization_name or ''}</li>")

            if rec.employee_id and 'guarentees.details' in self.env:
                g_recs = self.env['guarentees.details'].sudo().search([
                    ('employee_id', '=', rec.employee_id.id),
                    ('type', '=', 'external'),
                    ('state', '=', 'active'),
                ])
                for g in g_recs:
                    person = g.external_person_name or ''
                    org = g.name_of_institution or ''
                    if person or org:
                        items.append(f"<li><strong>{person}</strong>{(' — ' + org) if org else ''}</li>")

            if items:
                rec.external_guarantee_display = f"<ul class='mb-0 ps-3'>{''.join(items)}</ul>"
            else:
                rec.external_guarantee_display = "<span class='text-muted'>None</span>"
    name = fields.Char(
        string='Reference', default=lambda self: _('New'),
        readonly=True, copy=False)

    initiated_by = fields.Selection([
        ('employee', 'Employee'),
        ('company', 'Company'),
    ], required=True, default='employee',
        string='Initiated By',
        help='Employee: the employee requested to leave.\n'
             'Company: the company is ending the employment.')

    initiated_by_user_id = fields.Many2one(
        'res.users',
        string='Initiated By (User)',
        readonly=True,
        copy=False,
        help='The POMD/HR user who created this company-initiated resignation.'
    )

    certificate_signing_mode = fields.Selection(
        [
            ('digital', 'Digital (Include Uploaded Signature and Stamp)'),
            ('manual', 'Manual (Print Blank for Physical Hand Signing and Stamping)'),
        ],
        string="Certificate Print Option",
        default='digital',
        help="Controls how this certificate is printed."
    )
    acceptance_signing_mode = fields.Selection(
        [
            ('digital', 'Digital (Include Uploaded Signature and Stamp)'),
            ('manual', 'Manual (Print Blank for Physical Hand Signing and Stamping)'),
        ],
        string="Acceptance Letter Print Option",
        default='digital',
        help="Controls how the Acceptance Letter signature/stamp is printed."
    )

    @api.model
    def _default_resignation_type_id(self):
        # Automatically pre-fill Voluntary Resignation
        sep_type = self.env['hr.separation.type'].search([('code', '=', 'voluntary')], limit=1)
        if not sep_type:
            sep_type = self.env['hr.separation.type'].search([('is_company_terminated', '=', False)], limit=1)
        return sep_type.id if sep_type else False

    resignation_type_id = fields.Many2one(
        'hr.separation.type',
        string='Separation Type',
        required=True,
        index=True,
        default=lambda self: self._default_resignation_type_id(),
        ondelete='restrict',
        help='Select the separation type that applies to this case. '
             'Types are managed in Configuration → Separation Types.')

    is_company_terminated = fields.Boolean(
        related='resignation_type_id.is_company_terminated',
        readonly=True,
        store=True,
        string="Is Company Terminated?"
    )

    bypass_handover = fields.Boolean(
        related='resignation_type_id.bypass_handover',
        readonly=True,
        store=True,
        string="Bypass Handover"
    )

    # ── Employee Info ─────────────────────────────────────────────────
    employee_id = fields.Many2one(
        'hr.employee', required=True, index=True,
        default=lambda self: self.env['hr.employee'].sudo().search(
            [('user_id', '=', self.env.uid)], limit=1)
    )

    employee_sudo_name = fields.Char(
        string='Employee',
        compute='_compute_employee_sudo_name',
        help='Bypasses strict hierarchy rules to display employee name.'
    )

    employee_user_id = fields.Many2one('res.users', related='employee_id.user_id', store=True, compute_sudo=True)
    coach_user_id = fields.Many2one('res.users', related='coach_id.user_id', store=True, compute_sudo=True)

    @api.depends('employee_id', 'employee_id.job_position.employee_category', 'employee_id.job_id.employee_category', 'job_id.employee_category')
    def _compute_employee_sudo_name(self):
        for rec in self:
            rec.employee_sudo_name = rec.employee_id.sudo().name if rec.employee_id else ''
    department_id = fields.Many2one('hr.department', readonly=True, store=True, index=True,
                                    compute='_compute_employee_info')
    job_id = fields.Many2one('hr.job', string='Job Position', readonly=True, store=True, index=True,
                             compute='_compute_employee_info')
    coach_id = fields.Many2one('hr.employee', string='Coach', readonly=True, store=True, index=True,
                                 compute='_compute_employee_info')
    is_current_manager = fields.Boolean(compute='_compute_is_current_manager')
    can_act_as_manager = fields.Boolean(compute='_compute_can_act_as_manager')
    is_hr_user = fields.Boolean(compute='_compute_is_hr_user')
    can_hr_approve = fields.Boolean(compute='_compute_can_hr_approve')
    can_issue_certificate = fields.Boolean(compute='_compute_can_issue_certificate')
    is_direct_manager = fields.Boolean(compute='_compute_is_direct_manager')
    is_my_team = fields.Boolean(
        string='Is My Team',
        compute='_compute_is_my_team',
        search='_search_is_my_team'
    )

    # ── Delegation Support Helpers ────────────────────────────────────

    @api.model
    def _is_user_acting_delegate(self, user, manager_employee):
        """Check if `user` is an active delegate of `manager_employee` today."""
        if not user or not manager_employee:
            return False
        today = fields.Date.today()
        user_emp = user.employee_id
        if not user_emp:
            return False
        delegation = self.env['hr.employee.delegation'].sudo().search([
            ('employee_id', '=', manager_employee.id),
            ('delegate_id', '=', user_emp.id),
            ('state', '=', 'submitted'),
            ('start_date', '<=', today),
            ('end_date', '>=', today),
        ], limit=1)
        return bool(delegation)

    @api.model
    def _get_active_delegates_for_employee(self, employee):
        """Return active delegate users for `employee` today."""
        if not employee:
            return self.env['res.users']
        today = fields.Date.today()
        delegations = self.env['hr.employee.delegation'].sudo().search([
            ('employee_id', '=', employee.id),
            ('state', '=', 'submitted'),
            ('start_date', '<=', today),
            ('end_date', '>=', today),
        ])
        return delegations.mapped('delegate_id.user_id').filtered(lambda u: u.active)

    @api.model
    def _is_resignation_initiator_or_hr(self, user=None):
        """Return True if user holds POMD Officer, HR Manager, or Administrator role."""
        user = user or self.env.user
        return bool(
            user and (
                user.has_group('hr_resignation.group_pomd_officer')
                or user.has_group('hr_resignation.group_resignation_hr_manager')
                or user.has_group('hr_resignation.group_resignation_admin')
                or user.has_group('base.group_system')
            )
        )

    @api.model
    def _is_user_acting_hr_manager(self, user):
        """Check if `user` is an HR Manager directly, or is acting as an active delegate of an HR Manager."""
        if not user:
            return False
        if (user.has_group('hr_resignation.group_resignation_hr_manager') or
            user.has_group('base.group_system') or
            user.has_group('hr_resignation.group_resignation_admin')):
            return True
        user_emp = user.employee_id
        if not user_emp:
            return False
        today = fields.Date.today()
        hr_group = self.env.ref('hr_resignation.group_resignation_hr_manager', raise_if_not_found=False)
        if not hr_group:
            return False
        hr_mgr_emps = hr_group.sudo().user_ids.filtered(lambda u: u.active).mapped('employee_id')
        if not hr_mgr_emps:
            return False
        delegation = self.env['hr.employee.delegation'].sudo().search([
            ('employee_id', 'in', hr_mgr_emps.ids),
            ('delegate_id', '=', user_emp.id),
            ('state', '=', 'submitted'),
            ('start_date', '<=', today),
            ('end_date', '>=', today),
        ], limit=1)
        return bool(delegation)

    @api.model
    def _get_acting_delegation(self, user, manager_employee):
        """Return the active delegation record if `user` is currently acting on behalf of `manager_employee`."""
        if not user or not manager_employee:
            return False
        user_emp = user.employee_id
        if not user_emp:
            return False
        today = fields.Date.today()
        return self.env['hr.employee.delegation'].sudo().search([
            ('employee_id', '=', manager_employee.id),
            ('delegate_id', '=', user_emp.id),
            ('state', '=', 'submitted'),
            ('start_date', '<=', today),
            ('end_date', '>=', today),
        ], limit=1)

    @api.model
    def _get_acting_hr_delegation(self, user):
        """Return the active delegation record if `user` is acting on behalf of an HR Manager."""
        if not user:
            return False
        user_emp = user.employee_id
        if not user_emp:
            return False
        today = fields.Date.today()
        hr_group = self.env.ref('hr_resignation.group_resignation_hr_manager', raise_if_not_found=False)
        if not hr_group:
            return False
        hr_mgr_emps = hr_group.sudo().user_ids.filtered(lambda u: u.active).mapped('employee_id')
        if not hr_mgr_emps:
            return False
        return self.env['hr.employee.delegation'].sudo().search([
            ('employee_id', 'in', hr_mgr_emps.ids),
            ('delegate_id', '=', user_emp.id),
            ('state', '=', 'submitted'),
            ('start_date', '<=', today),
            ('end_date', '>=', today),
        ], limit=1)

    @api.model
    def _get_delegation_visible_resignation_ids(self):
        """Used in ir.rule domain force for acting delegates."""
        emp = self.env.user.employee_id
        if not emp:
            return []
        today = fields.Date.today()
        active_delegations = self.env['hr.employee.delegation'].sudo().search([
            ('delegate_id', '=', emp.id),
            ('state', '=', 'submitted'),
            ('start_date', '<=', today),
            ('end_date', '>=', today),
        ])
        if not active_delegations:
            return []

        delegator_emps = active_delegations.mapped('employee_id')
        delegator_users = delegator_emps.mapped('user_id').filtered(lambda u: u)

        # Check if any delegator is an HR Manager / POMD / Admin
        hr_group = self.env.ref('hr_resignation.group_resignation_hr_manager', raise_if_not_found=False)
        pomd_group = self.env.ref('hr_resignation.group_pomd_officer', raise_if_not_found=False)
        is_acting_hr = False
        if hr_group and any(u in hr_group.user_ids for u in delegator_users):
            is_acting_hr = True
        if pomd_group and any(u in pomd_group.user_ids for u in delegator_users):
            is_acting_hr = True

        if is_acting_hr:
            return self.sudo().search([]).ids

        # Otherwise: visible if delegator is coach_id, direct manager (parent_id), or responsible for clearance
        visible = self.sudo().search([
            '|', '|',
            ('coach_id', 'in', delegator_emps.ids),
            ('employee_id.parent_id', 'in', delegator_emps.ids),
            ('clearance_line_ids.responsible_user', 'in', delegator_users.ids),
        ])
        return visible.ids

    def _compute_is_direct_manager(self):
        current_user = self.env.user
        for rec in self:
            is_mgr = False
            if rec.coach_id and rec.coach_id.sudo().user_id == current_user:
                is_mgr = True
            elif rec.coach_id and rec._is_user_acting_delegate(current_user, rec.coach_id):
                is_mgr = True
            elif rec.employee_id and rec.employee_id.parent_id and rec.employee_id.sudo().parent_id.user_id == current_user:
                is_mgr = True
            elif rec.employee_id and rec.employee_id.parent_id and rec._is_user_acting_delegate(current_user, rec.employee_id.parent_id):
                is_mgr = True
            rec.is_direct_manager = is_mgr

    @api.model
    def _is_resignation_admin(self, user=None):
        """Return True when the user holds Resignation Admin or System Admin rights."""
        user = user or self.env.user
        return bool(user and (
            user.has_group('base.group_system')
            or user.has_group('hr_resignation.group_resignation_admin')
        ))

    @api.depends_context('uid')
    @api.depends('coach_id', 'employee_id')
    def _compute_can_act_as_manager(self):
        """Allow Direct Manager/delegate or Admin to perform manager handover/release actions, never on own resignation."""
        current_user = self.env.user
        is_admin = self._is_resignation_admin(current_user)
        for rec in self:
            is_own = bool(rec.employee_id and rec.employee_id.sudo().user_id == current_user)
            rec.can_act_as_manager = False if is_own else bool(rec.is_current_manager or is_admin)

    @api.depends_context('uid')
    def _compute_is_hr_user(self):
        user = self.env.user
        is_role = self._is_resignation_initiator_or_hr(user)
        for rec in self:
            rec.is_hr_user = is_role or rec._is_user_acting_hr_manager(user)

    @api.depends_context('uid')
    def _compute_can_hr_approve(self):
        is_acting_hr = self._is_user_acting_hr_manager(self.env.user)
        for rec in self:
            is_own = bool(rec.employee_id and rec.employee_id.sudo().user_id == self.env.user)
            rec.can_hr_approve = False if is_own else is_acting_hr

    def _check_not_own_resignation(self, action_label='process your own resignation'):
        for rec in self:
            if rec.employee_id and rec.employee_id.sudo().user_id == self.env.user:
                raise UserError(_('You are not authorized to %s.') % action_label)

    @api.depends_context('uid')
    def _compute_can_issue_certificate(self):
        user = self.env.user
        for rec in self:
            is_own = bool(rec.employee_id and rec.employee_id.sudo().user_id == user)
            rec.can_issue_certificate = False if is_own else (
                rec._is_user_acting_hr_manager(user) or
                user.has_group('hr_resignation.group_pomd_officer') or
                user.has_group('base.group_system')
            )

    def _compute_is_my_team(self):
        current_user = self.env.user
        current_emp = current_user.employee_id
        today = fields.Date.today()
        delegator_emp_ids = set()
        if current_emp:
            delegations = self.env['hr.employee.delegation'].sudo().search([
                ('delegate_id', '=', current_emp.id),
                ('state', '=', 'submitted'),
                ('start_date', '<=', today),
                ('end_date', '>=', today),
            ])
            delegator_emp_ids = set(delegations.mapped('employee_id.id'))

        for rec in self:
            is_team = False
            # Check coach
            if rec.coach_id and (rec.coach_id.sudo().user_id == current_user or rec.coach_id.id in delegator_emp_ids):
                is_team = True
            # Check direct manager (parent_id)
            elif rec.employee_id and rec.employee_id.parent_id and (
                rec.employee_id.sudo().parent_id.user_id == current_user or rec.employee_id.parent_id.id in delegator_emp_ids
            ):
                is_team = True
            rec.is_my_team = is_team

    def _search_is_my_team(self, operator, value):
        current_user = self.env.user
        current_emp = current_user.employee_id
        today = fields.Date.today()
        delegator_emp_ids = []
        if current_emp:
            delegations = self.env['hr.employee.delegation'].sudo().search([
                ('delegate_id', '=', current_emp.id),
                ('state', '=', 'submitted'),
                ('start_date', '<=', today),
                ('end_date', '>=', today),
            ])
            delegator_emp_ids = delegations.mapped('employee_id.id')

        mgr_emp_ids = ([current_emp.id] if current_emp else []) + delegator_emp_ids

        team_domain = [
            '|', '|', '|',
            ('coach_id.user_id', '=', current_user.id),
            ('employee_id.parent_id.user_id', '=', current_user.id),
            ('coach_id', 'in', mgr_emp_ids),
            ('employee_id.parent_id', 'in', mgr_emp_ids),
        ]

        is_positive = False
        if operator in ('=', '=='):
            is_positive = bool(value)
        elif operator in ('!=', '<>'):
            is_positive = not bool(value)
        elif operator == 'in':
            is_positive = any(value) if hasattr(value, '__iter__') else bool(value)
        elif operator == 'not in':
            is_positive = not any(value) if hasattr(value, '__iter__') else not bool(value)

        if is_positive:
            return team_domain
        else:
            return ['!'] + team_domain
    operating_unit_id = fields.Many2one('operating.unit', readonly=True, store=True,
                                        compute='_compute_employee_info')
    current_version_id = fields.Many2one('hr.version', string='Current Contract', readonly=True, store=True,
                                         compute='_compute_employee_info')
    joined_date = fields.Date(compute='_compute_joined_date', store=True, readonly=True,
                             string='Join Date')
    job_category = fields.Char(string='Job Category', compute='_compute_job_category', store=False, readonly=True)

    @api.depends('employee_id', 'employee_id.job_position.employee_category', 'employee_id.job_id.employee_category', 'job_id.employee_category')
    def _compute_job_category(self):
        for rec in self:
            emp = rec.employee_id.sudo() if rec.employee_id else False
            job_pos = (emp.job_position or emp.job_id or rec.job_id) if emp else rec.job_id
            if job_pos and 'employee_category' in job_pos._fields and job_pos.employee_category:
                rec.job_category = dict(job_pos._fields['employee_category'].selection).get(job_pos.employee_category, job_pos.employee_category)
            else:
                rec.job_category = ''
    basic_salary = fields.Float(string='Basic Salary', compute='_compute_employee_info', store=True, readonly=True)
    total_accrued_leave = fields.Float(string='Total Accrued Leave', compute='_compute_leave_balances', store=True, readonly=True)
    total_scheduled_leave = fields.Float(string='Total Scheduled Leave', compute='_compute_leave_balances', store=True, readonly=True)
    rssa = fields.Float(string='RSSA (Total Loan Taken)', compute='_compute_rssa_info', store=True, readonly=False)
    rssa_od_guarantier = fields.Char(string='RSSA/OD Guarantier', compute='_compute_rssa_info', store=True, readonly=False)
    liability = fields.Float(
        string='Notice Period Liability',
        compute='_compute_liability',
        store=True,
        readonly=True,
        help="It is going to be deducted or he has to pay his one month salary when he does not accept the notice period."
    )

    @api.depends('notice_period_accepted', 'basic_salary')
    def _compute_liability(self):
        for rec in self:
            if rec.notice_period_accepted == 'no':
                rec.liability = rec.basic_salary
            else:
                rec.liability = 0.0

    def _resolve_version_sudo(self, emp=None):
        """Return a sudo-ed hr.version contract for this resignation or employee."""
        self.ensure_one()
        emp_su = (emp or self.employee_id).sudo() if (emp or self.employee_id) else False
        ver = self.current_version_id or (emp_su.current_version_id if emp_su else False)
        return ver.sudo() if ver else False

    @api.depends('employee_id', 'employee_id.job_position.employee_category', 'employee_id.job_id.employee_category', 'job_id.employee_category')
    def _compute_employee_info(self):
        for rec in self:
            emp = rec.employee_id.sudo()
            if not emp:
                rec.department_id = False
                rec.job_id = False
                rec.coach_id = False
                rec.operating_unit_id = False
                rec.current_version_id = False
                rec.basic_salary = 0.0
                rec.job_category = ''
                continue
            rec.department_id = emp.department_id
            rec.job_id = emp.job_position
            rec.coach_id = emp.coach_id or emp.parent_id
            rec.operating_unit_id = (
                getattr(emp, 'default_operating_unit_id', False)
                or getattr(emp, 'operating_unit_id', False)
                or (emp.department_id.operating_unit_id if emp.department_id and hasattr(emp.department_id, 'operating_unit_id') else False)
            )
            # Forcefully search for the contract in hr.version (including archived/closed fallback)
            emp_id = emp._origin.id if hasattr(emp, '_origin') and emp._origin else emp.id
            Version = self.env['hr.version'].with_context(active_test=False).sudo()
            domain = [('employee_id', '=', emp_id), ('active', '=', True), ('state', 'in', ['open', 'probation'])]
            contract = Version.search(domain, limit=1)

            if not contract:
                contract = getattr(emp, 'contract_id', False) or getattr(emp, 'current_version_id', False)
                if not contract:
                    contract = Version.search([
                        ('employee_id', '=', emp_id)
                    ], order='active desc, id desc', limit=1)
            contract = contract.sudo() if contract else False

            rec.current_version_id = contract
            wage = contract.wage if (contract and hasattr(contract, 'wage') and contract.wage) else (getattr(emp, 'wage', 0.0) or 0.0)
            if not wage or wage <= 0:
                view_data = self.env['hr.resignation.settlement'].sudo()._get_employee_allowance_view_data(emp, contract=contract)
                if view_data and view_data.get('basic_salary', 0.0) > 0:
                    wage = view_data['basic_salary']
            rec.basic_salary = wage

            # Fetch job category (Managerial / Non Managerial) from the employee's job position
            job_pos = emp.job_position or emp.job_id or rec.job_id
            if job_pos and 'employee_category' in job_pos._fields and job_pos.employee_category:
                rec.job_category = dict(job_pos._fields['employee_category'].selection).get(job_pos.employee_category, job_pos.employee_category)
            else:
                rec.job_category = ''

            if not rec.rssa:
                try:
                    rec._compute_rssa_info()
                except Exception as e:
                    _logger.warning("Error computing RSSA on approval: %s", e)

    @api.depends('employee_id', 'release_date', 'expected_last_day')
    def _compute_leave_balances(self):
        for rec in self:
            emp = rec.employee_id.sudo()
            if not emp:
                rec.total_accrued_leave = 0.0
                rec.total_scheduled_leave = 0.0
                continue
            active_emp = emp._origin if hasattr(emp, '_origin') and emp._origin else emp
            raw_as_of = rec.release_date or rec.expected_last_day
            if raw_as_of:
                as_of_date = raw_as_of - timedelta(days=1)
                if emp.start_date and as_of_date < emp.start_date:
                    as_of_date = raw_as_of
            else:
                as_of_date = fields.Date.context_today(rec)
            balances = self.env['hr.leave'].sudo()._get_leave_balances(active_emp, as_of_date=as_of_date)
            rec.total_accrued_leave = balances.get('accrued', 0.0)
            rec.total_scheduled_leave = balances.get('scheduled', 0.0)

    @api.onchange('employee_id')
    def _onchange_employee_id(self):
        if self.employee_id:
            self._compute_employee_info()
            self._compute_leave_balances()
            self._compute_rssa_info()

    def _get_cbs_api_token(self, feature_name="CBS", force_refresh=False):
        """Authenticate with CBS API using the settlement model configuration."""
        Settlement = self.env['hr.resignation.settlement']
        if hasattr(Settlement, '_get_cbs_api_token'):
            return Settlement._get_cbs_api_token(feature_name=feature_name, force_refresh=force_refresh)
        raise UserError(_("CBS authentication method not found in Settlement model."))

    def action_fetch_cbs_rssa(self):
        """Manually re-fetch OD/RSSA loan from CBS API."""
        self._compute_rssa_info()
        return True

    @api.model
    def _is_employee_separated(self, emp):
        """Return True only when BOTH hr.employee is archived and res.users is disabled or absent."""
        if not emp:
            return False
        emp_su = emp.with_context(active_test=False).sudo()
        return (not emp_su.active) and (not emp_su.user_id or not emp_su.user_id.sudo().active)

    @api.model
    def _is_contract_deactivated(self, emp):
        """Return True when employee has hr.version records and none are active & open/running."""
        if not emp or 'hr.version' not in self.env:
            return False
        emp_id = emp._origin.id if hasattr(emp, '_origin') and emp._origin else emp.id
        versions = self.env['hr.version'].with_context(active_test=False).sudo().search([
            ('employee_id', '=', emp_id),
        ])
        if not versions:
            return False
        return not any(v.active and v.state not in ('close', 'cancel') for v in versions)

    @api.model
    def _is_borrower_separated(self, emp):
        """Return True when a guaranteed borrower qualifies as separated/resigned:
        1. Employee has a resignation in settled/completed state (even if hr.version is still open before release date or certificate issuance), OR
        2. Contract in hr.version is deactivated/closed (with approved resignation or no resignation record), OR
        3. Legacy zero-version fallback when employee+user are archived.
        (hr.employee deactivation is optional.)
        """
        if not emp:
            return False
        emp_id = emp._origin.id if hasattr(emp, '_origin') and emp._origin else emp.id
        resignations = self.env['hr.resignation'].sudo().search([
            ('employee_id', '=', emp_id),
            ('deleted_date', '=', False),
        ])
        if any(r.state in _SEPARATED_RESIGNATION_STATES for r in resignations):
            return True

        contract_deactivated = self._is_contract_deactivated(emp)
        has_approved_resignation = any(
            r.state in _APPROVED_RESIGNATION_STATES for r in resignations
        )
        if contract_deactivated and (has_approved_resignation or not resignations):
            return True

        versions_exist = bool(
            'hr.version' in self.env and self.env['hr.version'].with_context(active_test=False).sudo().search_count([
                ('employee_id', '=', emp_id),
            ])
        )
        if not versions_exist and self._is_employee_separated(emp):
            return True
        return False

    @api.model
    def _get_borrower_cbs_od_unpaid(self, emp, timeout=(2.0, 5.0), return_status=False, return_account=False):
        """Fetch live CBS OD/RSSA unpaid balance for a borrower. Returns 0.0 when
        no CBS account exists, status is closed/not_assigned/not_found, or balance >= 0.
        When return_status=True, returns (amount, ok) or (amount, ok, od_account) when return_account=True.
        """
        def _ret(val, ok=True, acc=''):
            if return_account:
                return (val, ok, acc) if return_status else (val, acc)
            return (val, ok) if return_status else val

        if not emp:
            return _ret(0.0, True)
        emp_id = emp._origin.id if hasattr(emp, '_origin') and emp._origin else emp.id
        sep_res = self.env['hr.resignation'].sudo().search([
            ('employee_id', '=', emp_id),
            ('deleted_date', '=', False),
            ('state', 'in', _SEPARATED_RESIGNATION_STATES),
        ], order='id desc', limit=1)
        if sep_res and sep_res.settlement_id:
            s = sep_res.settlement_id.sudo()
            if s.od_subsequent_covered or (s.is_manual_payment and s.liability_subsequent_settled):
                return _ret(0.0, True)
        b_cbs_id = getattr(emp, 'employee_identification', False) or getattr(emp, 'identification_id', False) or ''
        b_cbs_id = str(b_cbs_id).strip() if b_cbs_id else ''
        if not b_cbs_id:
            return _ret(0.0, True)
        try:
            base_url, token = self._get_cbs_api_token("Accounts")
            b_url = f"{base_url.rstrip('/')}/api/cbs/employee-accounts/{b_cbs_id}"
            headers = {'Authorization': f'Bearer {token}', 'Accept': 'application/json'}
            b_resp = requests.get(b_url, headers=headers, timeout=timeout)
            if b_resp.status_code == 401:
                base_url, token = self._get_cbs_api_token("Accounts", force_refresh=True)
                headers['Authorization'] = f'Bearer {token}'
                b_resp = requests.get(b_url, headers=headers, timeout=timeout)
            if b_resp.status_code == 404:
                return _ret(0.0, True)
            if b_resp.status_code == 200:
                b_data = b_resp.json() if b_resp.content else {}
                if isinstance(b_data, dict) and b_data.get('status') != 'not_found':
                    b_od = b_data.get('od_account') or {}
                    b_status = str(b_od.get('status', '')).lower()
                    if b_status in ('closed', 'not_assigned'):
                        return _ret(0.0, True)
                    b_acc = str(b_od.get('ACCOUNT_NUMBER') or '').strip()
                    if not b_acc:
                        b_ver = getattr(emp, 'current_version_id', False)
                        b_acc = str((b_ver and getattr(b_ver, 'od_account', '')) or getattr(emp, 'od_account', '') or '').strip()
                    b_clr = b_od.get('CLR_BAL_AMT')
                    if b_clr is not None:
                        b_val = float(b_clr)
                        if b_val < 0:
                            return _ret(abs(b_val), True, b_acc)
                return _ret(0.0, True)
            _logger.warning("CBS returned HTTP %s fetching borrower OD loan for %s", b_resp.status_code, b_cbs_id)
            return _ret(0.0, False)
        except Exception as e:
            _logger.warning("Failed to fetch borrower CBS OD loan for %s: %s", b_cbs_id, e)
            return _ret(0.0, False)

    @api.model
    def _scan_transferred_guarantee_debt(self, emp, timeout=(2.0, 5.0)):
        """Return (total_debt, items, error_notes) for separated borrowers guaranteed by emp."""
        if not emp or 'resl.loan.guarantee' not in self.env:
            return 0.0, [], []
        emp_id = emp._origin.id if hasattr(emp, '_origin') and emp._origin else emp.id
        guaranteed_debt = 0.0
        items = []
        error_notes = []
        guaranteed_lines = self.env['resl.loan.guarantee'].sudo().search([
            ('guarantor_id', '=', emp_id),
            ('state', 'in', ['accepted', 'separated']),
            ('replaced_by_id', '=', False),
        ])
        for g_line in guaranteed_lines:
            if getattr(g_line, 'del_flag', False):
                continue
            if g_line.replacement_line_ids.filtered(lambda rl: rl.state == 'accepted' and not getattr(rl, 'del_flag', False)):
                continue
            loan = g_line.loan_id
            if not loan or getattr(loan, 'status', False) == 'rejected' or getattr(loan, 'del_flag', False):
                continue
            b_emp = loan.employee_id.with_context(active_test=False).sudo() if loan.employee_id else False
            if not b_emp or b_emp.id == emp_id:
                continue
            if not self._is_borrower_separated(b_emp):
                continue
            b_unpaid, cbs_ok, b_od_acc = self._get_borrower_cbs_od_unpaid(
                b_emp, timeout=timeout, return_status=True, return_account=True
            )
            if not cbs_ok:
                error_notes.append(
                    f"{b_emp.name} ({loan.name or 'OD Loan'}): CBS verification failed/timed out (click Recalculate to retry)"
                )
                continue
            if b_unpaid > 0:
                live_guarantors = loan.guarantor_line_ids.filtered(
                    lambda l: l.guarantor_id
                    and l.state in ('accepted', 'separated')
                    and not l.replaced_by_id
                    and not getattr(l, 'del_flag', False)
                )
                unseparated_guarantors = live_guarantors.filtered(
                    lambda l: l.guarantor_id.id == emp_id
                    or not self._is_employee_separated(l.guarantor_id)
                )
                guarantor_count = len(unseparated_guarantors) or 1
                g_share = round(b_unpaid / guarantor_count, 2)
                guaranteed_debt += g_share
                acc_suffix = f" [OD A/C: {b_od_acc}]" if b_od_acc else ""
                if guarantor_count > 1:
                    pct = round(100.0 / guarantor_count)
                    note = (
                        f"{b_emp.name} ({loan.name or 'OD Loan'}): {g_share:,.2f} ETB "
                        f"({pct}% share of live CBS balance {b_unpaid:,.2f} ETB split among {guarantor_count} guarantors){acc_suffix}"
                    )
                else:
                    note = (
                        f"{b_emp.name} ({loan.name or 'OD Loan'}): {g_share:,.2f} ETB (100% of live CBS balance){acc_suffix}"
                    )
                items.append({
                    'borrower_id': b_emp.id,
                    'borrower_name': b_emp.name,
                    'loan_name': loan.name or 'OD Loan',
                    'od_account': b_od_acc,
                    'amount': g_share,
                    'note': note,
                })
        return round(guaranteed_debt, 2), items, error_notes

    @api.model
    def _get_transferred_guarantee_debt_info(self, emp, timeout=(2.0, 5.0), return_errors=False):
        """Return (total_guaranteed_debt, guarantee_notes) for loans guaranteed by emp
        where the borrower is separated and still carries an unpaid CBS OD/RSSA balance.
        When return_errors=True, returns (total_guaranteed_debt, guarantee_notes, error_notes).
        """
        guaranteed_debt, items, error_notes = self._scan_transferred_guarantee_debt(emp, timeout=timeout)
        guarantee_notes = [it['note'] for it in items]
        if return_errors:
            return guaranteed_debt, guarantee_notes, error_notes
        return guaranteed_debt, guarantee_notes

    @api.model
    def _get_transferred_guarantee_debt_items(self, emp, timeout=(2.0, 5.0)):
        """Return list of separated-borrower debt dicts (with borrower OD account) for settlement generation."""
        _total, items, _errors = self._scan_transferred_guarantee_debt(emp, timeout=timeout)
        return items

    @api.model
    def _get_employee_partner_id(self, emp):
        """Resolve the best available partner ID for an employee record."""
        if not emp:
            return False
        if emp.user_id and emp.user_id.partner_id:
            return emp.user_id.partner_id.id
        if getattr(emp, 'work_contact_id', False):
            return emp.work_contact_id.id
        if getattr(emp, 'partner_id', False):
            return emp.partner_id.id
        return False

    @api.depends('employee_id', 'employee_id.job_position.employee_category', 'employee_id.job_id.employee_category', 'job_id.employee_category')
    def _compute_rssa_info(self):
        for rec in self:
            emp = rec.employee_id
            if not emp:
                rec.rssa = 0.0
                rec.rssa_od_guarantier = ''
                continue
            real_emp_id = emp._origin.id if hasattr(emp, '_origin') and emp._origin else emp.id
            emp_cbs_id = getattr(emp, 'employee_identification', False) or getattr(emp, 'identification_id', False) or ''
            emp_cbs_id = str(emp_cbs_id).strip() if emp_cbs_id else ''
            # 1. Fetch RSSA / Overdraft Loan Balance from CBS API
            rec.rssa = 0.0
            if emp_cbs_id:
                try:
                    base_url, token = self._get_cbs_api_token("OD Loan")
                    fetch_url = f"{base_url.rstrip('/')}/api/cbs/employee-accounts/{emp_cbs_id}"
                    headers = {
                        'Authorization': f'Bearer {token}',
                        'Accept': 'application/json',
                    }
                    resp = requests.get(fetch_url, headers=headers, timeout=(0.2, 0.5))
                    if resp.status_code == 401:
                        base_url, token = self._get_cbs_api_token("OD Loan", force_refresh=True)
                        headers['Authorization'] = f'Bearer {token}'
                        resp = requests.get(fetch_url, headers=headers, timeout=(0.2, 0.5))
                    if resp.status_code == 200:
                        data = resp.json() if resp.content else {}
                        if isinstance(data, dict):
                            od_acc = data.get('od_account') or {}
                            clr_bal = od_acc.get('CLR_BAL_AMT')
                            if clr_bal is not None:
                                try:
                                    bal_float = float(clr_bal)
                                    # Negative (< 0) indicates an outstanding loan debt
                                    if bal_float < 0:
                                        rec.rssa = abs(bal_float)
                                    else:
                                        rec.rssa = 0.0
                                except (ValueError, TypeError):
                                    rec.rssa = 0.0
                except Exception as e:
                    global _CBS_OD_LAST_WARN_TS
                    now_ts = time.time()
                    if now_ts - _CBS_OD_LAST_WARN_TS >= 60.0:
                        _CBS_OD_LAST_WARN_TS = now_ts
                        _logger.warning("Failed to fetch CBS OD loan for employee %s: %s", emp_cbs_id, e)
                    else:
                        _logger.debug("Skipping repeated CBS OD loan warning for employee %s: %s", emp_cbs_id, e)
            # 2. Check for loans guaranteed by this employee
            guaranteed_debt, _notes = rec._get_transferred_guarantee_debt_info(emp, timeout=(0.5, 1.2))
            if guaranteed_debt > 0:
                rec.rssa += guaranteed_debt
            # 3. Fetch Guarantors for this employee's loans
            my_loans = self.env['resl.loan'].sudo().search([
                ('employee_id', '=', real_emp_id),
                ('status', 'not in', ['rejected'])
            ])
            info = []
            for l in my_loans.mapped('guarantor_line_ids').filtered(lambda x: x.state in ['pending', 'accepted', 'separated']):
                g = l.guarantor_id
                if not g:
                    continue
                if self._is_employee_separated(g):
                    info.append(f"{g.name} (Resigned)")
                else:
                    info.append(g.name)
            rec.rssa_od_guarantier = ', '.join(sorted(set(info))) if info else 'None'
            # 4. If CBS OD live balance was not found or 0.0, use the approved OD loan from resl.loan module
            if rec.rssa == 0.0 and my_loans:
                resl_loan_total = sum(
                    float(l.approved_amount or l.requested_amount or l.loan_amount or 0.0)
                    for l in my_loans.filtered(
                        lambda l: l.status in ['approved', 'disbursed', 'active']
                        or (hasattr(l, 'core_banking_status') and l.core_banking_status == 'disbursed')
                    )
                )
                if resl_loan_total > 0:
                    rec.rssa = resl_loan_total

    @api.depends('rssa', 'employee_id')
    def _compute_debt_has_rssa(self):
        for rec in self:
            rec.debt_has_rssa = bool(rec.rssa and rec.rssa > 0.0)

    def _get_od_guarantors_info(self):
        """Finds all OD/RSSA guarantors and guaranteed borrowers for this resignation record."""
        self.ensure_one()
        guarantor_partners = []
        guarantor_names = []
        borrower_partners = []
        borrower_names = []
        emp = self.employee_id.sudo()
        if not emp:
            return {
                'guarantor_partners': [],
                'guarantor_names': [],
                'guaranteed_borrower_partners': [],
                'guaranteed_borrower_names': [],
            }

        # 1. Search in resl.loan for active/pending loans of this employee
        if 'resl.loan' in self.env:
            try:
                active_loans = self.env['resl.loan'].sudo().search([
                    ('employee_id', '=', emp.id),
                    ('status', 'not in', ['rejected']),
                    ('settlement_status', '!=', 'settled'),
                ])
                for loan in active_loans:
                    for g in loan.guarantor_line_ids:
                        if g.state in ['accepted', 'pending'] and g.guarantor_id and g.guarantor_id.id != emp.id:
                            g_emp = g.guarantor_id
                            if self._is_employee_separated(g_emp):
                                continue
                            guarantor_names.append(g_emp.name)
                            partner_id = self._get_employee_partner_id(g_emp)
                            if partner_id:
                                guarantor_partners.append(partner_id)
            except Exception as e:
                _logger.warning('Error retrieving loan guarantors: %s', e)

        # 2. Also check if rssa_od_guarantier has names
        if self.rssa_od_guarantier and self.rssa_od_guarantier not in ['None', 'none', '']:
            raw_names = [n.strip() for n in self.rssa_od_guarantier.split(',') if n.strip()]
            for name in raw_names:
                matched_emps = self.env['hr.employee'].sudo().search([('name', 'ilike', name)])
                for m_emp in matched_emps:
                    if m_emp.id != emp.id:
                        guarantor_names.append(m_emp.name)
                        partner_id = self._get_employee_partner_id(m_emp)
                        if partner_id:
                            guarantor_partners.append(partner_id)

        # 3. Check loans where this resigning employee is an active guarantor for others
        if 'resl.loan.guarantee' in self.env:
            try:
                guarantees_given = self.env['resl.loan.guarantee'].sudo().search([
                    ('guarantor_id', '=', emp.id),
                    ('state', 'in', ['accepted', 'pending']),
                    ('loan_id.status', 'not in', ['rejected']),
                    ('loan_id.settlement_status', '!=', 'settled'),
                ])
                for g_line in guarantees_given:
                    borrower_emp = g_line.loan_id.employee_id
                    if borrower_emp and borrower_emp.id != emp.id:
                        borrower_names.append(borrower_emp.name)
                        partner_id = self._get_employee_partner_id(borrower_emp)
                        if partner_id:
                            borrower_partners.append(partner_id)
            except Exception as e:
                _logger.warning('Error retrieving loans guaranteed by employee: %s', e)

        return {
            'guarantor_partners': list(set(guarantor_partners)),
            'guarantor_names': list(set(guarantor_names)),
            'guaranteed_borrower_partners': list(set(borrower_partners)),
            'guaranteed_borrower_names': list(set(borrower_names)),
        }

    def _get_external_guarantees_info(self):
        """Retrieve active external guarantees given by this resigning employee.
        Checks guarentees.details (linked to hr.employee) and employee.service.request.
        Returns a list of target descriptions, e.g. ['Aster Aweke (Commercial Bank of Ethiopia)'].
        """
        self.ensure_one()
        emp = self.employee_id.sudo()
        if not emp:
            return []
        targets = []
        linked_sr_ids = set()
        # 1. Check guarentees.details (One2many gurentee_ids on hr.employee)
        try:
            if 'guarentees.details' in self.env:
                all_emp_gd = self.env['guarentees.details'].sudo().search([
                    ('employee_id', '=', emp.id),
                ])
                linked_sr_ids = {g.service_request_id.id for g in all_emp_gd if g.service_request_id}
                for g in all_emp_gd.filtered(lambda r: r.state != 'inactive'):
                    if getattr(g, 'type', False) and g.type not in ['external', False] and getattr(g, 'type_guarantee', '') not in ['out', 'External', 'external']:
                        continue
                    p_name = (g.external_person_name or (g.name_of_staff.name if g.name_of_staff and g.name_of_staff.id != emp.id else '') or '').strip()
                    org = (g.name_of_institution or '').strip()
                    if p_name and org:
                        targets.append(f"{p_name} ({org})")
                    elif p_name:
                        targets.append(p_name)
                    elif org:
                        targets.append(_("an employee of %s") % org)
        except Exception as e:
            _logger.warning("Error fetching guarentees.details for %s: %s", emp.name, e)
        # 2. Check employee.service.request for Guarantee Letter not already represented by guarentees.details
        try:
            if 'employee.service.request' in self.env:
                sr_domain = [
                    ('employee_id', '=', emp.id),
                    ('letter_name', '=', 'Guarantee Letter'),
                    ('status', 'not in', ['rejected', 'cancelled', 'draft']),
                ]
                if linked_sr_ids:
                    sr_domain.append(('id', 'not in', list(linked_sr_ids)))
                srs = self.env['employee.service.request'].sudo().search(sr_domain)
                for s in srs:
                    if getattr(s, 'type_guarantee', '') == 'in':
                        continue
                    p_name = (s.name_of_the_external_person or '').strip()
                    org = (s.name_of_the_organization or '').strip()
                    desc = f"{p_name} ({org})" if p_name and org else (p_name or (_("an employee of %s") % org if org else ""))
                    if desc and desc not in targets:
                        targets.append(desc)
        except Exception as e:
            _logger.warning("Error fetching employee.service.request guarantees for %s: %s", emp.name, e)
        return list(dict.fromkeys(targets))

    def _get_hr_approval_employee_notification_body(self):
        """Build the static conditional HR approval notification message for the resigning employee."""
        self.ensure_one()
        emp_name = self.employee_id.sudo().name or ''
        rec_name = self.name or ''

        return (
            f"Dear {emp_name},\n\n"
            f"This is to inform you that your resignation request ({rec_name}) "
            "has been formally approved by People Operation Management Directorate.\n\n"
            "To facilitate the completion of your separation process, please ensure that the following requirements are fulfilled:\n"
            "1. Outstanding OD Settlement: Ensure that any outstanding OD balance (if any) is fully settled.\n"
            "2. OD Guarantee Release: If you have guaranteed another staff member’s OD facility, please ensure that the guarantee is released in accordance with the Bank’s procedures.\n"
            "3. External Guarantee Release: If you have guaranteed an employee of another organization, please ensure that the guarantee is released.\n"
            "4. Exit Interview: If applicable, please complete the exit interview as part of the resignation process.\n\n"
            "Thank you for your service and contribution to Bunna Bank.\n"
            "People Operation Management Directorate"
        )

    @api.depends('employee_id', 'employee_id.job_position.employee_category', 'employee_id.job_id.employee_category', 'job_id.employee_category')
    def _compute_joined_date(self):
        for rec in self:
            emp = rec.employee_id.sudo()
            if not emp:
                rec.joined_date = False
                continue

            if hasattr(emp, 'first_contract_date') and emp.first_contract_date:
                rec.joined_date = emp.first_contract_date
            elif hasattr(emp, 'contract_id') and emp.contract_id and emp.contract_id.date_start:
                rec.joined_date = emp.contract_id.date_start
            elif emp.start_date:
                rec.joined_date = emp.start_date
            else:
                rec.joined_date = emp.create_date.date()

    @api.constrains('initiated_by', 'resignation_type_id')
    def _check_initiated_by_type(self):
        for rec in self:
            if rec.initiated_by == 'company':
                is_authorized = self._is_resignation_initiator_or_hr() or rec._is_user_acting_hr_manager(self.env.user)
                is_own_record = bool(rec.employee_id and rec.employee_id.sudo().user_id == self.env.user)

                if is_own_record:
                    raise ValidationError(_("You cannot create a company-initiated termination for yourself."))

                if not self.env.su and not is_authorized:
                    raise ValidationError(_("Only POMD Officers, HR Managers, or Administrators can initiate a company-terminated separation."))

            if not rec.resignation_type_id:
                continue
            is_company = rec.resignation_type_id.is_company_terminated
            if rec.initiated_by == 'employee' and is_company:
                raise ValidationError(_("An employee-initiated request cannot use a company-termination separation type."))
            if rec.initiated_by == 'company' and not is_company:
                raise ValidationError(_("A company-initiated request must use a company-termination separation type."))

    @api.constrains('employee_id', 'resignation_type_id')
    def _check_employee_creation_rights(self):
        for rec in self:
            is_authorized = self._is_resignation_initiator_or_hr() or rec._is_user_acting_hr_manager(self.env.user)
            is_own_record = bool(rec.employee_id and rec.employee_id.sudo().user_id == self.env.user)

            if not self.env.su and not is_authorized and not is_own_record:
                raise ValidationError(_("You cannot create a resignation request for another employee."))

            # Uniqueness check: An employee can only have one active resignation.
            active_resignation = self.env['hr.resignation'].sudo().search([
                ('employee_id', '=', rec.employee_id.id),
                ('id', '!=', rec.id),
                ('deleted_date', '=', False),
                ('state', 'not in', ('revoked', 'completed', 'settled')),
            ], limit=1)
            if active_resignation:
                raise ValidationError(_("This employee already has an active resignation request. You cannot create another one until the current request is finished or revoked."))

    @api.onchange('initiated_by')
    def _onchange_initiated_by(self):
        if self.initiated_by == 'employee':
            self.application_date = fields.Date.context_today(self)
            if not self.employee_id:
                self.employee_id = self.env['hr.employee'].sudo().search([('user_id', '=', self.env.uid)], limit=1)
            # Auto-populate a non-company separation type when initiated by employee
            if not self.resignation_type_id or self.resignation_type_id.is_company_terminated:
                vol_type = self.env['hr.separation.type'].search([('code', '=', 'voluntary')], limit=1)
                if not vol_type or vol_type.is_company_terminated:
                    vol_type = self.env['hr.separation.type'].search([('is_company_terminated', '=', False)], limit=1)
                self.resignation_type_id = vol_type.id if vol_type else False
        elif self.initiated_by == 'company':
            today_local = fields.Date.context_today(self)
            if not self.application_date or self.application_date < today_local:
                self.application_date = today_local
            # Clear self-employee because a user cannot initiate company termination for themselves
            # (and leaving self selected keeps Release Date locked for the employee).
            if self.employee_id and self.employee_id.sudo().user_id == self.env.user:
                self.employee_id = False
            # Clear if it was set to an employee-initiated separation type
            if self.resignation_type_id and not self.resignation_type_id.is_company_terminated:
                self.resignation_type_id = False
        if self.state == 'draft' and self.release_date and not self.bypass_handover:
            self.release_date = False

    @api.onchange('resignation_type_id')
    def _onchange_resignation_type_id(self):
        if self.state == 'draft' and self.resignation_type_id and not self.resignation_type_id.bypass_handover and self.release_date:
            self.release_date = False

    # ── Dates ─────────────────────────────────────────────────────────
    application_date = fields.Date(
        default=fields.Date.context_today,
        string='Application Date')
    notice_period = fields.Integer(
        string='Notice Period (Days)',
        compute='_compute_notice_period', store=True, readonly=True,
        help="Automatically derived from the number of notice days on the "
             "employee's active contract (hr.version.notice_period). "
             "Falls back to 30 days if no contract, or no contract notice "
             "period, is available.")
    notice_period_accepted = fields.Selection([
        ('yes', 'Yes'),
        ('no', 'No'),
    ], string='Notice Period', copy=False,
        help='Employee confirms they accept the notice period derived from '
             'their hr.version contract. Required before the request can be '
             'submitted.')
    expected_last_day = fields.Date(
        compute='_compute_expected_last_day', store=True,
        string='Expected Last Day')
    release_date = fields.Date(
        string='Actual Last Day',
        tracking=True,
        index=True,
        help='Can only be set by the employee\'s Manager or by HR — '
             'never by the employee who filed the request.')

    release_date_justification = fields.Text(
        string='Release Date Justification',
        help='Required if the release date differs from the expected last day.')
    early_release_requested_by = fields.Selection([
        ('employee', 'Requested by Employee'),
        ('company', 'Requested by Company'),
    ], string='Early Release Requested By', tracking=True,
        help='If Requested by Employee, 1 month basic salary is deducted as Early Release Notice Liability.'
    )
    debt_offset_release_requested = fields.Boolean(
        string='Release Date Requested for Debt Offsetting',
        default=False,
        copy=False,
    )
    debt_offset_pending_justification = fields.Text(
        string='Pending Debt Offsetting Justification',
        copy=False,
    )

    @api.onchange('application_date')
    def _onchange_application_date_backdate(self):
        today_local = fields.Date.context_today(self)
        for rec in self:
            if rec.application_date and rec.application_date < today_local:
                rec.application_date = today_local
                return {
                    'warning': {
                        'title': _('Backdate Not Allowed'),
                        'message': _(
                            'Resignation Applied Date cannot be in the past. It has been reset to today (%s).'
                        ) % today_local,
                    }
                }

    @api.onchange('release_date')
    def _onchange_release_date(self):
        today_local = fields.Date.context_today(self)
        for rec in self:
            if rec.release_date and rec.release_date < today_local:
                rec.release_date = False
                return {
                    'warning': {
                        'title': _('Backdate Not Allowed'),
                        'message': _(
                            'Release Date cannot be in the past. Please choose %s or later.'
                        ) % today_local,
                    }
                }
            if not rec.bypass_handover and rec.expected_last_day and rec.release_date and rec.state in ('approved', 'handover_completed'):
                today = fields.Date.today()
                if rec.release_date == rec.expected_last_day and today != rec.expected_last_day:
                    return {
                        'warning': {
                            'title': _("Invalid Release Date"),
                            'message': _(
                                "The Release Date can only be set to the Expected Last Day (%s) on that actual date. "
                                "Current date must be that date.\n\n"
                                "If the employee is being released on a different date, please enter that specific date "
                                "and provide the Release Date Justification."
                            ) % rec.expected_last_day
                        }
                    }

    # ── Content ───────────────────────────────────────────────────────
    reason = fields.Text(required=True)

    # ── Manager Handover ──────────────────────────────────────────────
    handover_notes = fields.Text(
        string='Handover Notes',
        help='Supervisor records pending tasks, ongoing projects, access '
             'credentials to revoke/transfer, and other instructions.'
    )

    # ── Rejection ─────────────────────────────────────────────────────
    rejection_reason = fields.Text(readonly=True)

    # ── State ─────────────────────────────────────────────────────────
    state = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Submitted'),
        ('approved', 'Approved'),
        ('release_date_set', 'Release Date Set'),
        ('handover_completed', 'Handover Completed'),
        ('clearance_in_progress', 'Clearance In Progress'),
        ('cleared', 'Cleared'),
        ('settled', 'Settled'),
        ('completed', 'Completed'),
        ('returned', 'Returned'),
        ('revoked', 'Revoked'),
    ], default='draft', copy=False, index=True)

    # ── Clearance ─────────────────────────────────────────────────────
    clearance_line_ids = fields.One2many(
        'hr.resignation.clearance', 'resignation_id', string='Clearance Lines')
    clearance_progress = fields.Char(
        compute='_compute_clearance_progress', string='Clearance Progress')
    is_fully_cleared = fields.Boolean(
        compute='_compute_is_fully_cleared', store=True)

    cleared_by_id = fields.Many2one('res.users', string='Cleared By', readonly=True, tracking=True)
    cleared_date = fields.Datetime(string='Date Cleared', readonly=True)

    exit_interview_id = fields.Many2one('hr.exit.interview', readonly=True)
    performance_rating = fields.Selection([
        ('low', 'Low / Needs Improvement'),
        ('average', 'Average / Meets Expectations'),
        ('high', 'High / Exceeds Expectations'),
        ('excellent', 'Excellent / Outstanding')
    ], string='Performance Rating')
    exit_interview_waived = fields.Boolean(string="Exit Interview Waived", tracking=True)
    settlement_id = fields.Many2one('hr.resignation.settlement', readonly=True, index=True)
    letter_log_ids = fields.One2many(
        'hr.resignation.letter.log',
        'resignation_id',
        string='Printed Letters Log'
    )
    letter_log_count = fields.Integer(
        string='Printed Letters Count',
        compute='_compute_letter_log_count'
    )

    @api.depends('letter_log_ids')
    def _compute_letter_log_count(self):
        for rec in self:
            rec.letter_log_count = len(rec.letter_log_ids)

    def action_view_printed_letters(self):
        self.ensure_one()
        return {
            'name': _('Printed Letters & Documents'),
            'type': 'ir.actions.act_window',
            'res_model': 'hr.resignation.letter.log',
            'view_mode': 'list,form',
            'domain': [('resignation_id', '=', self.id)],
            'context': {'default_resignation_id': self.id},
        }

    # ── Related fields from exit interview (inline display on form) ──
    exit_interview_date = fields.Date(related='exit_interview_id.interview_date', readonly=True, related_sudo=True)
    exit_interview_state = fields.Selection(related='exit_interview_id.state', string='Interview Status', readonly=True, related_sudo=True)
    exit_interview_line_ids = fields.One2many(related='exit_interview_id.line_ids', string='Exit Interview Responses', readonly=True)
    has_active_exit_template = fields.Boolean(
        string='Has Active Exit Template',
        compute='_compute_has_active_exit_template',
    )
    exit_interview_template_id = fields.Many2one(
        'hr.exit.interview.template',
        string='Questionnaire Template',
        compute='_compute_exit_interview_template_id',
        readonly=True,
    )

    def _get_active_exit_interview_template(self):
        """Return the single active exit interview template based on priority:
        1. Resignation Separation Type's template (if set and active).
        2. Top active template from hr.exit.interview.template (order: sequence, name, id).
        3. False if no active template exists.
        """
        self.ensure_one()
        sep_template = self.resignation_type_id.exit_interview_template_id if self.resignation_type_id else False
        if sep_template and sep_template.active:
            return sep_template
        return self.env['hr.exit.interview.template'].sudo().search(
            [('active', '=', True)], order='sequence, name, id', limit=1
        )

    def _compute_has_active_exit_template(self):
        for rec in self:
            template = rec._get_active_exit_interview_template()
            rec.has_active_exit_template = bool(template)

    def _compute_exit_interview_template_id(self):
        for rec in self:
            active_template = rec._get_active_exit_interview_template()
            if rec.exit_interview_id and rec.exit_interview_id.state == 'completed':
                rec.exit_interview_template_id = rec.exit_interview_id.template_id
            else:
                rec.exit_interview_template_id = active_template or (rec.exit_interview_id.template_id if rec.exit_interview_id else False)
    can_view_exit_interview = fields.Boolean(compute='_compute_can_view_exit_interview')

    @api.depends_context('uid')
    def _compute_can_view_exit_interview(self):
        user = self.env.user
        is_hr_pomd_admin = self._is_resignation_initiator_or_hr(user)
        is_auditor = user.has_group('hr_resignation.group_resignation_auditor')
        for rec in self:
            is_employee = (rec.employee_id.sudo().user_id == user)
            # The resigning employee, HR Manager, POMD Officer, auditor, and admin can view the exit interview section
            rec.can_view_exit_interview = is_employee or is_hr_pomd_admin or is_auditor
    show_release_date_to_employee = fields.Boolean(compute='_compute_show_release_date_to_employee')

    @api.depends('state', 'release_date', 'resignation_type_id', 'bypass_handover')
    def _compute_show_release_date_to_employee(self):
        is_role = self._is_resignation_initiator_or_hr()
        for rec in self:
            is_hr = rec.can_hr_approve or is_role
            is_manager = rec.is_current_manager

            if rec.bypass_handover:
                # Always show release date when bypass_handover is configured on separation type
                rec.show_release_date_to_employee = True
            elif rec.state in ('draft', 'submitted'):
                # Hidden from employee during early stages for normal separations
                rec.show_release_date_to_employee = bool(is_hr or is_manager)
            elif rec.state in ('approved', 'handover_completed'):
                # Only HR / Admin / Manager / POMD can see and set it
                rec.show_release_date_to_employee = bool(is_hr or is_manager)
            else:
                # release_date_set and beyond — visible to everyone including employee
                rec.show_release_date_to_employee = True

    can_edit_release_date = fields.Boolean(compute='_compute_can_edit_release_date')

    @api.depends_context('uid')
    @api.depends('state', 'employee_id', 'coach_id', 'bypass_handover', 'debt_offset_release_requested')
    def _compute_can_edit_release_date(self):
        is_admin = self.env.user.has_group('base.group_system') or self.env.user.has_group('hr_resignation.group_resignation_admin')
        is_initiator_role = self._is_resignation_initiator_or_hr()
        for rec in self:
            is_employee = bool(rec.employee_id and rec.employee_id.sudo().user_id == self.env.user)
            # The resigning employee (even Admin) can NEVER edit the release date
            if is_employee:
                rec.can_edit_release_date = False
                continue

            is_manager = rec.is_current_manager
            if rec.bypass_handover:
                # Bypass handover: POMD Officer sets Release Date in Draft only (readonly after submit).
                # HR Manager / acting HR delegate / Administrator can edit in Draft or Submitted before approval.
                if rec.can_hr_approve or is_admin:
                    rec.can_edit_release_date = bool(rec.state in ('draft', 'submitted'))
                elif is_initiator_role:
                    rec.can_edit_release_date = bool(rec.state == 'draft')
                else:
                    rec.can_edit_release_date = False
            else:
                # Normal resignation: ONLY the direct manager can edit the release date in handover_completed state,
                # or in approved state when POMD requested Release Date for Debt Offsetting
                rec.can_edit_release_date = bool(
                    (is_manager or is_admin)
                    and (
                        rec.state == 'handover_completed'
                        or (rec.state == 'approved' and rec.debt_offset_release_requested)
                    )
                )

    def action_request_release_date_for_debt_offset(self, justification=False):
        for rec in self:
            vals = {'debt_offset_release_requested': True}
            if justification:
                vals['debt_offset_pending_justification'] = justification
            rec.sudo().write(vals)
            manager = rec.coach_id or (rec.employee_id and rec.employee_id.parent_id)
            manager_user = manager.sudo().user_id if manager else False
            if manager_user and manager_user.active and manager_user.partner_id:
                rec._send_notification(
                    partner_ids=[manager_user.partner_id.id],
                    subject=_('Action Required: Set Release Date for Debt Offsetting (%s)') % (rec.name or ''),
                    body=_(
                        'POMD has initiated Debt Offsetting for %s (%s). '
                        'Please open the resignation request and set the Release Date.'
                    ) % (rec.employee_id.name if rec.employee_id else '', rec.name or ''),
                )

    def action_set_release_date_for_debt_offset(self):
        self._check_not_own_resignation('set your own Release Date')
        is_admin = self.env.user.has_group('base.group_system') or self.env.user.has_group('hr_resignation.group_resignation_admin')
        for rec in self:
            if not (rec.is_current_manager or is_admin):
                raise UserError(_('Only the Direct Manager or Administrator can set the Release Date for Debt Offsetting.'))
            if rec.state != 'approved' or not rec.debt_offset_release_requested:
                raise UserError(_('This action is only available while in Approved state after POMD requests Release Date for Debt Offsetting.'))
            if not rec.release_date:
                raise UserError(_('Please enter the Release Date before confirming.'))
            if rec.expected_last_day and rec.release_date != rec.expected_last_day and not rec.bypass_handover and not rec.release_date_justification:
                raise UserError(_('Because the Release Date differs from the Expected Last Day, please provide a Release Date Justification.'))
            if rec.notice_period_accepted == 'yes' and rec.expected_last_day and rec.release_date < rec.expected_last_day and not rec.early_release_requested_by:
                raise UserError(_('Please select Early Release Requested By (Requested by Employee / Requested by Company).'))

            rec.write({'debt_offset_release_requested': False})

            rec.message_post(
                body=_('Release Date for Debt Offsetting set to <strong>%s</strong> by %s (without requiring handover or exit interview).') % (
                    rec.release_date, self.env.user.name
                ),
                message_type='notification',
            )
            partners = []
            for grp_xml in ('hr_resignation.group_pomd_officer', 'hr_resignation.group_resignation_hr_manager'):
                grp = self.env.ref(grp_xml, raise_if_not_found=False)
                if grp:
                    partners.extend(grp.sudo().user_ids.filtered(lambda u: u.active).mapped('partner_id').ids)
            if partners:
                rec._send_notification(
                    partner_ids=list(set(partners)),
                    subject=_('Release Date Set for Debt Offsetting: %s') % (rec.name or ''),
                    body=_(
                        'Direct Manager %s has set the Release Date (%s) for %s (%s). '
                        'You can now proceed with Initiate Settlement for Debt Offsetting.'
                    ) % (self.env.user.name, rec.release_date, rec.employee_id.name if rec.employee_id else '', rec.name or ''),
                )
        return self._show_success_message(_('Release Date confirmed for Debt Offsetting! POMD and HR have been notified.'))

    can_edit_handover = fields.Boolean(compute='_compute_can_edit_handover')
    show_handover_tab = fields.Boolean(compute='_compute_show_handover_tab')

    @api.depends_context('uid')
    @api.depends('state', 'employee_id', 'coach_id', 'bypass_handover', 'handover_notes')
    def _compute_show_handover_tab(self):
        is_role = self._is_resignation_initiator_or_hr()
        is_admin = self.env.user.has_group('base.group_system') or self.env.user.has_group('hr_resignation.group_resignation_admin')
        for rec in self:
            is_employee = bool(rec.employee_id and rec.employee_id.sudo().user_id == self.env.user)
            is_manager = rec.is_current_manager

            # Never visible in early draft/submitted states, or on bypass-handover flows with no notes
            if rec.state in ('draft', 'submitted'):
                rec.show_handover_tab = False
            elif rec.bypass_handover and not rec.handover_notes:
                rec.show_handover_tab = False
            # Handover tab is strictly for the manager / HR / POMD / admin, not for the resigning employee
            elif is_employee:
                rec.show_handover_tab = False
            elif rec.state == 'approved':
                # While awaiting handover, show the tab only to the employee's Direct Manager (or Admin)
                rec.show_handover_tab = bool(is_manager or is_admin)
            else:
                rec.show_handover_tab = bool(is_manager or is_role or rec.can_hr_approve)

    @api.depends_context('uid')
    @api.depends('state', 'coach_id', 'employee_id', 'bypass_handover')
    def _compute_can_edit_handover(self):
        is_admin = self._is_resignation_admin()
        for rec in self:
            is_employee = bool(rec.employee_id and rec.employee_id.sudo().user_id == self.env.user)
            is_manager = rec.is_current_manager

            # Only the employee's Direct Manager (or acting delegate) or Admin can fill Handover Notes while Approved.
            # Resigning employee (even Admin), HR Manager, and POMD Officer cannot edit manager handover.
            if is_employee:
                rec.can_edit_handover = False
            elif rec.bypass_handover:
                rec.can_edit_handover = False
            else:
                rec.can_edit_handover = bool(
                    rec.state == 'approved'
                    and (is_manager or is_admin)
                )


    # ── Related fields from settlement (inline display on form) ──────
    settlement_service_years = fields.Float(related='settlement_id.service_years', readonly=True)
    settlement_pf_eligible = fields.Selection(related='settlement_id.pf_eligible', readonly=True)
    settlement_severance_eligible = fields.Selection(related='settlement_id.severance_eligible', readonly=True)
    settlement_pf_amount = fields.Float(related='settlement_id.pf_amount', readonly=True)
    settlement_severance_amount = fields.Float(related='settlement_id.severance_amount', readonly=True)
    settlement_accrued_leave_pay = fields.Float(related='settlement_id.accrued_leave_pay', readonly=True)
    settlement_remaining_salary = fields.Float(related='settlement_id.remaining_salary', readonly=True)
    settlement_total = fields.Float(related='settlement_id.total_payment', readonly=True)

    settlement_line_ids = fields.One2many('hr.resignation.settlement.line', 'resignation_id', string='Settlement Lines')
    settlement_taxable_gross = fields.Float(related='settlement_id.taxable_gross', readonly=True)
    settlement_total_earnings = fields.Float(related='settlement_id.total_earnings', readonly=True)
    settlement_total_deductions = fields.Float(related='settlement_id.total_deductions_taxes', readonly=True)
    settlement_net = fields.Float(related='settlement_id.net_payment', readonly=True)
    settlement_state = fields.Selection(related='settlement_id.state', string='Settlement State')
    settlement_od_recovery_status = fields.Selection(related='settlement_id.od_recovery_status', readonly=True)
    settlement_initial_od = fields.Float(related='settlement_id.journal_initial_od', readonly=True)
    settlement_posted_od = fields.Float(related='settlement_id.journal_posted_od', readonly=True)
    settlement_posted_salary = fields.Float(related='settlement_id.journal_posted_salary', readonly=True)
    settlement_unpaid_od = fields.Float(related='settlement_id.journal_unpaid_od', readonly=True)
    settlement_pf_amount = fields.Float(related='settlement_id.pf_amount', readonly=True)
    settlement_od_remaining_after_pf = fields.Float(related='settlement_id.journal_od_remaining_after_pf', readonly=True)
    settlement_cbs_od_account = fields.Char(related='settlement_id.cbs_od_account', readonly=True)
    settlement_cbs_tran_id = fields.Char(related='settlement_id.cbs_tran_id', readonly=True)
    settlement_cbs_tran_date = fields.Char(related='settlement_id.cbs_tran_date', readonly=True)
    settlement_od_subsequent_covered = fields.Boolean(related='settlement_id.od_subsequent_covered', readonly=True)
    settlement_od_verified_live_balance = fields.Float(related='settlement_id.od_verified_live_balance', readonly=True)
    settlement_od_clearance_notes = fields.Char(related='settlement_id.od_clearance_notes', readonly=True)
    settlement_staff_receivable = fields.Float(related='settlement_id.journal_staff_receivable', readonly=True)
    settlement_employee_liability_remaining = fields.Float(related='settlement_id.employee_liability_remaining', readonly=True)
    settlement_liability_subsequent_settled = fields.Boolean(related='settlement_id.liability_subsequent_settled', readonly=True)
    settlement_liability_notes = fields.Char(related='settlement_id.liability_settlement_notes', readonly=True)
    is_certificate_blocked_by_debt = fields.Boolean(
        compute='_compute_is_certificate_blocked_by_debt',
        string='Certificate Blocked by Unpaid Debt',
    )

    @api.depends(
        'settlement_id', 'settlement_id.state', 'settlement_id.od_recovery_status',
        'settlement_id.journal_unpaid_od', 'settlement_id.net_payment',
        'settlement_id.od_subsequent_covered', 'settlement_id.outstanding_debt_deduction',
        'settlement_id.employee_liability_remaining', 'settlement_id.liability_subsequent_settled',
        'rssa', 'liability', 'state',
    )
    def _compute_is_certificate_blocked_by_debt(self):
        for rec in self:
            s = rec.settlement_id
            if s:
                od_blocked = (not s.od_subsequent_covered) and (
                    s.od_recovery_status == 'partial'
                    or (s.journal_unpaid_od or 0.0) >= 0.01
                )
                liab_blocked = (not s.liability_subsequent_settled) and (
                    s.state == 'liability_due'
                    or (s.employee_liability_remaining or 0.0) >= 0.01
                )
                neg_net_blocked = (
                    not s.od_subsequent_covered
                    and not s.liability_subsequent_settled
                    and (s.net_payment or 0.0) < -0.005
                )
                rec.is_certificate_blocked_by_debt = bool(od_blocked or liab_blocked or neg_net_blocked)
            elif rec.state != 'completed' and (abs(rec.rssa or 0.0) >= 0.01 or (rec.liability or 0.0) >= 0.01):
                rec.is_certificate_blocked_by_debt = True
            else:
                rec.is_certificate_blocked_by_debt = False

    def action_verify_settlement_od_clearance(self):
        self.ensure_one()
        if not self.settlement_id:
            raise UserError(_('No final settlement record exists yet for this resignation.'))
        return self.settlement_id.action_verify_cbs_od_clearance()

    def action_confirm_settlement_liability_settled(self):
        self.ensure_one()
        if not self.settlement_id:
            raise UserError(_('No final settlement record exists yet for this resignation.'))
        return self.settlement_id.action_confirm_liability_settled()

    def action_generate_settlement_lines(self):
        for rec in self:
            if rec.settlement_id:
                rec.settlement_id.action_generate_lines()
        return {
            'type': 'ir.actions.client',
            'tag': 'soft_reload',
        }

    # ── Counts for smart buttons ──────────────────────────────────────
    clearance_count = fields.Integer(compute='_compute_clearance_count')
    clearance_rejected_count = fields.Integer(
        compute='_compute_clearance_count',
        string='Rejected Clearances')

    allow_salary_payment = fields.Boolean(related='resignation_type_id.allow_salary_payment', readonly=True)
    allow_leave_encashment = fields.Boolean(related='resignation_type_id.allow_leave_encashment', readonly=True)
    show_severance_pay = fields.Boolean(related='resignation_type_id.pays_severance', readonly=True)
    show_pf_payment = fields.Boolean(related='resignation_type_id.pays_provident_fund', readonly=True)

    has_no_payment_configured = fields.Boolean(
        compute='_compute_has_no_payment_configured',
        string='Has No Payment Configured'
    )

    @api.depends('resignation_type_id', 'allow_salary_payment', 'allow_leave_encashment', 'show_severance_pay', 'show_pf_payment')
    def _compute_has_no_payment_configured(self):
        for rec in self:
            if not rec.resignation_type_id:
                rec.has_no_payment_configured = False
            else:
                has_any = (
                    rec.allow_salary_payment
                    or rec.allow_leave_encashment
                    or rec.show_severance_pay
                    or rec.show_pf_payment
                )
                rec.has_no_payment_configured = not has_any

    @api.depends('resignation_type_id')
    def _compute_payment_requests(self):
        for rec in self:
            st = rec.resignation_type_id
            rec.payment_request_unpaid_salary = bool(st and st.allow_salary_payment)
            rec.payment_request_leave_pay = bool(st and st.allow_leave_encashment)
            rec.payment_request_severance = bool(st and st.pays_severance)
            rec.payment_request_pf = bool(st and st.pays_provident_fund)

    payment_request_leave_pay = fields.Boolean(
        string='Accrued leave pay',
        compute='_compute_payment_requests', store=True, readonly=False, precompute=True,
        help='Request payment for unutilized/accrued annual leave.')
    payment_request_unpaid_salary = fields.Boolean(
        string='Remaining salary',
        compute='_compute_payment_requests', store=True, readonly=False, precompute=True,
        help='Request payment of any salary remaining for the current period.')
    payment_request_severance = fields.Boolean(
        string='Severance pay',
        compute='_compute_payment_requests', store=True, readonly=False, precompute=True,
        help='Request severance pay where applicable.')
    payment_request_pf = fields.Boolean(
        string='PF',
        compute='_compute_payment_requests', store=True, readonly=False, precompute=True,
        help='Request release of Provident Fund contributions.')
    payment_request_other = fields.Boolean(
        string='Any other payable benefits',
        default=False,
        help='Request any other payable benefits not listed above.')
    payment_request_other_detail = fields.Char(
        string='Specify Other Benefits',
        help='Describe the other payable benefits being requested.')
    payment_declaration_confirmed = fields.Boolean(
        string='I confirm the above payment requests are accurate',
        default=False,
        help='Employee must tick this to confirm the payment declaration '
             'before submitting.')

    debt_has_staff_loan = fields.Boolean(
        string='Staff Loan',
        default=False,
        help='Employee has an outstanding staff loan balance.')
    debt_has_rssa = fields.Boolean(
        string='RSSA',
        compute='_compute_debt_has_rssa', store=True, readonly=False,
        help='Employee has outstanding RSSA obligations.')
    debt_has_guarantee = fields.Boolean(
        string='Guarantee',
        default=False,
        help='Employee has active guarantees that may be deducted.')
    debt_has_advance = fields.Boolean(
        string='Salary Advance',
        default=False,
        help='Employee has outstanding salary advances.')
    debt_has_credit_facility = fields.Boolean(
        string='Credit Facility',
        default=False,
        help='Employee has an outstanding credit facility balance.')
    debt_has_other = fields.Boolean(
        string='Other Obligations',
        default=False,
        help='Employee has other outstanding debts or obligations.')
    debt_other_detail = fields.Char(
        string='Specify Other Obligations',
        help='Describe any other outstanding obligations.')
    debt_settlement_authorized = fields.Boolean(
        string='I authorize the Bank to settle any outstanding obligations from my separation payments',
        default=False,
        help='By ticking this, the employee authorizes the Bank to apply any '
             'separation payments toward settlement of outstanding obligations '
             '(staff loans, RSSA, guarantees, advances, credit facilities, or '
             'other debts) before releasing any remaining balance.')

    notice_override_justification = fields.Text(
        string='Notice Period Override Justification',
        help='Mandatory when the Actual Last Day falls before the notice '
             'period end date. Requires POMD authorization.')
    notice_override_by = fields.Many2one(
        'res.users', readonly=True, string='Override Authorized By')
    notice_override_date = fields.Date(readonly=True, string='Override Date')

    # ==================================================================
    # COMPUTES
    # ==================================================================

    @api.depends('employee_id', 'current_version_id', 'resignation_type_id', 'resignation_type_id.is_company_terminated')
    def _compute_notice_period(self):
        for rec in self:
            if rec.is_company_terminated:
                rec.notice_period = 0
            else:
                contract = rec._resolve_version_sudo()
                default_np = rec.resignation_type_id.default_notice_period if rec.resignation_type_id else 30
                rec.notice_period = (
                    contract.notice_period if (contract and contract.notice_period) else default_np
                )

    @api.constrains('application_date')
    def _check_application_date_backdate(self):
        today_local = fields.Date.context_today(self)
        for rec in self:
            if rec.application_date and rec.application_date < today_local:
                raise ValidationError(_('Resignation Applied Date cannot be in the past. Backdating is not allowed.'))

    @api.depends('application_date', 'notice_period', 'notice_period_accepted')
    def _compute_expected_last_day(self):
        from datetime import timedelta
        for rec in self:
            if not rec.application_date:
                rec.expected_last_day = False
            elif rec.notice_period_accepted == 'no':
                rec.expected_last_day = rec.application_date
            elif rec.notice_period:
                # Subtract 1 day so that the application date is counted as day 1
                rec.expected_last_day = rec.application_date + timedelta(days=rec.notice_period - 1)
            else:
                rec.expected_last_day = rec.application_date

    @api.depends('clearance_line_ids.state', 'clearance_line_ids.is_mandatory')
    def _compute_clearance_progress(self):
        for rec in self:
            mandatory = rec.clearance_line_ids.filtered('is_mandatory')
            done = mandatory.filtered(lambda l: l.state in rec._clearance_done_states)
            rejected = mandatory.filtered(lambda l: l.state == 'rejected')
            total = len(mandatory)
            n_done = len(done)
            n_rejected = len(rejected)
            progress = f'{n_done} / {total}'
            if n_rejected:
                progress += f'  ({n_rejected} rejected)'
            rec.clearance_progress = progress if total else '0 / 0'

    @api.depends('clearance_line_ids.state', 'clearance_line_ids.is_mandatory')
    def _compute_is_fully_cleared(self):
        for rec in self:
            mandatory = rec.clearance_line_ids.filtered('is_mandatory')
            total = len(mandatory)
            done = mandatory.filtered(lambda l: l.state in rec._clearance_done_states)
            rejected = mandatory.filtered(lambda l: l.state == 'rejected')
            rec.is_fully_cleared = (
                    total > 0
                    and len(done) == total
                    and not rejected
            )

    @api.depends('clearance_line_ids.state')
    def _compute_clearance_count(self):
        for rec in self:
            lines = rec.clearance_line_ids
            rec.clearance_count = len(lines)
            rec.clearance_rejected_count = len(lines.filtered(lambda l: l.state == 'rejected'))

    # Validation Warning Counts for Banners (FR-SEP-007A)
    warning_disciplinary_count = fields.Integer(compute='_compute_validation_warnings')
    warning_commitment_count = fields.Integer(compute='_compute_validation_warnings')
    is_allowed_to_see_warnings = fields.Boolean(compute='_compute_is_allowed_to_see_warnings', default=False)

    @api.depends_context('uid')
    @api.depends('employee_id', 'employee_id.job_position.employee_category', 'employee_id.job_id.employee_category', 'job_id.employee_category')
    def _compute_is_allowed_to_see_warnings(self):
        is_role = self._is_resignation_initiator_or_hr()
        for rec in self:
            is_self = rec.employee_id and rec.employee_id.sudo().user_id == self.env.user
            is_manager = rec.employee_id and rec.employee_id.coach_id and rec.employee_id.sudo().coach_id.user_id == self.env.user

            # Explicitly block the employee and their direct manager from seeing the warnings,
            # even if they happen to have HR rights in the system for other reasons.
            if is_self or is_manager:
                rec.is_allowed_to_see_warnings = False
            else:
                rec.is_allowed_to_see_warnings = is_role or rec.can_hr_approve

    @api.depends('employee_id', 'resignation_type_id')
    def _compute_validation_warnings(self):
        today = fields.Date.today()
        for rec in self:
            emp = rec.employee_id
            sep_type = rec.resignation_type_id

            d_count = 0
            if emp and sep_type and sep_type.check_disciplinary and 'discipline.case' in self.env:
                d_count = self.env['discipline.case'].sudo().search_count([
                    ('employee_id', '=', emp.id),
                    ('state', 'not in', ('closed', 'revoked')),
                ])

            rec.warning_disciplinary_count = d_count

    def action_open_disciplinary_cases(self):
        self.ensure_one()
        return {
            'name': _('Active Disciplinary Cases'),
            'type': 'ir.actions.act_window',
            'res_model': 'discipline.case',
            'view_mode': 'list,form',
            'domain': [('employee_id', '=', self.employee_id.id), ('state', 'not in', ['closed', 'revoked'])],
            'context': {'create': False, 'edit': False},
        }

    def action_open_training_commitments(self):
        self.ensure_one()
        return {
            'name': _('Active Contractual Commitments'),
            'type': 'ir.actions.act_window',
            'res_model': 'training.commitment',
            'view_mode': 'list,form',
            'domain': [('commitment_id', '=', self.employee_id.id)],
            'context': {'create': False, 'edit': False},
        }

    def _sync_employee_resignation_fields(self):
        """Synchronize resignation status, remarks (separation type), and approved date to hr.employee."""
        for rec in self:
            emp = rec.employee_id.sudo() if rec.employee_id else False
            if not emp:
                continue
            vals = {}
            # 1. resignation_status (matches resignation state)
            if hasattr(emp, 'resignation_status'):
                vals['resignation_status'] = rec.state if rec.state != 'draft' else False
            # 2. resignation_remarks = separation type name
            if hasattr(emp, 'resignation_remarks'):
                vals['resignation_remarks'] = rec.resignation_type_id.name if rec.resignation_type_id else False
            # 3. resignation_approved_date (set on approval, cleared on draft/returned/revoked)
            if hasattr(emp, 'resignation_approved_date'):
                approved_states = (
                    'approved', 'release_date_set', 'handover_completed',
                    'clearance_in_progress', 'cleared', 'settled', 'completed'
                )
                if rec.state in approved_states:
                    if not emp.resignation_approved_date:
                        vals['resignation_approved_date'] = fields.Date.today()
                elif rec.state in ('draft', 'submitted', 'revoked', 'returned'):
                    vals['resignation_approved_date'] = False
            # 4. resignation_release_date (synced whenever release_date is set, cleared on draft/returned/revoked)
            if hasattr(emp, 'resignation_release_date'):
                if rec.state in ('draft', 'revoked', 'returned'):
                    vals['resignation_release_date'] = False
                else:
                    vals['resignation_release_date'] = rec.release_date or False
            if vals:
                emp.write(vals)
            ver = getattr(emp, 'current_version_id', False)
            if ver and 'has_approved_resignation' in ver._fields:
                approved_states = (
                    'approved', 'release_date_set', 'handover_completed',
                    'clearance_in_progress', 'cleared', 'settled', 'completed'
                )
                ver.sudo().write({'has_approved_resignation': rec.state in approved_states})

    @api.model_create_multi
    def create(self, vals_list):
        is_authorized = self._is_resignation_initiator_or_hr() or self._is_user_acting_hr_manager(self.env.user)
        is_admin = self.env.user.has_group('base.group_system') or self.env.user.has_group('hr_resignation.group_resignation_admin')
        own_emp = self.env['hr.employee'].sudo().search([('user_id', '=', self.env.uid)], limit=1)
        for vals in vals_list:
            if vals.get('name', _('New')) == _('New'):
                vals['name'] = self.env['ir.sequence'].sudo().next_by_code('hr.resignation') or _('New')

            if not self.env.su and not is_authorized:
                if own_emp:
                    if self.search([('employee_id', '=', own_emp.id), ('state', '!=', 'completed')], limit=1):
                        raise UserError(_('An active resignation request already exists for this employee.'))
                    vals['employee_id'] = own_emp.id
                vals['initiated_by'] = 'employee'
                vals['application_date'] = fields.Date.context_today(self)
            # Capture who created the resignation when company-initiated
            if vals.get('initiated_by') == 'company' and not vals.get('initiated_by_user_id'):
                vals['initiated_by_user_id'] = self.env.uid

            if 'release_date' in vals and not self.env.su:
                target_emp_id = vals.get('employee_id')
                is_own = bool(own_emp and target_emp_id == own_emp.id)
                sep_type = self.env['hr.separation.type'].sudo().browse(vals.get('resignation_type_id')) if vals.get('resignation_type_id') else False
                allow_rel = (not is_own) and (is_admin or (is_authorized and sep_type and sep_type.bypass_handover))
                if not allow_rel:
                    vals.pop('release_date', None)
                    vals.pop('release_date_justification', None)

        records = super().create(vals_list)
        for rec in records:
            if rec.state != 'draft':
                rec._sync_employee_resignation_fields()
        return records

    def write(self, vals):
        is_authorized = self._is_resignation_initiator_or_hr() or self._is_user_acting_hr_manager(self.env.user)

        if not self.env.su and not is_authorized:
            vals.pop('initiated_by', None)
            vals.pop('employee_id', None)
            for rec in self:
                if rec.state != 'draft' and rec.initiated_by == 'employee' and 'application_date' in vals:
                    vals.pop('application_date', None)

        if vals.get('initiated_by') == 'company' and 'initiated_by_user_id' not in vals:
            vals['initiated_by_user_id'] = self.env.uid

        if ('release_date' in vals or 'release_date_justification' in vals) and not self.env.context.get('bypass_release_date_check'):
            for rec in self:
                is_emp = bool(rec.employee_id and rec.employee_id.sudo().user_id == self.env.user)
                if is_emp:
                    raise UserError(_('Employees (including Admins) are not authorized to set or change their own Release Date.'))

        if 'release_date' in vals and not self.env.su:
            for rec in self:
                is_admin = self.env.user.has_group('base.group_system') or self.env.user.has_group('hr_resignation.group_resignation_admin')
                is_direct_manager = rec.is_current_manager
                if rec.bypass_handover:
                    if not is_authorized:
                        raise UserError(_('Only POMD Officers, HR Managers, or Administrators can set the Release Date for this separation.'))
                    if rec.state != 'draft' and not (rec.can_hr_approve or is_admin) and not self.env.context.get('bypass_release_date_check'):
                        raise UserError(_('Release Date is readonly after POMD submits the request.'))
                else:
                    if not (is_direct_manager or is_admin):
                        raise UserError(_('Only the employee\'s Direct Manager can set or change the Release Date.'))

                new_rel_date = fields.Date.to_date(vals.get('release_date'))
                if new_rel_date and not rec.bypass_handover and rec.state in ('approved', 'handover_completed') and not self.env.context.get('bypass_release_date_check'):
                    today = fields.Date.today()
                    if rec.expected_last_day and new_rel_date == rec.expected_last_day and today != rec.expected_last_day:
                        raise UserError(_(
                            'The Release Date can only be set to the Expected Last Day (%s) on that actual date. '
                            'Current date must be that date.\n\n'
                            'If the employee is being released on a different date, please set that specific date '
                            'and provide the Release Date Justification.'
                        ) % rec.expected_last_day)

        if 'handover_notes' in vals and not self.env.su:
            is_admin = self._is_resignation_admin()
            for rec in self:
                rec._check_not_own_resignation('enter or modify your own Handover Notes')
                if not (rec.is_current_manager or is_admin):
                    raise UserError(_("Only the employee's Direct Manager or Administrator can enter or modify Handover Notes."))
                if rec.bypass_handover or rec.state != 'approved':
                    raise UserError(_("Handover Notes can only be modified while awaiting Manager Handover (Approved state)."))

        res = super(HrResignation, self).write(vals)
        if any(f in vals for f in ('state', 'resignation_type_id', 'employee_id', 'release_date')):
            self._sync_employee_resignation_fields()
        return res

    def unlink(self):
        if not self.env.su:
            is_hr_or_admin = (
                self.env.user.has_group('hr_resignation.group_resignation_hr_manager')
                or self.env.user.has_group('hr_resignation.group_resignation_admin')
                or self.env.user.has_group('base.group_system')
            )
            if not is_hr_or_admin:
                raise AccessError(_('Only HR Manager and Administrator are allowed to delete resignation requests.'))
        if not self:
            return True
        employees = self.mapped('employee_id')
        now_dt = fields.Datetime.now()
        user_rec = self.env.user
        for rec in self:
            prev_state = rec.state
            rec.sudo().write({
                'active': False,
                'deleted_by_id': user_rec.id,
                'deleted_date': now_dt,
            })
            rec.message_post(
                body=_('Resignation request soft-deleted by <b>%s</b> (previous state: %s).') % (user_rec.name, prev_state),
                message_type='notification',
            )
        for emp in employees:
            other_active = self.env['hr.resignation'].sudo().search_count([
                ('employee_id', '=', emp.id),
                ('active', '=', True),
            ])
            if not other_active and hasattr(emp, 'resignation_status'):
                clear_vals = {
                    'resignation_status': False,
                    'resignation_approved_date': False,
                    'resignation_remarks': False,
                }
                if hasattr(emp, 'resignation_release_date'):
                    clear_vals['resignation_release_date'] = False
                emp.sudo().write(clear_vals)
        return True

    # ==================================================================
    # WORKFLOW ACTIONS
    # ==================================================================

    @api.depends_context('uid')
    @api.depends('coach_id', 'employee_id')
    def _compute_is_current_manager(self):
        current_user = self.env.user
        for rec in self:
            is_mgr = False
            if rec.coach_id and rec.coach_id.sudo().user_id == current_user:
                is_mgr = True
            elif rec.coach_id and rec._is_user_acting_delegate(current_user, rec.coach_id):
                is_mgr = True
            elif rec.employee_id and rec.employee_id.parent_id and rec.employee_id.sudo().parent_id.user_id == current_user:
                is_mgr = True
            elif rec.employee_id and rec.employee_id.parent_id and rec._is_user_acting_delegate(current_user, rec.employee_id.parent_id):
                is_mgr = True
            rec.is_current_manager = is_mgr

    def action_submit(self):
        for rec in self:
            if not rec.rssa:
                try:
                    rec._compute_rssa_info()
                except Exception as e:
                    _logger.warning("Error computing RSSA on approval: %s", e)
            if rec.state != 'draft':
                raise UserError(_('Only draft requests can be submitted.'))
            if not rec.resignation_type_id:
                raise UserError(_('Separation Type is required.'))
            if not rec.employee_id:
                raise UserError(_('Employee is required.'))

            # Explicitly trigger constraints on submit
            rec._check_initiated_by_type()

            today_local = fields.Date.context_today(rec)
            if not rec.application_date:
                raise UserError(_('Resignation Applied Date is required.'))
            if rec.application_date < today_local:
                raise UserError(_('Resignation Applied Date cannot be in the past. Backdating is not allowed.'))

            if rec.bypass_handover:
                if not rec.release_date:
                    raise UserError(_('For this separation type, both Resignation Applied Date and Release Date are mandatory and must be set by HR/POMD when creating the form.'))
                if rec.release_date < today_local:
                    raise UserError(_('Release Date cannot be in the past. Backdating is not allowed.'))
                if rec.release_date < rec.application_date:
                    raise UserError(_('Release Date cannot be earlier than Resignation Applied Date.'))

            if rec.notice_period > 0 and not rec.notice_period_accepted:
                raise UserError(_('You must specify if you accept the Notice Period before submitting your resignation.'))
            rec.name = self.env['ir.sequence'].sudo().next_by_code('hr.resignation') or _('New')
            # Validate Payment Request Declaration
            if rec.payment_request_other and not rec.payment_request_other_detail:
                raise UserError(_(
                    'Please specify the other payable benefits you are '
                    'requesting in the "Specify Other Benefits" field.'))
            # Validate Debt Settlement Authorization
            if not rec.debt_settlement_authorized:
                raise UserError(_(
                    'Debt Settlement Authorization is required.\n\n'
                    'Please confirm the Debt Settlement Authorization before submitting.'))
            if rec.debt_has_other and not rec.debt_other_detail:
                raise UserError(_(
                    'Please specify the other obligations in the '
                    '"Specify Other Obligations" field.'))

            rec.state = 'submitted'

            # Auto-approve if Company-Initiated and user is HR Manager
            if rec.is_company_terminated and self.env.user.has_group('hr_resignation.group_resignation_hr_manager'):
                rec.action_hr_approve()

            # -------------------------------------------------------------
            # ASYNCHRONOUS NOTIFICATIONS
            # Send notifications in a true background thread so the UI
            # responds instantly to the user without waiting.
            # -------------------------------------------------------------
            rec_id = rec.id
            dbname = self.env.cr.dbname
            original_uid = self.env.uid

            def _send_async_notifications(record_id, db_name, uid):
                import threading
                import time
                from odoo.modules.registry import Registry
                from odoo.api import Environment

                # Small delay to ensure the main transaction is committed before we read it
                time.sleep(1)

                try:
                    with Registry(db_name).cursor() as cr:
                        env = Environment(cr, uid, {})
                        rec2 = env['hr.resignation'].sudo().browse(record_id)
                        if not rec2.exists():
                            return

                        emp_name = rec2.employee_id.sudo().name or ''
                        ref = rec2.name or ''

                        is_company = rec2.is_company_terminated
                        sep_type_name = rec2.resignation_type_id.name if rec2.resignation_type_id else 'Separation'

                        # Pre-compute notification text to handle Employee vs HR initiated appropriately
                        if is_company:
                            mgr_subj = 'New Employee Separation: %s' % emp_name
                            mgr_body = 'HR has initiated a %s separation process for %s (%s).' % (sep_type_name, emp_name, ref)

                            hr_subj = 'New Company-Initiated Separation for HR Approval: %s' % emp_name
                            hr_body = 'A company-initiated separation (%s) has been drafted for %s (%s) and is awaiting your approval.' % (sep_type_name, emp_name, ref)

                            emp_subj = 'Separation Process Initiated: %s' % ref
                            emp_body = 'Dear %s,\n\nA company-initiated separation process (%s) has been formally initiated for you (%s). Please await further instructions from HR.' % (emp_name, sep_type_name, ref)
                        else:
                            mgr_subj = 'New Resignation Request: %s' % emp_name
                            mgr_body = '%s has submitted a resignation request (%s).' % (emp_name, ref)

                            hr_subj = 'New Resignation Request for HR Approval: %s' % emp_name
                            hr_body = '%s has submitted a resignation request (%s) and it is awaiting HR Manager approval.' % (emp_name, ref)

                            emp_subj = 'Resignation Request Submitted: %s' % ref
                            emp_body = 'Dear %s,\n\nYour resignation request (%s) has been successfully submitted and is now pending HR Review.' % (emp_name, ref)

                        # 1. OD / RSSA Guarantors (Guarantors who guaranteed this employee)
                        od_info = rec2._get_od_guarantors_info()
                        if od_info['guarantor_partners']:
                            od_subj = 'Separation of OD/RSSA Loanee: %s' % emp_name if is_company else 'Resignation of OD/RSSA Loanee: %s' % emp_name
                            od_body = (
                                'Dear Guarantor,\n\n'
                                'This is to inform you that %s has submitted a resignation request (%s).\n\n'
                                'As an active OD/RSSA Guarantor for this employee, please be advised that the borrower '
                                'has initiated separation from the Bank. Outstanding OD loan balances and guarantee '
                                'commitments must be settled in accordance with Bank procedures.'
                            ) % (emp_name, ref)
                            rec2._send_notification(
                                partner_ids=od_info['guarantor_partners'],
                                subject=od_subj,
                                body=od_body,
                            )
                            rec2.message_post(
                                body='Notification sent to OD Guarantor(s): %s' % ', '.join(od_info['guarantor_names'])
                            )

                        # 1b. Borrowers of loans guaranteed by the resigning employee
                        if od_info['guaranteed_borrower_partners']:
                            b_subj = 'OD/RSSA Guarantee Notice: Guarantor %s Has Submitted Resignation' % emp_name
                            b_body = (
                                'Dear Loanee,\n\n'
                                'Your OD/RSSA loan guarantor, %s, has submitted a resignation request (%s).\n\n'
                                'Because your loan requires an active guarantor, you are required to arrange for a '
                                'replacement guarantor in accordance with the Bank\'s staff loan procedures.'
                            ) % (emp_name, ref)
                            rec2._send_notification(
                                partner_ids=od_info['guaranteed_borrower_partners'],
                                subject=b_subj,
                                body=b_body,
                            )
                            rec2.message_post(
                                body='Notification sent to Borrowers guaranteed by resigning employee: %s' % ', '.join(od_info['guaranteed_borrower_names'])
                            )

                        # 2. Manager & Active Delegates
                        manager = rec2.coach_id or (rec2.employee_id and rec2.employee_id.parent_id)
                        if manager and manager.user_id:
                            mgr_partners = list(manager.user_id.partner_id.ids)
                            del_users = rec2._get_active_delegates_for_employee(manager)
                            if del_users:
                                mgr_partners.extend(del_users.mapped('partner_id').ids)
                            rec2._send_notification(
                                partner_ids=list(set(mgr_partners)),
                                subject=mgr_subj,
                                body=mgr_body,
                            )

                        # 3. Notification for HR Approval & Active HR Delegates (If still submitted and not auto-approved)
                        if rec2.state == 'submitted':
                            hr_manager_ref = env.ref('hr_resignation.group_resignation_hr_manager', raise_if_not_found=False)
                            hr_managers = hr_manager_ref.sudo().user_ids.filtered(lambda u: u.active) if hr_manager_ref else env['res.users'].sudo()
                            hr_manager_partners = list(hr_managers.mapped('partner_id').ids)
                            for hr_u in hr_managers:
                                if hr_u.employee_id:
                                    hr_del_users = rec2._get_active_delegates_for_employee(hr_u.employee_id)
                                    if hr_del_users:
                                        hr_manager_partners.extend(hr_del_users.mapped('partner_id').ids)

                            if hr_manager_partners:
                                rec2._send_notification(
                                    partner_ids=list(set(hr_manager_partners)),
                                    subject=hr_subj,
                                    body=hr_body,
                                )

                        # 4. POMD Officers — always informed of every new submission
                        pomd_ref = env.ref('hr_resignation.group_pomd_officer', raise_if_not_found=False)
                        if pomd_ref:
                            pomd_partners = pomd_ref.sudo().user_ids.filtered(lambda u: u.active).mapped('partner_id').ids
                            if pomd_partners:
                                if is_company:
                                    pomd_subj = 'New Separation Request: %s' % emp_name
                                    pomd_body = 'A company-initiated separation (%s) has been submitted for %s (%s) and is awaiting HR Manager approval.' % (sep_type_name, emp_name, ref)
                                else:
                                    pomd_subj = 'New Resignation Request: %s' % emp_name
                                    pomd_body = '%s has submitted a resignation request (%s) and it is awaiting HR Manager approval.' % (emp_name, ref)
                                rec2._send_notification(
                                    partner_ids=pomd_partners,
                                    subject=pomd_subj,
                                    body=pomd_body,
                                )

                        # 5. Employee confirmation
                        emp_user = rec2.employee_id.sudo().user_id
                        if emp_user and emp_user.active:
                            rec2._send_notification(
                                partner_ids=emp_user.partner_id.ids,
                                subject=emp_subj,
                                body=emp_body,
                            )

                        cr.commit()
                except Exception as e:
                    import logging
                    logging.getLogger(__name__).error('Async notification failed: %s', e, exc_info=True)

            # Start the background thread
            import threading
            t = threading.Thread(target=_send_async_notifications, args=(rec_id, dbname, original_uid))
            t.daemon = True
            t.start()
            # -------------------------------------------------------------

        # Build a rich, personalised success message for the submitting user
        rec = self[:1]
        emp_name = rec.employee_id.sudo().name if rec else ''
        ref = rec.name if rec else ''
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Submitted Successfully!'),
                'message': _('✅ Resignation request %s submitted successfully! Dear %s, your request has been received and is now pending HR Review. You will be notified at each step of the process.') % (ref, emp_name),
                'type': 'success',
                'sticky': False,
                'next': {
                    'type': 'ir.actions.act_window',
                    'res_model': 'hr.resignation',
                    'res_id': rec.id,
                    'view_mode': 'form',
                    'views': [[False, 'form']],
                    'target': 'current',
                    'context': {'form_view_initial_mode': 'readonly'},
                },
            },
        }

    def action_hr_approve(self):
        self._check_not_own_resignation('approve your own resignation')
        if not self._is_user_acting_hr_manager(self.env.user):
            raise UserError(_('Only HR Manager or an authorized acting delegate can approve resignation requests.'))
        for rec in self:
            if rec.state != 'submitted':
                raise UserError(_('Only submitted requests can be approved.'))

            # Pre-separation checks: advisory only (displayed in red before approval, non-blocking)
            sep_type = rec.resignation_type_id
            if sep_type:
                approval_notes = []
                if sep_type.check_disciplinary and rec.warning_disciplinary_count > 0:
                    approval_notes.append(_("Notice: Approved with %d active disciplinary case(s).") % rec.warning_disciplinary_count)
                if approval_notes:
                    rec.message_post(body="<br/>".join(approval_notes))

            rec.state = 'approved'

            # Post audit note if approved by an acting delegate
            acting_hr_del = rec._get_acting_hr_delegation(self.env.user)
            if acting_hr_del:
                rec.message_post(
                    body=_(
                        "<p><strong>Approved via HR Delegation</strong><br/>"
                        "Approved by acting delegate <strong>%(delegate)s</strong> on behalf of HR Manager <strong>%(manager)s</strong> "
                        "under Delegation Reference <strong>%(ref)s</strong>.</p>"
                    ) % {
                        'delegate': self.env.user.name,
                        'manager': acting_hr_del.employee_id.name,
                        'ref': acting_hr_del.name,
                    }
                )

            # Update the flag on the contract
            rec._sync_version_approved_resignation_flag(True)

            # Assign exit interview only for employee-initiated separations (excluded for company-initiated)
            if not rec.is_company_terminated:
                template = rec._get_active_exit_interview_template()
                if template:
                    if not rec.exit_interview_id:
                        interview = self.env['hr.exit.interview'].sudo().create({
                            'resignation_id': rec.id,
                            'employee_id': rec.employee_id.id,
                            'template_id': template.id,
                        })
                        rec.exit_interview_id = interview
                else:
                    # No active template configured -> automatically waive exit interview so employee is not asked and workflow is not blocked
                    rec.exit_interview_waived = True

            # -------------------------------------------------------------
            # ASYNCHRONOUS NOTIFICATIONS & ACTIVITIES
            # Send all approval notifications in a true background thread
            # so the UI responds instantly to the manager/HR.
            # -------------------------------------------------------------
            rec_id = rec.id
            dbname = self.env.cr.dbname
            original_uid = self.env.uid

            def _send_async_hr_approve_notifications(record_id, db_name, uid):
                import time
                from odoo.modules.registry import Registry
                from odoo.api import Environment

                time.sleep(1)
                try:
                    with Registry(db_name).cursor() as cr:
                        env = Environment(cr, uid, {})
                        rec2 = env['hr.resignation'].sudo().browse(record_id)
                        if not rec2.exists():
                            return

                        emp_user = rec2.employee_id.sudo().user_id
                        emp_name = rec2.employee_id.sudo().name or ''
                        rec_name = rec2.name or ''

                        if rec2.exit_interview_id and not rec2.exit_interview_waived:
                            if emp_user and emp_user.active:
                                try:
                                    rec2.activity_schedule(
                                        'mail.mail_activity_data_todo',
                                        user_id=emp_user.id,
                                        note='Please complete your exit interview.',
                                    )
                                except Exception:
                                    pass

                        # Notify OD Guarantors & Guaranteed Borrowers
                        od_info = rec2._get_od_guarantors_info()
                        if od_info['guarantor_partners']:
                            g_subj = 'Resignation Approved for OD/RSSA Loanee: %s' % emp_name
                            g_body = (
                                'Dear Guarantor,\n\n'
                                'The resignation request (%s) for %s has been formally approved by People Operation Management Directorate.\n\n'
                                'As an active OD/RSSA Guarantor for this employee, please be advised that the separation and clearance '
                                'process is now in progress. Outstanding OD balances and guarantee releases must be settled in '
                                'accordance with the Bank\'s procedures before final release.'
                            ) % (rec_name, emp_name)
                            rec2._send_notification(
                                partner_ids=od_info['guarantor_partners'],
                                subject=g_subj,
                                body=g_body,
                            )
                            rec2.message_post(
                                body='Approval notification sent to OD Guarantor(s): %s' % ', '.join(od_info['guarantor_names'])
                            )

                        if od_info['guaranteed_borrower_partners']:
                            b_subj = 'Urgent: Guarantor Resignation Approved for %s — Replacement Required' % emp_name
                            b_body = (
                                'Dear Loanee,\n\n'
                                'The resignation request (%s) for %s has been formally approved by People Operation Management Directorate.\n\n'
                                'Since %s is an active guarantor for your OD/RSSA loan, you are required to immediately arrange '
                                'for a replacement guarantor in accordance with the Bank\'s procedures.'
                            ) % (rec_name, emp_name, emp_name)
                            rec2._send_notification(
                                partner_ids=od_info['guaranteed_borrower_partners'],
                                subject=b_subj,
                                body=b_body,
                            )
                            rec2.message_post(
                                body='Approval notification sent to Borrowers guaranteed by resigning employee: %s' % ', '.join(od_info['guaranteed_borrower_names'])
                            )

                        # Notify direct manager & active delegate
                        manager = rec2.coach_id or (rec2.employee_id and rec2.employee_id.parent_id)
                        manager_user = manager.sudo().user_id if manager else False
                        if manager_user and manager_user.active:
                            mgr_partners = list(manager_user.partner_id.ids)
                            del_users = rec2._get_active_delegates_for_employee(manager)
                            if del_users:
                                mgr_partners.extend(del_users.mapped('partner_id').ids)
                            rec2._send_notification(
                                partner_ids=list(set(mgr_partners)),
                                subject='Resignation Approved — Please Complete Handover / Set Release Date: %s' % emp_name,
                                body=(
                                    'The resignation request (%s) for %s has been approved by HR. '
                                    'Please open the record and proceed with Handover notes and Release Date.'
                                ) % (rec_name, emp_name),
                            )

                        # Notify POMD officers
                        pomd_group = env.ref('hr_resignation.group_pomd_officer', raise_if_not_found=False)
                        if pomd_group:
                            pomd_partners = pomd_group.sudo().user_ids.mapped('partner_id').ids
                            if pomd_partners:
                                rec2._send_notification(
                                    partner_ids=pomd_partners,
                                    subject='Resignation Approved: %s' % emp_name,
                                    body=(
                                        'The resignation request for %s has been formally approved by HR. '
                                        'The direct manager is now prompted to set the Release Date.'
                                    ) % emp_name,
                                )

                        # Notify the employee with dynamic separation checklist
                        emp_user = rec2.employee_id.sudo().user_id if rec2.employee_id else False
                        if emp_user and emp_user.active and emp_user.partner_id:
                            checklist_items = []
                            od_bal = float(getattr(rec2, 'od_balance', 0.0) or 0.0)
                            if od_bal > 0:
                                checklist_items.append(
                                    "Outstanding OD Settlement: Please ensure that your outstanding OD balance (%s ETB) is fully settled." % f"{od_bal:,.2f}"
                                )
                            if getattr(rec2, 'has_od_guarantee', False) or getattr(rec2, 'guarantor_ids', False):
                                checklist_items.append(
                                    "OD Guarantee Release: Since you have guaranteed another staff member's OD facility, please ensure that the guarantee is released in accordance with the Bank's procedures."
                                )
                            ext_g_list = []
                            if rec2.employee_id and 'guarentees.details' in env:
                                g_recs = env['guarentees.details'].sudo().search([
                                    ('employee_id', '=', rec2.employee_id.id),
                                    ('type', '=', 'external'),
                                    ('state', '=', 'active'),
                                ])
                                for g in g_recs:
                                    p = g.external_person_name or ''
                                    o = g.name_of_institution or ''
                                    if p or o:
                                        ext_g_list.append(f"{p}{(' (' + o + ')') if o else ''}")
                            if ext_g_list or getattr(rec2, 'has_external_guarantee', False) or getattr(rec2, 'external_guarantee', False) or rec2.external_guarantee_ids:
                                detail = (": " + ", ".join(ext_g_list)) if ext_g_list else ""
                                checklist_items.append(
                                    f"External Guarantee Release: Since you have guaranteed an employee of another organization{detail}, please ensure that the guarantee is released."
                                )
                            sep_type = rec2.resignation_type_id
                            exit_waived = bool(sep_type and getattr(sep_type, 'waive_exit_interview', False))
                            if not exit_waived:
                                checklist_items.append(
                                    "Exit Interview: Please complete the exit interview as part of the resignation process."
                                )

                            req_block = ""
                            if checklist_items:
                                numbered = "\n".join(f"{i}. {item}" for i, item in enumerate(checklist_items, start=1))
                                req_block = (
                                    "\n\nTo facilitate the completion of your separation process, please ensure that the following requirements are fulfilled:\n"
                                    + numbered
                                )

                            emp_body = (
                                f"Dear {emp_name},\n\n"
                                f"This is to inform you that your resignation request ({rec_name}) has been formally approved by People Operation Management Directorate."
                                f"{req_block}\n\n"
                                "Thank you for your service and contribution to Bunna Bank.\n"
                                "People Operation Management Directorate"
                            )
                            rec2._send_notification(
                                partner_ids=[emp_user.partner_id.id],
                                subject=f"Your Resignation Has Been Approved: {rec_name}",
                                body=emp_body,
                            )

                        # Notify Auditor
                        auditor_group = env.ref('hr_resignation.group_resignation_auditor', raise_if_not_found=False)
                        if auditor_group:
                            auditor_partners = auditor_group.sudo().user_ids.mapped('partner_id').ids
                            if auditor_partners:
                                rec2._send_notification(
                                    partner_ids=auditor_partners,
                                    subject='Resignation Approved: %s' % emp_name,
                                    body=(
                                        'The resignation request for %s has been formally approved by HR. '
                                        'The separation process is now moving forward.'
                                    ) % emp_name,
                                )

                        cr.commit()
                except Exception as e:
                    import logging
                    logging.getLogger(__name__).error("Async HR approval notification failed: %s", e, exc_info=True)

            import threading
            t = threading.Thread(target=_send_async_hr_approve_notifications, args=(rec_id, dbname, original_uid))
            t.daemon = True
            t.start()

            if rec.bypass_handover:
                # Bypass the handover wait completely for separation types configured to bypass handover
                rec.action_complete_handover()
        rec = self[:1]
        ref = rec.name if rec else ''
        return self._show_success_message(_("Resignation request %(ref)s has been successfully approved! Next step: Handover & Clearance.") % {'ref': ref})

    def action_set_release_date(self):
        self._check_not_own_resignation('set your own Release Date')
        is_admin = self._is_resignation_admin()
        for rec in self:
            if not (rec.is_current_manager or rec.can_hr_approve or is_admin):
                raise UserError(_('Only the Direct Manager, an authorized delegate, HR, or Administrator can set the Release Date.'))
            if rec.bypass_handover:
                raise UserError(_('Release Date for this separation type is set by HR/POMD during initiation.'))
            if rec.state != 'handover_completed':
                raise UserError(_('Can only set Release Date after the Handover is completed.'))
            if not rec.release_date:
                raise UserError(_('Please specify the Release Date before confirming.'))
            if rec.release_date < fields.Date.context_today(rec):
                raise UserError(_('Release Date cannot be in the past. Backdating is not allowed.'))

            # today = fields.Date.today()
            # if not rec.bypass_handover and rec.expected_last_day:
            #     if rec.release_date != rec.expected_last_day and not rec.release_date_justification:
            #         raise UserError(_('Because the Release Date differs from the Expected Last Day, you must provide a justification.'))
            #     if rec.release_date == rec.expected_last_day and today != rec.expected_last_day:
            #         raise UserError(_(
            #             'The Release Date can only be set to the Expected Last Day (%s) on that actual date. '
            #             'Current date must be that date.\n\n'
            #             'If the employee is being released on a different date, please set that specific date '
            #             'and provide the Release Date Justification.'
            #         ) % rec.expected_last_day)

            # Validation for exit interview at release date (only for employee-initiated)
            if not rec.is_company_terminated and rec.initiated_by != 'company' and not rec.exit_interview_waived and rec.has_active_exit_template and (not rec.exit_interview_id or rec.exit_interview_id.sudo().state != 'completed'):
                raise UserError(_('The employee must complete the exit interview before the Release Date can be set.'))

            rec.state = 'clearance_in_progress'

            # Audit trail if executed by acting delegate
            acting_mgr_del = rec._get_acting_delegation(self.env.user, rec.coach_id or (rec.employee_id and rec.employee_id.parent_id))
            if acting_mgr_del:
                rec.message_post(
                    body=_(
                        "<p><strong>Release Date Set via Delegation</strong><br/>"
                        "Release Date (%(date)s) set by acting delegate <strong>%(delegate)s</strong> on behalf of Direct Manager <strong>%(manager)s</strong> "
                        "under Delegation Reference <strong>%(ref)s</strong>.</p>"
                    ) % {
                        'date': rec.release_date,
                        'delegate': self.env.user.name,
                        'manager': acting_mgr_del.employee_id.name,
                        'ref': acting_mgr_del.name,
                    }
                )

            # Create clearance lines
            rec._create_clearance_lines()

            # Sync release date to any pre-existing draft settlement (e.g. debt offsetting)
            if rec.settlement_id and rec.settlement_id.state == 'draft':
                rec.settlement_id.sudo().write({
                    'settlement_date': rec.release_date,
                    'cbs_end_date': rec.release_date,
                })

            # -------------------------------------------------------------
            # ASYNCHRONOUS NOTIFICATIONS
            # Send clearance notifications in background thread
            # -------------------------------------------------------------
            rec_id = rec.id
            dbname = self.env.cr.dbname
            original_uid = self.env.uid

            def _send_async_release_date_notifications(record_id, db_name, uid):
                import time
                from odoo.modules.registry import Registry
                from odoo.api import Environment

                time.sleep(1)
                try:
                    with Registry(db_name).cursor() as cr:
                        env = Environment(cr, uid, {})
                        rec2 = env['hr.resignation'].sudo().browse(record_id)
                        if not rec2.exists():
                            return

                        emp_name = rec2.employee_id.sudo().name or ''
                        rel_date = str(rec2.release_date)

                        # Notify ONLY HR Manager, POMD Officer, and Administrator roles
                        hr_partners = []
                        hr_manager_ref = env.ref('hr_resignation.group_resignation_hr_manager', raise_if_not_found=False)
                        if hr_manager_ref:
                            hr_partners.extend(hr_manager_ref.sudo().user_ids.mapped('partner_id').ids)
                        pomd_ref = env.ref('hr_resignation.group_pomd_officer', raise_if_not_found=False)
                        if pomd_ref:
                            hr_partners.extend(pomd_ref.sudo().user_ids.mapped('partner_id').ids)
                        admin_ref = env.ref('hr_resignation.group_resignation_admin', raise_if_not_found=False)
                        if admin_ref:
                            hr_partners.extend(admin_ref.sudo().user_ids.mapped('partner_id').ids)
                        if hr_partners:
                            rec2._send_notification(
                                partner_ids=list(set(hr_partners)),
                                subject='Release Date Set for %s' % emp_name,
                                body='The Release Date for %s has been set to %s. Handover and clearance processing can now proceed.' % (emp_name, rel_date)
                            )

                        # Notify clearance units & active delegates
                        for line in rec2.clearance_line_ids:
                            if line.responsible_user and line.responsible_user.partner_id:
                                line_partners = list(line.responsible_user.partner_id.ids)
                                if line.responsible_user.employee_id:
                                    del_users = rec2._get_active_delegates_for_employee(line.responsible_user.employee_id)
                                    if del_users:
                                        line_partners.extend(del_users.mapped('partner_id').ids)
                                rec2._send_notification(
                                    partner_ids=list(set(line_partners)),
                                    subject='Clearance Action Required: %s' % emp_name,
                                    body='The Release Date for %s is set to %s. You may now begin clearance processing.' % (emp_name, rel_date)
                                )

                        cr.commit()
                except Exception as e:
                    import logging
                    logging.getLogger(__name__).error("Async release date notification failed: %s", e, exc_info=True)

            import threading
            t = threading.Thread(target=_send_async_release_date_notifications, args=(rec_id, dbname, original_uid))
            t.daemon = True
            t.start()
        return self._show_success_message(_("Release Date successfully recorded! Clearance processing is now in progress."))

    def action_complete_handover(self):
        self._check_not_own_resignation('complete your own handover')
        is_admin = self._is_resignation_admin()
        for rec in self:
            is_bypass_hr = bool(rec.bypass_handover and rec.can_hr_approve)
            if not (rec.is_current_manager or is_bypass_hr or is_admin):
                raise UserError(_('Only the Direct Manager, an authorized acting delegate, or Administrator can complete the handover.'))
            if rec.state != 'approved':
                raise UserError(_('Handover can only be completed after HR approval.'))

            # Just require the text field to have something in it (strip HTML tags)
            from odoo.tools import html2plaintext
            if not rec.bypass_handover and (not rec.handover_notes or not html2plaintext(rec.handover_notes).strip()):
                raise UserError(_('Handover Notes are required.'))

            rec.state = 'handover_completed'

            # Audit trail if executed by acting delegate
            acting_mgr_del = rec._get_acting_delegation(self.env.user, rec.coach_id or (rec.employee_id and rec.employee_id.parent_id))
            if acting_mgr_del:
                rec.message_post(
                    body=_(
                        "<p><strong>Handover Completed via Delegation</strong><br/>"
                        "Handover notes recorded and completed by acting delegate <strong>%(delegate)s</strong> on behalf of Direct Manager <strong>%(manager)s</strong> "
                        "under Delegation Reference <strong>%(ref)s</strong>.</p>"
                    ) % {
                        'delegate': self.env.user.name,
                        'manager': acting_mgr_del.employee_id.name,
                        'ref': acting_mgr_del.name,
                    }
                )

            # --- USER REQUEST: Create clearance lines & Notify on handover complete ---
            if not rec.clearance_line_ids:
                rec._create_clearance_lines()

            if rec.bypass_handover:
                # Bypass action_set_release_date validations for separation types where HR sets release date
                # since HR already set the release date during creation.
                rec.state = 'clearance_in_progress'
        return self._show_success_message(_("Handover has been marked as completed successfully!"))

    def action_complete_exit_interview(self):
        self.ensure_one()
        if not self.can_view_exit_interview:
            raise UserError(_('Exit interviews are strictly confidential and accessible only to HR, POMD, and the resigning employee.'))
        active_template = self._get_active_exit_interview_template()
        if not self.exit_interview_id:
            if not active_template:
                raise UserError(_('No active exit interview template is currently available in the system. Please contact HR.'))
            interview = self.env['hr.exit.interview'].sudo().create({
                'resignation_id': self.id,
                'employee_id': self.employee_id.id,
                'template_id': active_template.id,
            })
            self.exit_interview_id = interview
        else:
            # If the interview exists in draft state and the active template changed or was deactivated,
            # dynamically switch the draft interview to the currently active template so the employee answers the active questions!
            if self.exit_interview_id.state == 'draft' and active_template and self.exit_interview_id.template_id != active_template:
                self.exit_interview_id.sudo().write({'template_id': active_template.id})
            elif self.exit_interview_id.state == 'draft' and not active_template and not self.exit_interview_id.template_id.active:
                raise UserError(_('The exit interview template has been deactivated and no alternative active template is configured. Please contact HR.'))
        return self.exit_interview_id.action_open_interview()

    def action_mark_exit_interviewed(self):
        for rec in self:
            if rec.state != 'approved':
                raise UserError(_('Please wait for HR Approval first.'))

            rec._check_and_advance_cleared()
        return self._show_success_message(_('Exit interview marked as completed.'))

    def action_waive_exit_interview(self):
        is_hr = self._is_user_acting_hr_manager(self.env.user)
        is_pomd = self.env.user.has_group('hr_resignation.group_pomd_officer')
        is_auditor = self.env.user.has_group('hr_resignation.group_resignation_auditor')
        if not (is_pomd or is_auditor or is_hr):
            raise UserError(_('Only a POMD Officer, Auditor, or HR Manager (or authorized delegate) can waive the exit interview.'))
        for rec in self:
            if rec.state not in ('approved', 'release_date_set', 'clearance_in_progress'):
                raise UserError(_('Please wait for HR Approval first before waiving exit interview.'))
            rec.exit_interview_waived = True
            rec.message_post(body=_("Exit Interview has been waived."))
            rec._check_and_advance_cleared()
        return self._show_success_message(_('Exit interview successfully waived.'))

    def action_complete_clearance(self):
        is_hr = self._is_user_acting_hr_manager(self.env.user)
        is_pomd = self.env.user.has_group('hr_resignation.group_pomd_officer')
        is_auditor = self.env.user.has_group('hr_resignation.group_resignation_auditor')
        if not (is_pomd or is_auditor or is_hr):
            raise UserError(_('Only a POMD Officer, Auditor, or HR Manager (or authorized delegate) can complete clearance.'))
        for rec in self:
            if not rec.is_company_terminated and not rec.exit_interview_waived and rec.has_active_exit_template and (not rec.exit_interview_id or rec.exit_interview_id.sudo().state != 'completed'):
                raise UserError(_('The Exit Interview has to be processed first, unless waived by authorized HR or POMD personnel.'))
            mandatory = rec.clearance_line_ids.filtered('is_mandatory')
            if not mandatory:
                raise UserError(_('No mandatory clearance lines found.'))
            unresolved = mandatory.filtered(lambda l: l.state not in _CLEARANCE_DONE_STATES)
            if unresolved:
                raise UserError(_(
                    'Cannot complete clearance: %d mandatory clearance line(s) are still pending or rejected.')
                                % len(unresolved))
            rec.state = 'cleared'

        if len(self) == 1:
            return self.action_process_settlement()

    def action_process_settlement(self):
        self._check_not_own_resignation('process your own settlement')
        is_hr = self._is_user_acting_hr_manager(self.env.user)
        is_pomd = self.env.user.has_group('hr_resignation.group_pomd_officer')
        is_auditor = self.env.user.has_group('hr_resignation.group_resignation_auditor')
        if not (is_pomd or is_auditor or is_hr):
            raise UserError(_('Only a POMD Officer, Auditor, or HR Manager (or authorized delegate) can process settlement.'))
        self.ensure_one()
        if not self.settlement_id:
            settlement = self.env['hr.resignation.settlement'].sudo().create({
                'resignation_id': self.id,
                'employee_id': self.employee_id.id,
                'settlement_date': self.release_date,
                'cbs_start_date': self.application_date,
                'cbs_end_date': self.release_date,
            })
            self.settlement_id = settlement
        else:
            vals_sync = {}
            if self.application_date and self.settlement_id.cbs_start_date != self.application_date:
                vals_sync['cbs_start_date'] = self.application_date
            if self.release_date and self.settlement_id.cbs_end_date != self.release_date:
                vals_sync['cbs_end_date'] = self.release_date
            if self.release_date and self.settlement_id.settlement_date != self.release_date:
                vals_sync['settlement_date'] = self.release_date
            if self.settlement_id.cbs_sync_status and any(w in (self.settlement_id.cbs_sync_status or '') for w in ['CBS Timeout', 'took >', '[Notice]', 'Connection Error', 'CBS HTTP', 'CBS 404', 'CBS Notice', 'Verified:']):
                vals_sync['cbs_sync_status'] = False
            if self.settlement_id.cbs_pf_sync_status and any(w in (self.settlement_id.cbs_pf_sync_status or '') for w in ['CBS Timeout', 'took >', '[Notice]', 'Connection Error', 'CBS HTTP', 'CBS 404', 'CBS Notice', 'Verified:']):
                vals_sync['cbs_pf_sync_status'] = False
            if vals_sync:
                self.settlement_id.sudo().write(vals_sync)
        action = self.env['ir.actions.act_window']._for_xml_id('hr_resignation.action_hr_settlement')
        action.update({
            'res_id': self.settlement_id.id,
            'views': [(self.env.ref('hr_resignation.hr_settlement_view_form').id, 'form')],
            'view_mode': 'form',
            'target': 'current',
        })
        return action

    def _can_initiate_debt_offsetting(self):
        user = self.env.user
        return bool(
            user.has_group('hr_resignation.group_pomd_officer')
            or user.has_group('hr_resignation.group_resignation_hr_manager')
            or user.has_group('hr_resignation.group_resignation_admin')
            or user.has_group('base.group_system')
            or self._is_user_acting_hr_manager(user)
        )

    def action_open_debt_offset_wizard(self):
        self.ensure_one()
        self._check_not_own_resignation('initiate debt offsetting on your own resignation')
        if not self._can_initiate_debt_offsetting():
            raise UserError(_('Only POMD Officer, HR Manager, or Administrator is authorized to initiate settlement for debt offsetting.'))
        if self.settlement_id:
            return self.action_process_settlement()
        if self.release_date and self.debt_offset_pending_justification:
            return self.action_process_settlement_for_debt_offsetting(self.debt_offset_pending_justification)
        return {
            'name': _('Initiate Settlement for Debt Offsetting'),
            'type': 'ir.actions.act_window',
            'res_model': 'hr.settlement.debt.offset.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_resignation_id': self.id},
        }

    def action_process_settlement_for_debt_offsetting(self, justification):
        self.ensure_one()
        self._check_not_own_resignation('process debt offsetting on your own resignation')
        if not self._can_initiate_debt_offsetting():
            raise UserError(_('Only POMD Officer, HR Manager, or Administrator is authorized to process settlement for debt offsetting.'))

        # Explicitly authorize debt offsetting on the separation record
        self.debt_settlement_authorized = True
        self.debt_offset_pending_justification = False

        # Ensure release date is set if not already set (e.g. when initiated before handover)
        if not self.release_date:
            today = fields.Date.context_today(self)
            self.sudo().with_context(bypass_release_date_check=True).write({
                'release_date': today,
                'release_date_justification': _('Early departure settlement for debt offsetting: %s') % (justification or '')
            })

        rel_date = self.release_date or fields.Date.context_today(self)
        app_date = self.application_date or fields.Date.context_today(self)

        # Ensure clearance tasks exist so loan/asset departments are tracked
        if not self.clearance_line_ids:
            try:
                self._create_clearance_lines()
            except Exception:
                pass

        if not self.settlement_id:
            settlement = self.env['hr.resignation.settlement'].sudo().create({
                'resignation_id': self.id,
                'employee_id': self.employee_id.id,
                'settlement_date': rel_date,
                'cbs_start_date': app_date,
                'cbs_end_date': rel_date,
                'is_debt_offsetting': True,
                'debt_offsetting_justification': justification,
            })
            self.settlement_id = settlement
            try:
                settlement.action_generate_lines()
            except Exception:
                pass
        else:
            self.settlement_id.sudo().write({
                'is_debt_offsetting': True,
                'debt_offsetting_justification': justification,
            })

        self.message_post(
            body=_('<b>Settlement Initiated for Debt Offsetting</b> by %s.<br/><b>Justification:</b> %s') % (
                self.env.user.name, justification
            ),
            message_type='notification'
        )
        action = self.env['ir.actions.act_window']._for_xml_id('hr_resignation.action_hr_settlement')
        action.update({
            'res_id': self.settlement_id.id,
            'views': [(self.env.ref('hr_resignation.hr_settlement_view_form').id, 'form')],
            'view_mode': 'form',
            'target': 'current',
        })
        return action

    def action_settlement_submit(self):
        for rec in self:
            if rec.settlement_id:
                rec.settlement_id.action_confirm_settlement()

    def action_settlement_approve(self):
        for rec in self:
            if rec.settlement_id:
                rec.settlement_id.action_approve_settlement()

    def action_settlement_pay(self):
        for rec in self:
            if rec.settlement_id:
                rec.settlement_id.action_mark_paid()

    def action_mark_settled_no_payment(self):
        """
        For employees who are not entitled to any payment (e.g. probation termination
        with no eligible benefits), HR Manager can mark the resignation as settled
        directly without going through the payment workflow. The Certificate of Release
        is then available to be issued.
        """
        is_hr = self._is_user_acting_hr_manager(self.env.user)
        if not is_hr:
            raise UserError(_('Only an HR Manager or authorized delegate can mark a case as settled with no payment.'))
        for rec in self:
            if rec.state != 'cleared':
                raise UserError(_('Clearance must be completed before marking as settled.'))
            if (rec.liability or 0.0) >= 0.01 and (not rec.settlement_id or rec.settlement_id.state != 'paid'):
                raise UserError(_(
                    'Cannot mark as Settled (No Payment Required): Employee did not serve the notice period and owes a '
                    'Notice Period Liability of %s ETB. Please process the final settlement first.'
                ) % ('{:,.2f}'.format(rec.liability)))
            if not rec.has_no_payment_configured:
                raise UserError(_('This separation type has financial entitlements configured. Please process the final settlement.'))
            s = rec.settlement_id
            if s:
                unpaid_amt = 0.0
                if not s.od_subsequent_covered:
                    unpaid_amt = max(
                        s.journal_unpaid_od or 0.0,
                        s.outstanding_debt_deduction or 0.0,
                        abs(s.debt_rssa_loan or 0.0),
                    )
                if rec.is_certificate_blocked_by_debt or unpaid_amt >= 0.01:
                    raise UserError(_(
                        'Cannot mark as Settled (No Payment Required): Employee has an unpaid OD/debt balance of %s ETB.\n\n'
                        'Even when salary, allowances, cash indemnity, PF, leave, and severance are disabled, '
                        'the OD loan must be settled in CBS and verified via "Verify Remaining OD in CBS" first.'
                    ) % ('{:,.2f}'.format(unpaid_amt)))
            else:
                live_od = abs(rec.rssa or 0.0)
                if live_od < 0.01:
                    live_od = rec.env['hr.resignation.settlement']._fetch_live_od_debt_safe(rec.employee_id)
                if live_od >= 0.01:
                    rec.rssa = live_od
                    raise UserError(_(
                        'Cannot mark as Settled (No Payment Required): Employee has an active OD/RSSA loan balance of %s ETB.\n\n'
                        'Please process Settlement / verify OD clearance in CBS before settling.'
                    ) % ('{:,.2f}'.format(live_od)))
            # Move settlement to paid state if it exists and is in draft
            if s and s.state == 'draft':
                s.sudo().write({
                    'state': 'paid',
                    'paid_by_id': self.env.user.id,
                    'paid_date': fields.Datetime.now(),
                })
            rec.state = 'settled'
            rec.message_post(
                body=_('Marked as Settled (No Payment): No financial entitlements are applicable for this separation. Certificate of Release is now available.'),
                message_type='notification',
            )
        return self._show_success_message(_('Case marked as settled. You can now issue the Certificate of Release.'))

    def action_confirm_settled(self):
        is_hr = self._is_user_acting_hr_manager(self.env.user)
        is_pomd = self.env.user.has_group('hr_resignation.group_pomd_officer')
        is_auditor = self.env.user.has_group('hr_resignation.group_resignation_auditor')
        if not (is_pomd or is_auditor or is_hr):
            raise UserError(_('Only a POMD Officer, Auditor, or HR Manager (or authorized delegate) can confirm settlement.'))
        for rec in self:
            if rec.state != 'cleared':
                raise UserError(_('Clearance must be completed before settlement.'))
            if rec.settlement_id and rec.settlement_id.state not in ('paid', 'liability_due') and not rec.has_no_payment_configured:
                raise UserError(_(
                    'Cannot confirm as Settled: The final settlement for this employee is currently "%s" and has not yet been finalized.\n\n'
                    'Please finalize the settlement payment workflow first.'
                ) % dict(rec.settlement_id._fields['state'].selection).get(rec.settlement_id.state, rec.settlement_id.state))
            rec.state = 'settled'
        return self._show_success_message(_('Settlement confirmed successfully.'))

    def _check_hr_letter_print_access(self):
        """Ensure only HR Managers, POMD Officers, Admins, or acting HR Manager delegates can print letters."""
        if self.env.su:
            return
        user = self.env.user
        is_authorized = (
            self._is_user_acting_hr_manager(user)
            or user.has_group('hr_resignation.group_resignation_hr_manager')
            or user.has_group('hr_resignation.group_pomd_officer')
            or user.has_group('hr_resignation.group_resignation_admin')
            or user.has_group('base.group_system')
        )
        if not is_authorized:
            raise AccessError(_('Only HR Managers or HR (POMD) Officers can print the Resignation Acceptance Letter, Notification of Termination, or Certificate of Release.'))

    def _check_certificate_printable(self):
        """Ensure Certificate of Release can only be printed after payment completion and full debt coverage."""
        for rec in self:
            if rec.state != 'completed':
                raise UserError(_(
                    'Certificate of Release is only printable after settlement payment is completed and the certificate has been issued.'
                ))
            if rec.settlement_id and rec.settlement_id.state == 'liability_due':
                raise UserError(_(
                    'Certificate of Release cannot be printed while the employee owes a settlement / Notice Period liability '
                    '(%s ETB) to the Bank. Confirm employee repayment first.'
                ) % ('{:,.2f}'.format(rec.settlement_id.employee_liability_remaining or abs(rec.settlement_net or 0.0))))
            if rec.settlement_id and rec.settlement_id.state != 'paid' and not rec.has_no_payment_configured:
                raise UserError(_(
                    'Certificate of Release cannot be printed until the final settlement payment is completed.'
                ))
            if rec.is_certificate_blocked_by_debt:
                raise UserError(_(
                    'Certificate of Release cannot be printed while an unpaid OD/loan or settlement liability remains '
                    '(Posted to OD: %s ETB, Remaining Unpaid: %s ETB).'
                ) % (
                    '{:,.2f}'.format(rec.settlement_posted_od or 0.0),
                    '{:,.2f}'.format(rec.settlement_unpaid_od or rec.settlement_employee_liability_remaining or abs(rec.settlement_net or 0.0)),
                ))

    def action_issue_certificate(self):
        is_hr = self._is_user_acting_hr_manager(self.env.user)
        is_pomd = self.env.user.has_group('hr_resignation.group_pomd_officer')

        if not (is_hr or is_pomd):
            raise UserError(_('Only an HR Manager, POMD Officer, or authorized delegate can issue the Certificate of Release.'))
        for rec in self:
            if rec.state != 'settled':
                raise UserError(_('Settlement must be confirmed before issuing the certificate.'))
            if rec.settlement_id and rec.settlement_id.state == 'liability_due':
                s = rec.settlement_id
                raise UserError(_(
                    'Cannot issue Certificate of Release: Employee owes %s ETB (Notice Period Liability / Staff Revolving Receivable) to the Bank.\n\n'
                    'Please collect payment from the employee and click "Confirm Employee Liability Paid" first.'
                ) % ('{:,.2f}'.format(s.employee_liability_remaining or abs(s.net_payment or 0.0))))
            if rec.settlement_id and rec.settlement_id.state != 'paid' and not rec.has_no_payment_configured:
                raise UserError(_(
                    'Cannot issue Certificate of Release: The final settlement payment must be completed first.'
                ))
            if rec.is_certificate_blocked_by_debt:
                s = rec.settlement_id
                remaining_amt = (s.journal_unpaid_od or 0.0) if (s.journal_unpaid_od or 0.0) >= 0.01 else abs(s.net_payment or 0.0)
                raise UserError(_(
                    'Cannot issue Certificate of Release: Outstanding OD / settlement debt is not fully covered.\n\n'
                    '• Initial OD Loan Balance: %s ETB\n'
                    '• Posted via Settlement Journal: %s ETB\n'
                    '• Remaining Unpaid Amount (Left): %s ETB\n\n'
                    'Please cover the remaining balance in CBS and click "Verify Remaining OD in CBS" first.'
                ) % (
                    '{:,.2f}'.format(s.journal_initial_od or 0.0),
                    '{:,.2f}'.format(s.journal_posted_od or 0.0),
                    '{:,.2f}'.format(remaining_amt),
                ))
            rejected = rec.clearance_line_ids.filtered(
                lambda l: l.is_mandatory and l.state == 'rejected')
            if rejected:
                units = ', '.join(rejected.mapped('work_unit_id.name'))
                raise UserError(_(
                    'Cannot close case. The following mandatory clearance lines '
                    'are still rejected and must be resolved first:\n• %s') % units)
            rec.state = 'completed'
            rec._trigger_access_revocation()
        return self.env.ref(
            'hr_resignation.action_report_certificate_of_release').report_action(self)

    def action_download_certificate(self):
        """Download certificate for a completed resignation - strictly for POMD Officers, HR Managers, or Admins."""
        self.ensure_one()
        self._check_hr_letter_print_access()
        self._check_certificate_printable()
        return self.env.ref('hr_resignation.action_report_certificate_of_release').report_action(self)

    def action_print_acceptance_letter(self):
        """Print / Download Resignation Acceptance Letter - for HR, POMD Officers, or authorized delegates after approval."""
        self.ensure_one()
        self._check_hr_letter_print_access()
        if self.initiated_by == 'company':
            raise UserError(_('Resignation Acceptance Letter is not applicable for Company-initiated separations.'))
        if self.state in ('draft', 'submitted', 'returned', 'revoked'):
            raise UserError(_('The Resignation Acceptance Letter is only available after the resignation is approved.'))
        if self.notice_period_accepted == 'no':
            raise UserError(_('Resignation Acceptance Letter is not applicable when Notice Period is No. Please print the Notification of Termination instead.'))
        return self.env.ref('hr_resignation.action_report_resignation_acceptance').report_action(self)

    def action_print_termination_notification(self):
        """Print / Download Notification of Termination - only when Notice Period is No."""
        self.ensure_one()
        self._check_hr_letter_print_access()
        if self.initiated_by == 'company':
            raise UserError(_('Notification of Termination is not applicable for Company-initiated separations.'))
        if self.state in ('draft', 'submitted', 'returned', 'revoked'):
            raise UserError(_('The Notification of Termination is only available after the resignation is approved.'))
        if self.notice_period_accepted != 'no':
            raise UserError(_('Notification of Termination is only available for employees with Notice Period set to No.'))
        return self.env.ref('hr_resignation.action_report_notification_of_termination').report_action(self)

    def action_approve(self):
        """Unified approval dispatcher compatible with Delegated Approvals hub."""
        for rec in self:
            if rec.state == 'submitted':
                rec.action_hr_approve()
            elif rec.state == 'approved':
                rec.action_complete_handover()
            elif rec.state == 'handover_completed':
                rec.action_set_release_date()

    def action_reject(self):
        """Unified rejection dispatcher compatible with Delegated Approvals hub."""
        for rec in self:
            if rec.state == 'submitted':
                return rec.action_hr_return()

    def _sync_version_approved_resignation_flag(self, is_approved):
        """Sync hr.version.has_approved_resignation on the employee's contract version."""
        approved_states = (
            'approved',
            'release_date_set',
            'handover_done',
            'exit_interviewed',
            'clearance_in_progress',
            'cleared',
            'settled',
            'completed',
        )
        for rec in self:
            emp = rec.employee_id.sudo() if rec.employee_id else False
            target_ver = rec._resolve_version_sudo(emp)
            if not target_ver or 'has_approved_resignation' not in target_ver._fields:
                continue
            value = bool(is_approved)
            if not value and emp:
                other_approved = self.env['hr.resignation'].sudo().search_count([
                    ('id', '!=', rec.id),
                    ('employee_id', '=', emp.id),
                    ('state', 'in', approved_states),
                ])
                if other_approved:
                    value = True
            target_ver.sudo().write({'has_approved_resignation': value})

    def _deactivate_employee_versions(self, emp, end_date=None):
        """Close running hr.version contracts for a separated employee (and archive
        extra versions when allowed by core hr.version rules).
        """
        if not emp or 'hr.version' not in self.env:
            return
        emp = emp.with_context(active_test=False).sudo()
        Version = self.env['hr.version'].with_context(active_test=False).sudo()
        versions = Version.search([
            ('employee_id', '=', emp.id),
            ('active', '=', True),
            ('state', 'not in', ('close', 'cancel')),
        ])
        today = fields.Date.today()
        for ver in versions:
            if ver.state not in ('close', 'cancel'):
                close_vals = {'state': 'close'}
                if not ver.contract_date_end:
                    target_end = end_date or today
                    if ver.contract_date_start and target_end < ver.contract_date_start:
                        target_end = ver.contract_date_start
                    close_vals['contract_date_end'] = target_end
                try:
                    ver.write(close_vals)
                except Exception as e:
                    _logger.warning("Failed to set state='close' on hr.version %s: %s", ver.id, e)
            # Core Odoo 19 hr.version forbids archiving the last active version of an employee.
            # Only archive when another version remains on the employee.
            if ver.active and len(emp.with_context(active_test=False).version_ids) > 1:
                try:
                    ver.write({'active': False})
                except Exception as e:
                    _logger.warning("Could not archive hr.version %s: %s", ver.id, e)

    def _trigger_access_revocation(self):
        for rec in self:
            emp = rec.employee_id.with_context(active_test=False).sudo()
            if emp:
                if emp.user_id and emp.user_id.sudo().active:
                    emp.user_id.sudo().write({'active': False})
                rec._deactivate_employee_versions(emp, end_date=rec.release_date)
                if emp.active:
                    emp.sudo().write({'active': False})

    def _show_success_message(self, message, sticky=False, next_action=None):
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Success'),
                'message': message,
                'type': 'success',
                'sticky': sticky,
                'next': next_action or {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            }
        }

    # ==================================================================
    # CLEARANCE HELPERS
    # ==================================================================

    def action_regenerate_clearance_lines(self):

        for rec in self:
            if rec.state in ('cleared', 'settled', 'completed'):
                raise UserError(_(
                    'Clearance lines cannot be regenerated after the case '
                    'has been cleared or closed.'))
            rec._create_clearance_lines()
        return self._show_success_message(_('Clearance lines have been recreated from the current template.'))

    def _create_clearance_lines(self):

        self.ensure_one()
        self.env['hr.resignation.clearance'].sudo().search(
            [('resignation_id', '=', self.id)]
        ).unlink()

        templates = self.env['hr.resignation.clearance.template'].sudo().search(
            [('active', '=', True)], order='sequence asc')

        if not templates:
            raise UserError(_(
                'No active clearance work units found.\n'
                'Go to Configuration → Clearance Work Units and add at least one.'))

        ClearLine = self.env['hr.resignation.clearance'].sudo()
        ItemModel = self.env['hr.resignation.clearance.line.item'].sudo()
        created_lines = ClearLine

        for tmpl in templates.sorted(lambda t: t.sequence):
            line = ClearLine.create({
                'resignation_id': self.id,
                'template_id': tmpl.id,
                'sequence': tmpl.sequence,
                'work_unit_id': tmpl.work_unit_id.id,
                'responsible_user': tmpl.responsible_user.id,
                'is_mandatory':     tmpl.is_mandatory,
                'sdt_days':         tmpl.sdt_days,
                'pending_since':    fields.Datetime.now(),
                'state': 'pending',
                'notification_sent': False,
            })
            created_lines |= line

            for item in tmpl.checklist_item_ids.sorted('sequence'):
                ItemModel.create({
                    'clearance_line_id': line.id,
                    'sequence': item.sequence,
                    'name': item.name,
                    'is_mandatory': item.is_mandatory,
                    'note': item.note,
                })

        # Notify all lines immediately.
        for line in created_lines:
            line._notify_responsible_user()

        return created_lines

    def _get_certificate_data(self):
        self.ensure_one()
        self._check_hr_letter_print_access()
        self._check_certificate_printable()
        return self._prepare_certificate_base_data()

    def _prepare_certificate_base_data(self):
        self.ensure_one()
        self._check_hr_letter_print_access()
        emp = self.employee_id.sudo()

        # Gender and Honorifics logic
        gender = emp.gender if hasattr(emp, 'gender') else 'male'
        marital = emp.marital if hasattr(emp, 'marital') else 'single'

        if gender == 'female':
            pronoun_sub = 'she'
            pronoun_obj = 'her'
            pronoun_pos = 'her'
            prefix = 'W/rt' if marital in ('single', 'single') else 'W/y'
        else:
            pronoun_sub = 'he'
            pronoun_obj = 'him'
            pronoun_pos = 'his'
            prefix = 'Ato'

        name_full = f"{prefix} {emp.name}"

        # Salary to Words
        basic_salary = self.basic_salary or 0.0
        # If there's an amount_to_text on currency, we can try to use it
        try:
            currency = self.env.company.currency_id
            if currency:
                salary_words = currency.amount_to_text(basic_salary)
                # Odoo often appends currency name, let's just title case it
                salary_words = salary_words.title().replace('Dollars', '').replace('Birr', '').strip()
            else:
                salary_words = str(basic_salary)
        except Exception:
            salary_words = str(basic_salary)

        # Get Job History from Employee Master
        job_history = []
        job_history_items = []
        if hasattr(emp, 'job_history_ids') and emp.job_history_ids:
            histories = emp.job_history_ids.sudo().sorted(lambda h: h.job_history_start_date or fields.Date.context_today(self))
            for h in histories:
                job_name = h.job_id.name if h.job_id else h.position
                if not job_name:
                    continue

                d_start = h.job_history_start_date.strftime('%Y-%m-%d') if getattr(h, 'job_history_start_date', False) else ''
                d_end = h.job_history_end_date.strftime('%Y-%m-%d') if getattr(h, 'job_history_end_date', False) else 'To date.'

                if d_start:
                    job_history.append(f"{job_name} from {d_start} - {d_end}")
                    job_history_items.append({
                        'job_name': job_name,
                        'start_date': d_start,
                        'end_date': d_end
                    })

        # Fallback to hr.version if no history
        if not job_history:
            versions = self.env['hr.version'].with_context(active_test=False).sudo().search([
                ('employee_id', '=', emp.id),
                ('state', 'not in', ['draft', 'cancel'])
            ])
            # Sort in python since date_start might be a non-stored field
            versions = versions.sorted(lambda v: v.date_start or v.contract_date_start or fields.Date.context_today(self))

            for v in versions:
                job_name = v.job_id.name if v.job_id else v.job_title
                if not job_name:
                    continue

                d_start = v.date_start.strftime('%Y-%m-%d') if getattr(v, 'date_start', False) else (v.contract_date_start.strftime('%Y-%m-%d') if getattr(v, 'contract_date_start', False) else '')
                d_end = v.date_end.strftime('%Y-%m-%d') if getattr(v, 'date_end', False) else (v.contract_date_end.strftime('%Y-%m-%d') if getattr(v, 'contract_date_end', False) else 'To date.')

                if d_start:
                    job_history.append(f"{job_name} from {d_start} - {d_end}")
                    job_history_items.append({
                        'job_name': job_name,
                        'start_date': d_start,
                        'end_date': d_end
                    })

        if not job_history:
            # Absolute fallback
            j_name = emp.job_id.name or getattr(emp, 'job_title', 'Employee')
            d_start = self.joined_date.strftime('%Y-%m-%d') if self.joined_date else ''
            d_end = self.release_date.strftime('%Y-%m-%d') if self.release_date else (self.expected_last_day.strftime('%Y-%m-%d') if self.expected_last_day else 'To date.')
            job_history.append(f"{j_name} from {d_start} - {d_end}")
            job_history_items.append({
                'job_name': j_name,
                'start_date': d_start,
                'end_date': d_end
            })
        hire_date = self.joined_date.strftime('%Y-%m-%d') if self.joined_date else 'Unknown'
        release_date = self.release_date.strftime('%Y-%m-%d') if self.release_date else (self.expected_last_day.strftime('%Y-%m-%d') if self.expected_last_day else 'Unknown')

        # Company Logo (taking directly from resignation static)
        company_logo_uri = False
        img_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'static', 'src', 'img', 'bunna_cert_logo.jpeg')
        if not os.path.exists(img_path):
            img_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'static', 'src', 'img', 'bunna_logo.png')
        if not os.path.exists(img_path):
            img_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'static', 'description', 'photo_2026-10-19_15-50-44.jpg')
        if not os.path.exists(img_path):
            img_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), 'bunna_custom_web_page', 'static', 'src', 'img', 'bunna_logo.png')
        if os.path.exists(img_path):
            try:
                with open(img_path, 'rb') as f:
                    mime = 'image/jpeg' if img_path.lower().endswith(('.jpg', '.jpeg')) else 'image/png'
                    company_logo_uri = f"data:{mime};base64,{base64.b64encode(f.read()).decode('utf-8')}"
            except Exception:
                company_logo_uri = False

        if not company_logo_uri and emp.sudo().company_id.logo:
            from odoo.tools.image import image_data_uri
            company_logo_uri = image_data_uri(emp.sudo().company_id.logo)

        # Company and Signatory Details
        comp = (emp.sudo().company_id or self.env.company).sudo()
        signatory_name = (comp.signatory_employee_id.name if comp.signatory_employee_id else False) or comp.certificate_signatory_name or "Director, Human Resource Management"
        signatory_title = (comp.signatory_job_id.name if comp.signatory_job_id else False) or comp.certificate_signatory_title or "Human Resource Management Division"
        company_name = comp.name or "Bunna Bank S.C."

        # Determine signing mode (resignation override or company default)
        mode = self.certificate_signing_mode or (comp and comp.certificate_signing_mode) or 'digital'

        signature_uri = False
        stamp_uri = False

        if mode != 'manual':
            def _to_data_uri(raw_data):
                if not raw_data:
                    return False
                if isinstance(raw_data, str) and raw_data.startswith('data:image/'):
                    return raw_data
                try:
                    if isinstance(raw_data, str):
                        b_data = base64.b64decode(raw_data)
                    elif isinstance(raw_data, (bytes, bytearray)):
                        try:
                            b_data = base64.b64decode(raw_data)
                        except Exception:
                            b_data = bytes(raw_data)
                    else:
                        return False

                    if b_data.startswith(b'\x89PNG\r\n\x1a\n'):
                        mime = 'image/png'
                    elif b_data.startswith(b'\xff\xd8'):
                        mime = 'image/jpeg'
                    elif b_data.startswith(b'GIF8'):
                        mime = 'image/gif'
                    else:
                        return False
                    return f"data:{mime};base64,{base64.b64encode(b_data).decode('utf-8')}"
                except Exception:
                    return False

            if comp.certificate_signature:
                signature_uri = _to_data_uri(comp.certificate_signature)
            if comp.certificate_stamp:
                stamp_uri = _to_data_uri(comp.certificate_stamp)

        # Embed Barlow corporate fonts in base64
        module_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
        font_dir = os.path.join(module_dir, "static", "src", "fonts")
        medium_path = os.path.join(font_dir, "Barlow-Medium.ttf")
        reg_path = os.path.join(font_dir, "Barlow-Regular.ttf")
        bold_path = os.path.join(font_dir, "Barlow-Bold.ttf")

        if not os.path.exists(medium_path):
            medium_path = r"C:\Windows\Fonts\Barlow-Medium.ttf"
        if not os.path.exists(reg_path):
            reg_path = r"C:\Windows\Fonts\barlow.regular.ttf"
        if not os.path.exists(bold_path):
            bold_path = r"C:\Windows\Fonts\barlow.bold.ttf"

        medium_b64 = ""
        reg_b64 = ""
        bold_b64 = ""
        if os.path.exists(medium_path):
            try:
                with open(medium_path, "rb") as f:
                    medium_b64 = base64.b64encode(f.read()).decode("utf-8")
            except Exception:
                pass
        if os.path.exists(reg_path):
            try:
                with open(reg_path, "rb") as f:
                    reg_b64 = base64.b64encode(f.read()).decode("utf-8")
            except Exception:
                pass
        if os.path.exists(bold_path):
            try:
                with open(bold_path, "rb") as f:
                    bold_b64 = base64.b64encode(f.read()).decode("utf-8")
            except Exception:
                pass

        barlow_css = []
        if medium_b64:
            barlow_css.append(f"""
@font-face {{
    font-family: 'Barlow Medium';
    src: url('data:font/truetype;charset=utf-8;base64,{medium_b64}') format('truetype');
    font-weight: normal;
    font-style: normal;
}}
@font-face {{
    font-family: 'Barlow Medium';
    src: url('data:font/truetype;charset=utf-8;base64,{bold_b64 or medium_b64}') format('truetype');
    font-weight: bold;
    font-style: normal;
}}
""")
        if reg_b64:
            barlow_css.append(f"""
@font-face {{
    font-family: 'Barlow';
    src: url('data:font/truetype;charset=utf-8;base64,{reg_b64}') format('truetype');
    font-weight: normal;
    font-style: normal;
}}
""")
        if medium_b64:
            barlow_css.append(f"""
@font-face {{
    font-family: 'Barlow';
    src: url('data:font/truetype;charset=utf-8;base64,{medium_b64}') format('truetype');
    font-weight: 500;
    font-style: normal;
}}
""")
        if bold_b64:
            barlow_css.append(f"""
@font-face {{
    font-family: 'Barlow';
    src: url('data:font/truetype;charset=utf-8;base64,{bold_b64}') format('truetype');
    font-weight: bold;
    font-style: normal;
}}
""")
        barlow_css.append("""
body, div, p, span, strong, td, th, li, a, h1, h2, h3, h4, h5, h6, .page, .article {
    font-family: 'Barlow Medium', 'Barlow', Arial, sans-serif !important;
}
""")
        from markupsafe import Markup
        barlow_font_faces = Markup("".join(barlow_css))

        return {
            'prefix': prefix,
            'name_full': name_full,
            'pronoun_sub': pronoun_sub,
            'pronoun_obj': pronoun_obj,
            'pronoun_pos': pronoun_pos,
            'pronoun_sub_cap': pronoun_sub.capitalize(),
            'pronoun_obj_cap': pronoun_obj.capitalize(),
            'pronoun_pos_cap': pronoun_pos.capitalize(),
            'hire_date': hire_date,
            'release_date': release_date,
            'salary_words': salary_words,
            'job_history': job_history,
            'job_history_items': job_history_items,
            'company_logo': company_logo_uri,
            'signatory_name': signatory_name,
            'signatory_title': signatory_title,
            'company_name': company_name,
            'signature_uri': signature_uri,
            'stamp_uri': stamp_uri,
            'signing_mode': mode,
            'barlow_font_faces': barlow_font_faces,
        }

    def _apply_acceptance_signing_media(self, cert):
        """Override signing mode & signature/stamp URIs using acceptance-specific settings."""
        acc_mode = getattr(self, 'acceptance_signing_mode', 'digital') or 'digital'
        if not acc_mode:
            return
        cert['signing_mode'] = acc_mode
        comp = (self.employee_id.sudo().company_id or self.env.company).sudo()
        if acc_mode == 'manual':
            cert['signature_uri'] = False
            cert['stamp_uri'] = False
            return

        def _to_uri(raw):
            if not raw:
                return False
            if isinstance(raw, str) and raw.startswith('data:image/'):
                return raw
            try:
                b = base64.b64decode(raw) if isinstance(raw, str) else (bytes(raw) if isinstance(raw, (bytes, bytearray)) else None)
                if not b:
                    return False
                mime = 'image/png' if b[:8] == b'\x89PNG\r\n\x1a\n' else ('image/jpeg' if b[:2] == b'\xff\xd8' else False)
                if not mime:
                    return False
                return f"data:{mime};base64,{base64.b64encode(b).decode()}"
            except Exception:
                return False

        cert['signature_uri'] = _to_uri(comp.certificate_signature)
        cert['stamp_uri'] = _to_uri(comp.certificate_stamp)

    def _get_acceptance_data(self):
        """Prepare data dictionary specifically formatted for Bunna Bank Resignation Acceptance Letter."""
        self.ensure_one()
        self._check_hr_letter_print_access()
        if self.state in ('draft', 'submitted', 'returned', 'revoked'):
            raise UserError(_('The Resignation Acceptance Letter is only available after the resignation is approved.'))
        if not self.env.su and self.notice_period_accepted == 'no':
            raise UserError(_('Resignation Acceptance Letter is not applicable when Notice Period is No. Please print the Notification of Termination instead.'))
        cert = self._prepare_certificate_base_data()
        self._apply_acceptance_signing_media(cert)
        emp = self.employee_id.sudo()
        contract = self.contract_id.sudo() if getattr(self, 'contract_id', False) else False
        dept = self.department_id.sudo()
        coach = self.coach_id.sudo()

        # Format dates in Month DD, YYYY
        app_date = self.application_date.strftime('%B %d, %Y') if self.application_date else fields.Date.today().strftime('%B %d, %Y')
        joined = self.joined_date.strftime('%B %d, %Y') if self.joined_date else (contract.date_start.strftime('%B %d, %Y') if contract and contract.date_start else 'Unknown')
        eff_date = (self.release_date or self.expected_last_day or self.application_date or fields.Date.today()).strftime('%B %d, %Y')

        # Salutation name: prefix + first name (e.g. "Ato Natan" or "W/y Etsegenet")
        name_parts = (emp.name or '').strip().split()
        first_name = name_parts[0] if name_parts else ''
        salutation_name = f"{cert.get('prefix', 'Ato')} {first_name}".strip()

        # City / Location
        city = "Addis Ababa"
        if emp.address_id and emp.address_id.city and "brisbane" not in emp.address_id.city.lower():
            city = emp.address_id.city
        elif getattr(emp, 'work_location_id', False) and emp.work_location_id.name and "brisbane" not in emp.work_location_id.name.lower():
            city = emp.work_location_id.name
        else:
            city = "Addis Ababa"

        # CC distribution list matching Bunna Bank official format
        cc_list = [
            "Credit Relationship Management Directorate",
            "IT Security Management Directorate",
        ]
        if dept and dept.name:
            cc_list.append(dept.name)
        if coach and coach.name:
            coach_gender = getattr(coach, 'gender', 'male')
            coach_marital = getattr(coach, 'marital', 'single')
            c_prefix = ('W/rt' if coach_marital == 'single' else 'W/y') if coach_gender == 'female' else 'Ato'
            cc_list.append(f"{c_prefix} {coach.name}")

        # Reference number
        ref_no = self.name or f"{self.id}"
        if not ref_no.startswith("BB/") and not ref_no.startswith("Ref"):
            ref_no = f"BB/ POMD-PSR/{ref_no}"

        cert.update({
            'letter_date': fields.Date.today().strftime('%B %d, %Y'),
            'ref_no': ref_no,
            'salutation_name': salutation_name,
            'city': city,
            'application_date_str': app_date,
            'joined_date_str': joined,
            'effective_date_str': eff_date,
            'cc_list': cc_list,
        })
        return cert

    def _get_termination_notification_data(self):
        """Prepare data dictionary specifically formatted for Bunna Bank Notification of Termination Memo (Internal Memo)."""
        self.ensure_one()
        self._check_hr_letter_print_access()
        if self.state in ('draft', 'submitted', 'returned', 'revoked'):
            raise UserError(_('The Notification of Termination is only available after the resignation is approved.'))
        if not self.env.su and self.notice_period_accepted != 'no':
            raise UserError(_('Notification of Termination is only available for employees with Notice Period set to No.'))
        cert = self._prepare_certificate_base_data()
        self._apply_acceptance_signing_media(cert)
        emp = self.employee_id.sudo()
        contract = self.contract_id.sudo() if getattr(self, 'contract_id', False) else False
        dept = self.department_id.sudo()
        op_unit = self.operating_unit_id.sudo()
        coach = self.coach_id.sudo()
        sep_type = self.resignation_type_id.sudo()
        # Base64 logo for memo
        memo_logo_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'static', 'src', 'img', 'bunna_memo_logo.png')
        memo_logo_uri = False
        if os.path.exists(memo_logo_path):
            try:
                with open(memo_logo_path, 'rb') as lf:
                    memo_logo_uri = f"data:image/png;base64,{base64.b64encode(lf.read()).decode()}"
            except Exception:
                memo_logo_uri = False
        # Employee ID Number
        employee_id_no = emp.barcode or emp.identification_id or getattr(emp, 'employee_identification', '') or f"{emp.id}"
        # Workplace: Branch / Operating Unit / Department
        work_place = ""
        if getattr(emp, 'work_location_id', False) and emp.work_location_id.name:
            work_place = emp.work_location_id.name
        elif op_unit and op_unit.name:
            work_place = op_unit.name
        elif dept and dept.name:
            work_place = dept.name
        elif emp.department_id and emp.department_id.name:
            work_place = emp.department_id.name
        else:
            work_place = "Head Office"
        # Dates
        joined = self.joined_date.strftime('%B %d, %Y') if self.joined_date else (contract.date_start.strftime('%B %d, %Y') if contract and contract.date_start else 'Unknown')
        eff_date = (self.release_date or self.expected_last_day or self.application_date or fields.Date.today()).strftime('%B %d, %Y')
        # Reference number: matching e.g. BB/POMD-PSR/1014/2026 or rec.name
        ref_no = self.name or f"{self.id}"
        if not ref_no.startswith("BB/") and not ref_no.startswith("Ref"):
            ref_no = f"BB/POMD-PSR/{ref_no}"
        # To: Recipient
        to_recipient = "People Performance and Development Directorate"
        # CC distribution list matching Bunna Bank official format
        cc_list = [
            "Credit Relationship Management Directorate",
            "IT Security Management Directorate",
        ]
        if op_unit and op_unit.name:
            cc_list.append(op_unit.name)
        elif dept and dept.name and dept.name not in cc_list:
            cc_list.append(dept.name)
        if work_place and work_place not in cc_list and work_place != to_recipient:
            cc_list.append(work_place)
        if coach and coach.name:
            coach_gender = getattr(coach, 'gender', 'male')
            coach_marital = getattr(coach, 'marital', 'single')
            c_prefix = ('W/rt' if coach_marital == 'single' else 'W/y') if coach_gender == 'female' else 'Ato'
            cc_list.append(f"{c_prefix} {coach.name}")
        cert.update({
            'letter_date': fields.Date.today().strftime('%B %d, %Y'),
            'ref_no': ref_no,
            'to_recipient': to_recipient,
            'from_sender': 'People Operation Management Directorate',
            'cc_list': cc_list,
            'employee_id_no': employee_id_no,
            'work_place': work_place,
            'joined_date_str': joined,
            'effective_date_str': eff_date,
            'separation_reason': sep_type.name.lower() if sep_type else 'resignation',
            'memo_logo_uri': memo_logo_uri,
        })
        return cert

    def _check_and_advance_cleared(self):
        for rec in self:
            if rec.state not in ('clearance_in_progress', 'handover_completed'):
                continue
            mandatory = rec.clearance_line_ids.filtered('is_mandatory')
            if not mandatory:
                continue
            unresolved = mandatory.filtered(
                lambda l: l.state not in _CLEARANCE_DONE_STATES)
            if unresolved:
                return

            # If we just now advanced to cleared
            if rec.state != 'cleared':
                rec.state = 'cleared'

                # Notify POMD officers that clearance is done and settlement can begin
                pomd_group = self.env.ref('hr_resignation.group_pomd_officer', raise_if_not_found=False)
                if pomd_group:
                    pomd_partners = pomd_group.sudo().user_ids.mapped('partner_id').ids
                    if pomd_partners:
                        rec._send_notification(
                            partner_ids=pomd_partners,
                            subject=_('Clearance Completed: %s') % rec.employee_id.sudo().name,
                            body=_(
                                'All mandatory clearance tasks for %s have been completed. '
                                'The resignation is now in the "Cleared" state. '
                                'You may now proceed to process their Final Settlement.'
                            ) % (rec.employee_id.sudo().name),
                        )

    def _send_notification(self, partner_ids, subject, body):
        self.ensure_one()
        if not partner_ids:
            return
        from markupsafe import Markup
        # Use the current user's profile so it shows their Avatar and Name, not OdooBot
        author_id = self.env.user.partner_id.id
        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url')
        record_url = f"{base_url}/web#id={self.id}&model={self._name}&view_type=form"
        body_text = str(body) if body else ""
        body_formatted = Markup("<br/>").join(Markup.escape(line) for line in body_text.splitlines())
        discuss_body = Markup(f"<b>{Markup.escape(subject)}</b><br/><br/>{body_formatted}<br/><br/><a href='{record_url}'>Click here to view</a>")

        # Post the message as a Direct Message so it appears with the sender's Avatar
        author_user = self.env['res.users'].sudo().sudo().search([('partner_id', '=', author_id)], limit=1)
        if not author_user:
            author_user = self.env.user

        for partner_id in list(set(partner_ids)):
            try:
                if partner_id == author_id:
                    bot = self.env.ref('base.partner_root', raise_if_not_found=False)
                    sender_user = bot.user_ids[:1] if bot and bot.user_ids else author_user
                    channel = self.env['discuss.channel'].sudo().with_user(sender_user)._get_or_create_chat([partner_id])
                else:
                    channel = self.env['discuss.channel'].sudo().with_user(author_user)._get_or_create_chat([partner_id])
                if channel:
                    channel.sudo().with_context(mail_create_nosubscribe=True, mail_notify_force_send=False).message_post(
                        body=discuss_body,
                        message_type='comment',
                        subtype_xmlid='mail.mt_comment',
                        author_id=author_id,
                    )
            except Exception as e:
                import logging
                logging.getLogger(__name__).warning('Failed to send discuss message to %s: %s', partner_id, e)

    def action_hr_return(self):
        self._check_not_own_resignation('return your own resignation')
        return self._open_reject_wizard('return')

    def action_hr_revoke(self):
        self._check_not_own_resignation('revoke your own resignation')
        return self._open_reject_wizard('revoke')

    def _open_reject_wizard(self, reject_by):
        return {
            'type': 'ir.actions.act_window',
            'name': _('Rejection Reason'),
            'res_model': 'hr.resignation.reject.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_resignation_id': self.id,
                'default_reject_by': reject_by,
            },
        }

    @api.model
    def update_employee_status(self):
        """Daily scheduler to deactivate system user access, close/archive hr.version
        contracts, and archive employee records when release date arrives or passes,
        or if resignation is completed.
        """
        today = fields.Date.today()
        candidates = self.search([
            '|',
            ('state', '=', 'completed'),
            '&', '&',
            ('release_date', '!=', False),
            ('release_date', '<=', today),
            ('state', 'in', ('clearance_in_progress', 'cleared', 'settled', 'completed')),
        ])
        if not candidates:
            return True

        Version = self.env['hr.version'].with_context(active_test=False).sudo()
        emp_ids = [r.employee_id.id for r in candidates if r.employee_id]
        active_ver_emp_ids = set(Version.search([
            ('employee_id', 'in', emp_ids),
            ('active', '=', True),
            ('state', 'not in', ('close', 'cancel')),
        ]).mapped('employee_id').ids) if emp_ids else set()

        all_resignations = candidates.filtered(
            lambda r: r.employee_id and (
                r.employee_id.with_context(active_test=False).sudo().active
                or (r.employee_id.sudo().user_id and r.employee_id.sudo().user_id.sudo().active)
                or r.employee_id.id in active_ver_emp_ids
            )
        )
        for rec in all_resignations:
            rec._trigger_access_revocation()
            rec.message_post(body=_(
                "Employee system access revoked, contract version closed/archived, and employee record archived automatically on release date / completion (%s) by scheduler."
            ) % (rec.release_date or today))
        return True


class HrResignationExternalGuarantee(models.Model):
    _name = 'hr.resignation.external.guarantee'
    _description = 'Resignation External Guarantee'

    resignation_id = fields.Many2one('hr.resignation', string='Resignation', required=True, ondelete='cascade')
    organization_name = fields.Char(string='External Organization', required=True)
    guaranteed_person = fields.Char(string='Guaranteed Person', required=True)
    reference_no = fields.Char(string='Reference No.')
    amount = fields.Float(string='Amount')
    status = fields.Selection([
        ('active', 'Active'),
        ('released', 'Released'),
    ], string='Status', default='active', required=True)


class ReslLoanGuaranteeSync(models.Model):
    _inherit = 'resl.loan.guarantee'

    def _sync_guarantor_resignation_balances(self, guarantor_ids):
        """Re-sync transferred guarantee debt on open settlements whenever a guarantee is
        transferred, replaced, rejected, or removed in RESL."""
        if not guarantor_ids:
            return
        Settlement = self.env['hr.resignation.settlement'].sudo()
        open_settlements = Settlement.search([
            ('employee_id', 'in', list(set(guarantor_ids))),
            ('state', 'in', ('draft', 'waiting_audit', 'waiting_payment')),
        ])
        for s in open_settlements:
            try:
                old_amt = s.debt_guaranteed_loan or 0.0
                s._sync_guaranteed_loan_liability()
                s._compute_outstanding_debt()
                if s.state == 'draft' and s.is_processed and abs((s.debt_guaranteed_loan or 0.0) - old_amt) >= 0.01:
                    s.action_generate_lines()
                    s._sync_salary_summary_lines()
                    s._compute_total()
                if s.resignation_id:
                    s.resignation_id.sudo()._compute_rssa_info()
            except Exception as exc:
                _logger.warning("Failed to auto-sync guarantee debt on settlement %s: %s", s.id, exc)

    def _collect_related_guarantor_ids(self):
        emp_ids = set(self.mapped('guarantor_id').ids)
        for rec in self:
            if rec.replaces_id and rec.replaces_id.guarantor_id:
                emp_ids.add(rec.replaces_id.guarantor_id.id)
            if rec.loan_id:
                emp_ids.update(rec.loan_id.guarantor_line_ids.mapped('guarantor_id').ids)
        return list(emp_ids)

    def write(self, vals):
        watched = {'state', 'replaced_by_id', 'replaces_id', 'del_flag', 'active', 'guarantor_id'}
        emp_ids = self._collect_related_guarantor_ids() if watched.intersection(vals.keys()) else []
        res = super().write(vals)
        if emp_ids:
            self._sync_guarantor_resignation_balances(emp_ids + self._collect_related_guarantor_ids())
        return res

    def unlink(self):
        emp_ids = self._collect_related_guarantor_ids()
        res = super().unlink()
        if emp_ids:
            self._sync_guarantor_resignation_balances(emp_ids)
        return res
