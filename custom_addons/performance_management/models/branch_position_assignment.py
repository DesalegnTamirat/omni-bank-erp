# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class BranchPositionAssignment(models.Model):
    _name = 'branch.position.assignment'
    _description = 'Branch Position Assignment (Cashier / Accountant)'
    _order = 'fiscal_year_id desc, appraisal_period_id desc, operating_unit_id, employee_id'
    _inherit = ['mail.thread', 'mail.activity.mixin']

    name = fields.Char(string='Assignment Reference', compute='_compute_name', store=True)

    operating_unit_id = fields.Many2one(
        'operating.unit',
        string='Branch / Operating Unit',
        required=True,
        index=True,
        tracking=True,
        domain="[('work_unit_type', '=', 'branch')]",
        default=lambda self: self._default_operating_unit_id(),
    )
    employee_id = fields.Many2one(
        'hr.employee',
        string='Employee',
        required=True,
        index=True,
        tracking=True,
    )
    position = fields.Selection(
        [
            ('cashier', 'Cashier'),
            ('accountant', 'Accountant'),
        ],
        string='Assigned Position',
        required=True,
        index=True,
        tracking=True,
    )
    job_id = fields.Many2one(
        'hr.job',
        string='Job Position',
        compute='_compute_job_id',
        store=True,
        readonly=False,
        index=True,
        help="Linked standard job position corresponding to Cashier or Accountant for scorecard template matching.",
    )
    fiscal_year_id = fields.Many2one(
        'performance.fiscal.year',
        string='Fiscal Year',
        required=True,
        index=True,
        tracking=True,
        default=lambda self: self._default_fiscal_year_id(),
    )
    appraisal_period_id = fields.Many2one(
        'appraisal.period',
        string='Appraisal Period',
        required=True,
        index=True,
        tracking=True,
    )
    manager_id = fields.Many2one(
        'hr.employee',
        string='Manager',
        default=lambda self: self.env.user.employee_id,
        tracking=True,
        help="Branch Manager assigning this employee.",
    )
    state = fields.Selection(
        [
            ('draft', 'Draft'),
            ('confirmed', 'Confirmed'),
        ],
        string='Status',
        default='confirmed',
        index=True,
        tracking=True,
    )
    active = fields.Boolean(default=True)
    notes = fields.Text(string='Notes')

    _sql_constraints = [
        (
            'emp_period_unique',
            'unique(employee_id, fiscal_year_id, appraisal_period_id)',
            'An employee can only have one Branch Position Assignment per Fiscal Year and Appraisal Period.',
        ),
    ]

    def _default_operating_unit_id(self):
        user = self.env.user
        emp = user.employee_id
        if emp:
            for field_name in ('default_operating_unit_id', 'operating_unit_id'):
                ou = getattr(emp, field_name, None)
                if ou and getattr(ou, 'work_unit_type', None) == 'branch':
                    return ou.id
            if hasattr(emp, 'operating_unit_ids') and emp.operating_unit_ids:
                branch_ous = emp.operating_unit_ids.filtered(lambda u: getattr(u, 'work_unit_type', None) == 'branch')
                if branch_ous:
                    return branch_ous[0].id
        if hasattr(user, 'default_operating_unit_id') and user.default_operating_unit_id:
            if getattr(user.default_operating_unit_id, 'work_unit_type', None) == 'branch':
                return user.default_operating_unit_id.id
        # Fallback: search first active branch
        first_branch = self.env['operating.unit'].search([('work_unit_type', '=', 'branch')], limit=1)
        return first_branch.id if first_branch else False

    def _default_fiscal_year_id(self):
        today = fields.Date.context_today(self)
        fy = self.env['performance.fiscal.year'].search([
            ('active', '=', True),
            ('date_start', '<=', today),
            ('date_end', '>=', today),
        ], limit=1)
        if not fy:
            fy = self.env['performance.fiscal.year'].search([('active', '=', True)], order='date_start desc', limit=1)
        return fy.id if fy else False

    @api.onchange('fiscal_year_id')
    def _onchange_fiscal_year_id(self):
        if self.fiscal_year_id:
            periods = self.fiscal_year_id.line_ids.mapped('appraisal_period')
            if periods:
                if self.appraisal_period_id and self.appraisal_period_id not in periods:
                    self.appraisal_period_id = False
                return {'domain': {'appraisal_period_id': [('id', 'in', periods.ids)]}}
        return {'domain': {'appraisal_period_id': []}}

    @api.depends('employee_id', 'position', 'fiscal_year_id', 'appraisal_period_id')
    def _compute_name(self):
        pos_labels = dict(self._fields['position'].selection)
        for rec in self:
            emp_name = rec.employee_id.name or _('New Assignment')
            pos_label = pos_labels.get(rec.position, '')
            period_name = rec.appraisal_period_id.name or ''
            parts = [p for p in [emp_name, pos_label, period_name] if p]
            rec.name = ' - '.join(parts) if parts else _('New Assignment')

    @api.depends('position')
    def _compute_job_id(self):
        Job = self.env['hr.job'].sudo()
        for rec in self:
            if not rec.position:
                rec.job_id = False
                continue
            target_name = 'Cashier' if rec.position == 'cashier' else 'Accountant'
            job = Job.search([('name', '=ilike', target_name)], limit=1)
            if not job:
                job = Job.search([('name', 'ilike', target_name)], limit=1)
            if not job:
                job = Job.create({'name': target_name})
            rec.job_id = job.id

    @api.onchange('operating_unit_id')
    def _onchange_operating_unit_id(self):
        if self.operating_unit_id and self.employee_id:
            emp = self.employee_id
            emp_ou = (
                getattr(emp, 'default_operating_unit_id', None) or
                getattr(emp, 'operating_unit_id', None)
            )
            if emp_ou and emp_ou != self.operating_unit_id:
                self.employee_id = False
        if self.operating_unit_id:
            return {
                'domain': {
                    'employee_id': [
                        ('active', '=', True),
                        '|',
                        ('default_operating_unit_id', '=', self.operating_unit_id.id),
                        ('operating_unit_ids', 'in', [self.operating_unit_id.id]),
                    ]
                }
            }
        return {'domain': {'employee_id': [('active', '=', True)]}}

    @api.constrains('employee_id', 'operating_unit_id')
    def _check_manager_assignment_authority(self):
        """
        Enforce that managers can ONLY add/assign employees under them.
        Admins, HR Officers, and Planning Officers have global assignment authority.
        """
        user = self.env.user
        is_global_admin = (
            user.has_group('performance_management.group_performance_admin') or
            user.has_group('performance_management.group_performance_hr') or
            user.has_group('performance_management.group_performance_planning') or
            user._is_admin()
        )
        if is_global_admin:
            return

        user_emp = user.employee_id
        if not user_emp:
            raise ValidationError(
                _("You must have an associated HR Employee record to assign employees to branch positions.")
            )

        for rec in self:
            emp = rec.employee_id
            if not emp:
                continue

            # Check if employee reports directly to manager or is in manager's operating unit
            is_subordinate = (
                emp.parent_id == user_emp or
                emp.coach_id == user_emp or
                (hasattr(emp, 'planning_parent_id') and emp.planning_parent_id == user_emp)
            )

            is_unit_manager = (
                rec.operating_unit_id and
                hasattr(rec.operating_unit_id, 'manager_id') and
                rec.operating_unit_id.manager_id == user_emp
            )

            user_ous = set()
            if hasattr(user_emp, 'default_operating_unit_id') and user_emp.default_operating_unit_id:
                user_ous.add(user_emp.default_operating_unit_id.id)
            if hasattr(user_emp, 'operating_unit_ids') and user_emp.operating_unit_ids:
                user_ous.update(user_emp.operating_unit_ids.ids)

            emp_in_manager_ou = False
            if hasattr(emp, 'default_operating_unit_id') and emp.default_operating_unit_id.id in user_ous:
                emp_in_manager_ou = True
            elif hasattr(emp, 'operating_unit_ids') and any(ou_id in user_ous for ou_id in emp.operating_unit_ids.ids):
                emp_in_manager_ou = True

            if not (is_subordinate or is_unit_manager or emp_in_manager_ou):
                raise ValidationError(
                    _(
                        "Permission Denied: You can only assign branch positions to employees under your branch or direct supervision. "
                        "Employee '%s' does not report to you and does not belong to your operating unit."
                    ) % emp.name
                )

    def action_confirm(self):
        for rec in self:
            rec.state = 'confirmed'

    def action_draft(self):
        for rec in self:
            rec.state = 'draft'
