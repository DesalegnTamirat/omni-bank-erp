# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from .t2_appraisal import detect_period_type
from .performance_notification_helper import send_performance_notification


class T2Scorecard(models.Model):
    _name = "t2.scorecard"
    _description = "Tier 2 Scorecard"
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _rec_name = "employee_id"
    _order = "employee_id"

    employee_id = fields.Many2one("hr.employee", string="Employee", default=lambda self: self.env.user.employee_id)
    manager_id = fields.Many2one("hr.employee", string="Manager")
    manager_job_id = fields.Many2one(
        'hr.job',
        string='Manager Job Position',
        related='manager_id.job_id',
        compute_sudo=True,
        store=True,
        readonly=True,
    )

    planning_name = fields.Char(
        string='Planning Name',
        compute='_compute_planning_name',
        store=True,
        readonly=True,
    )
    name = fields.Char(
        string='Scorecard Name',
        related='planning_name',
        readonly=True,
    )
    fiscal_year_id = fields.Many2one(
        'performance.fiscal.year',
        string='Fiscal Year',
        compute='_compute_fiscal_year_id',
        store=True,
        readonly=False,
    )
    fiscal_year_date_start = fields.Date(
        string='Fiscal Year Start Date',
        related='fiscal_year_id.date_start',
        readonly=True,
    )
    fiscal_year_date_end = fields.Date(
        string='Fiscal Year End Date',
        related='fiscal_year_id.date_end',
        readonly=True,
    )
    appraisal_period_id = fields.Many2one(
        'appraisal.period', string='Appraisal Period', readonly=True,
    )
    appraisal_period_name = fields.Char(
        related='appraisal_period_id.name', store=True, readonly=True,
    )
    appraisal_period_code = fields.Selection(
        selection=[
            ('Q1', 'Q1'),
            ('Q2', 'Q2'),
            ('H1', 'H1'),
            ('Q3', 'Q3'),
            ('Q4', 'Q4'),
            ('H2', 'H2'),
            ('ANNUAL', 'Annual'),
        ],
        string='Period Code',
        compute='_compute_appraisal_period_code',
        store=True,
        readonly=True,
    )

    company_id = fields.Many2one("res.company", readonly=True)

    job_id = fields.Many2one("hr.job", string="Job Position", readonly=True)

    start_date = fields.Date(
        string="Period Start Date",
        readonly=True,
    )
    end_date = fields.Date(
        string="Period End Date",
        readonly=True,
    )

    accept_by = fields.Date(
        string='Accept By',
        default=fields.Date.context_today,
        help='Date before which the employee should review and accept or reject the scorecard.',
    )
    accepted_by = fields.Many2one("hr.employee", string="Accepted By")

    employee_image_128 = fields.Image(
        string='Employee Photo',
        related='employee_id.image_128',
        compute_sudo=True,
        max_width=128,
        max_height=128,
        store=True,
    )

    line_ids = fields.One2many(
        "t2.scorecard.line",
        "scorecard_id",
        string="Score Card Plan Details",
    )

    total_weight = fields.Float(
        string="Total Weight (%)",
        digits=(16, 2),
        compute="_compute_total_weight",
        store=True,
    )

    state = fields.Selection([
        ("draft", "Draft"),
        ("notified", "Notified"),
        ("accepted", "Accepted"),
        ("auto_accepted", "Auto Accepted"),
        ("rejected", "Rejected"),
        ("appraisal_started", "Appraisal Started"),
    ], default="draft", tracking=True)
    rejection_reason = fields.Text(string="Rejection Reason", copy=False)
    manager_rejection_reply = fields.Text(string="Manager Rejection Response", copy=False, tracking=True)

    @api.constrains('employee_id', 'fiscal_year_id', 'appraisal_period_id')
    def _check_unique_scorecard(self):
        # 1. In-memory duplicate check within the current batch
        seen = set()
        for rec in self:
            if rec.employee_id and rec.fiscal_year_id and rec.appraisal_period_id:
                key = (rec.employee_id.id, rec.fiscal_year_id.id, rec.appraisal_period_id.id)
                if key in seen:
                    raise ValidationError(
                        f"Manager/Employee '{rec.employee_id.name}' has multiple Tier 2 Scorecards in this batch for "
                        f"Fiscal Year '{rec.fiscal_year_id.name}' and Period '{rec.appraisal_period_id.name}'."
                    )
                seen.add(key)

        if not self:
            return

        # 2. Single batch SQL query against existing records in the database
        emp_ids = self.mapped('employee_id').ids
        fy_ids = self.mapped('fiscal_year_id').ids
        period_ids = self.mapped('appraisal_period_id').ids
        self_ids = self.ids

        duplicates = self.sudo().search([
            ('id', 'not in', self_ids),
            ('employee_id', 'in', emp_ids),
            ('fiscal_year_id', 'in', fy_ids),
            ('appraisal_period_id', 'in', period_ids),
        ])
        if duplicates:
            dup_map = {
                (d.employee_id.id, d.fiscal_year_id.id, d.appraisal_period_id.id): d
                for d in duplicates
            }
            for rec in self:
                key = (rec.employee_id.id, rec.fiscal_year_id.id, rec.appraisal_period_id.id)
                if key in dup_map:
                    duplicate = dup_map[key]
                    state_label = dict(duplicate._fields['state'].selection).get(duplicate.state, duplicate.state)
                    raise ValidationError(
                        f"Manager/Employee '{rec.employee_id.name}' already has a Tier 2 Scorecard for "
                        f"Fiscal Year '{rec.fiscal_year_id.name}' and Period '{rec.appraisal_period_id.name}' "
                        f"(Status: {state_label}). Each employee can only have one Scorecard per appraisal period."
                    )
    department_id = fields.Many2one(
        "hr.department",
        compute='_compute_department_id',
        compute_sudo=True,
        string="Department",
    )

    operating_unit_id = fields.Many2one(
        "operating.unit",
        string="Operating Unit",
        compute="_compute_operating_unit_id",
        store=True,
        readonly=False,
        help="Set when the scorecard was generated. Does not change if the "
             "Employee is later reassigned.",
    )

    @api.depends('employee_id')
    def _compute_operating_unit_id(self):
        for rec in self:
            if rec.employee_id:
                obj = self.env['performance.objective'].search([('employee_id', '=', rec.employee_id.id)], limit=1)
                if obj and obj.employee_operating_unit_id:
                    rec.operating_unit_id = obj.employee_operating_unit_id
                elif hasattr(rec.employee_id, 'default_operating_unit_id') and rec.employee_id.default_operating_unit_id:
                    rec.operating_unit_id = rec.employee_id.default_operating_unit_id

    @api.depends('appraisal_period_id', 'start_date', 'end_date', 'planning_name')
    def _compute_fiscal_year_id(self):
        for rec in self:
            if not rec.fiscal_year_id:
                start = rec.start_date
                end = rec.end_date
                period = rec.appraisal_period_id

                fyl = False
                if period and start:
                    fyl = self.env['fiscal.year.line'].search([
                        ('appraisal_period', '=', period.id),
                        ('date_start', '<=', start),
                        ('date_end', '>=', end or start),
                    ], limit=1)
                    if not fyl:
                        fyl = self.env['fiscal.year.line'].search([
                            ('appraisal_period', '=', period.id),
                            ('date_start', '=', start),
                        ], limit=1)
                if not fyl and period:
                    fyl = self.env['fiscal.year.line'].search([
                        ('appraisal_period', '=', period.id),
                    ], limit=1)
                if not fyl and start:
                    fy = self.env['performance.fiscal.year'].search([
                        ('date_start', '<=', start),
                        ('date_end', '>=', end or start),
                    ], limit=1)
                    if fy:
                        rec.fiscal_year_id = fy.id
                        continue
                if not fyl and rec.planning_name:
                    for fy in self.env['performance.fiscal.year'].search([], limit=10):
                        if fy.name and fy.name in rec.planning_name:
                            rec.fiscal_year_id = fy.id
                            break
                if fyl:
                    rec.fiscal_year_id = fyl.year_id.id

    @api.depends('appraisal_period_id', 'appraisal_period_id.code', 'appraisal_period_id.name', 'start_date', 'end_date', 'fiscal_year_id')
    def _compute_appraisal_period_code(self):
        for rec in self:
            code = rec.appraisal_period_id.code if rec.appraisal_period_id and rec.appraisal_period_id.code else False
            if not code:
                code = detect_period_type(
                    period_rec=rec.appraisal_period_id,
                    start_date=rec.start_date,
                    end_date=rec.end_date,
                    fiscal_year=rec.fiscal_year_id,
                )
            rec.appraisal_period_code = code if code in ('Q1', 'Q2', 'H1', 'Q3', 'Q4', 'H2', 'ANNUAL') else 'H1'

    @api.onchange('fiscal_year_id', 'appraisal_period_id')
    def _onchange_fiscal_year_period(self):
            line = self.fiscal_year_id.line_ids.filtered(
                lambda l: l.appraisal_period == self.appraisal_period_id
            )[:1]
            if line:
                self.start_date = line.date_start
                self.end_date = line.date_end

    @api.constrains('accept_by')
    def _check_accept_by(self):
        today = fields.Date.context_today(self)
        for rec in self:
            if rec.accept_by and rec.accept_by < today:
                raise ValidationError("Acceptance deadline ('Accept By') cannot be earlier than the current date.")

    @api.constrains('total_weight', 'state')
    def _check_total_weight_on_state(self):
        for rec in self:
            if rec.state not in ('draft', 'rejected'):
                if round(rec.total_weight, 2) != 100.0:
                    state_lbl = dict(rec._fields['state'].selection).get(rec.state, rec.state)
                    raise ValidationError(
                        f"Tier 2 Scorecard '{rec.planning_name or rec.name or rec.display_name}' must have a Total Weight of exactly 100% "
                        f"(currently {round(rec.total_weight, 2)}%) when in '{state_lbl}' status."
                    )

    @api.onchange('accept_by')
    def _onchange_accept_by(self):
        if self.accept_by and self.accept_by < fields.Date.context_today(self):
            return {
                'warning': {
                    'title': 'Invalid Acceptance Deadline',
                    'message': "Acceptance deadline ('Accept By') cannot be earlier than the current date.",
                }
            }

    @api.depends('operating_unit_id', 'employee_id', 'fiscal_year_id', 'appraisal_period_id')
    def _compute_planning_name(self):
        for rec in self:
            unit = rec.operating_unit_id.name if rec.operating_unit_id else (rec.employee_id.name if rec.employee_id else '')
            fy = rec.fiscal_year_id.name if rec.fiscal_year_id else ''
            period = rec.appraisal_period_id.name if rec.appraisal_period_id else ''
            parts = [unit, 'Scorecard Plan', fy, period]
            rec.planning_name = ' '.join([p for p in parts if p]).strip() or 'Tier 2 Scorecard Plan'

    @api.onchange('employee_id', 'operating_unit_id')
    def _onchange_employee_id(self):
        if self.employee_id:
            self.job_id = self.employee_id.job_id
            self.company_id = self.employee_id.company_id
            ou = self.operating_unit_id or getattr(self.employee_id, 'default_operating_unit_id', False)
            branch_types = ('branch', 'sub_branch', 'service_center')
            if ou and getattr(ou, 'work_unit_type', False) in branch_types:
                self.manager_id = (
                    (ou.parent_unit.manager_id if ou.parent_unit and ou.parent_unit.manager_id else False)
                    or (self.employee_id.sudo().planning_parent_id if hasattr(self.employee_id.sudo(), 'planning_parent_id') and self.employee_id.sudo().planning_parent_id else False)
                    or (self.employee_id.parent_id if self.employee_id.parent_id else False)
                )
            else:
                self.manager_id = self.employee_id.coach_id or self.employee_id.parent_id or False


    def _compute_department_id(self):
        for rec in self:
            rec.department_id = rec.sudo().employee_id.department_id if rec.sudo().employee_id else False

    @api.depends("line_ids.weight")
    def _compute_total_weight(self):
        for rec in self:
            rec.total_weight = sum(rec.line_ids.mapped("weight"))

    is_current_employee = fields.Boolean(
        compute='_compute_current_user_roles',
        string='Is Current Employee',
    )
    is_current_manager = fields.Boolean(
        compute='_compute_current_user_roles',
        string='Is Current Manager',
    )
    is_planning_role = fields.Boolean(
        compute='_compute_current_user_roles',
        string='Is Planning Role',
    )
    is_hr_role = fields.Boolean(
        compute='_compute_current_user_roles',
        string='Is HR Role',
    )
    is_admin_role = fields.Boolean(
        compute='_compute_current_user_roles',
        string='Is Admin Role',
    )

    @api.depends_context('uid')
    def _compute_current_user_roles(self):
        user = self.env.user
        is_planning = user.has_group('performance_management.group_performance_planning') or user.has_group('base.group_system')
        is_hr = user.has_group('performance_management.group_performance_hr') or user.has_group('base.group_system')
        is_admin = user.has_group('performance_management.group_performance_admin') or user.has_group('base.group_system')
        user_emp_ids = user.sudo().employee_ids.ids

        for rec in self:
            rec.is_planning_role = is_planning
            rec.is_hr_role = is_hr
            rec.is_admin_role = is_admin

            emp_sudo = rec.sudo().employee_id
            mgr_sudo = rec.sudo().manager_id

            emp_user = emp_sudo.user_id.id if emp_sudo else False
            emp_id = emp_sudo.id if emp_sudo else False
            rec.is_current_employee = bool(
                (emp_user and emp_user == user.id) or
                (emp_id and emp_id in user_emp_ids)
            )

            mgr_user = mgr_sudo.user_id.id if mgr_sudo else False
            mgr_id = mgr_sudo.id if mgr_sudo else False
            coach_user = emp_sudo.coach_id.user_id.id if emp_sudo and emp_sudo.coach_id else False
            parent_user = emp_sudo.parent_id.user_id.id if emp_sudo and emp_sudo.parent_id else False

            planning_parent = getattr(emp_sudo, 'planning_parent_id', False)
            planning_parent_user = planning_parent.user_id.id if planning_parent else False
            planning_parent_id = planning_parent.id if planning_parent else False

            ou_sudo = rec.sudo().operating_unit_id
            parent_ou_mgr = ou_sudo.parent_unit.manager_id if ou_sudo and ou_sudo.parent_unit else False
            parent_ou_mgr_user = parent_ou_mgr.user_id.id if parent_ou_mgr else False
            parent_ou_mgr_id = parent_ou_mgr.id if parent_ou_mgr else False

            rec.is_current_manager = bool(
                (mgr_user and mgr_user == user.id) or
                (mgr_id and mgr_id in user_emp_ids) or
                (coach_user and coach_user == user.id) or
                (parent_user and parent_user == user.id) or
                (planning_parent_user and planning_parent_user == user.id) or
                (planning_parent_id and planning_parent_id in user_emp_ids) or
                (parent_ou_mgr_user and parent_ou_mgr_user == user.id) or
                (parent_ou_mgr_id and parent_ou_mgr_id in user_emp_ids)
            )

    def _validate_period_targets_for_notify(self):
        period_target_map = {
            'Q1': ('q1_target', 'Q1 Target'),
            'H1': ('h1_target', 'H1 Target'),
            'Q2': ('h1_target', 'H1 Target'),
            'Q3': ('q3_target', 'Q3 Target'),
            'H2': ('h2_target', 'H2 Target'),
            'Q4': ('h2_target', 'H2 Target'),
            'ANNUAL': ('annual_target', 'Annual Target'),
        }
        for rec in self:
            if not rec.line_ids:
                raise UserError(
                    f"Tier 2 Scorecard for '{rec.sudo().employee_id.name or 'Manager'}' cannot be notified "
                    f"because it has no scorecard lines."
                )
            code = rec.appraisal_period_code or detect_period_type(
                period_rec=rec.appraisal_period_id,
                start_date=rec.start_date,
                end_date=rec.end_date,
                fiscal_year=rec.fiscal_year_id,
            ) or 'H1'
            target_field, target_label = period_target_map.get(code, ('h1_target', 'H1 Target'))

            invalid_measures = []
            for line in rec.line_ids:
                target_val = getattr(line, target_field, 0.0) or 0.0
                measure_name = line.measure_id.name if line.measure_id else 'KPI Measure'
                if target_val == 0.0:
                    invalid_measures.append(f"{measure_name} (Current {target_label}: {target_val})")
                elif line.target_type == 'percent' and target_val < 0.0:
                    invalid_measures.append(f"{measure_name} (Percentage target cannot be negative: {target_val}%)")
                elif line.target_type == 'percent' and target_val > 100.0:
                    invalid_measures.append(f"{measure_name} (Percentage target cannot exceed 100%: {target_val}%)")

            if invalid_measures:
                period_name = rec.appraisal_period_id.name if rec.appraisal_period_id else code
                emp_name = rec.sudo().employee_id.name if rec.sudo().employee_id else (rec.operating_unit_id.name or 'Work Unit')
                raise UserError(
                    f"Scorecard for '{emp_name}' cannot be notified for appraisal period '{period_name}'. "
                    f"All scorecard lines must have a valid non-zero {target_label} set.\n\n"
                    f"Missing, zero, or invalid targets found for:\n- " + "\n- ".join(invalid_measures)
                )

    def action_notify(self):
        today = fields.Date.context_today(self)
        for rec in self:
            if round(rec.total_weight, 2) != 100.0:
                raise UserError(
                    f"Tier 2 Scorecard '{rec.planning_name or rec.name or rec.display_name}' cannot be notified "
                    f"because its Total Weight is {round(rec.total_weight, 2)}% (must be exactly 100%)."
                )
            if rec.state == 'rejected':
                if not rec.manager_rejection_reply or not rec.manager_rejection_reply.strip():
                    return {
                        'name': 'Reply to Employee Rejection Reason',
                        'type': 'ir.actions.act_window',
                        'res_model': 'performance.rejection.reply.wizard',
                        'view_mode': 'form',
                        'target': 'new',
                        'context': {
                            'default_res_model': rec._name,
                            'default_res_id': rec.id,
                            'default_action_type': 'notify',
                            'default_rejection_reason': rec.rejection_reason,
                        },
                    }
        for rec in self:
            if not (rec.is_current_manager or rec.is_planning_role or rec.is_hr_role or rec.is_admin_role or self.env.is_admin()):
                raise UserError('Only the Manager, Planning administrator, or HR administrator can notify the employee.')
            if not rec.accept_by:
                raise UserError(f"Please provide an 'Accept By' deadline before notifying the employee for scorecard '{rec.planning_name or rec.name or rec.display_name}'.")
            if rec.accept_by < today:
                raise UserError(f"The 'Accept By' deadline cannot be earlier than the current date ({today}) for scorecard '{rec.planning_name or rec.name or rec.display_name}'.")
        self._validate_period_targets_for_notify()
        for rec in self:
            rec.write({'state': 'notified'})
            emp = rec.employee_id
            emp_user = emp.user_id if emp else False
            emp_partner = emp_user.partner_id if emp_user else False
            partner_ids = [emp_partner.id] if emp_partner else []

            period_name = rec.appraisal_period_id.name if rec.appraisal_period_id else ''
            fy_name = rec.fiscal_year_id.name if rec.fiscal_year_id else ''
            accept_by_str = str(rec.accept_by) if rec.accept_by else 'N/A'
            manager_name = (rec.manager_id.name if rec.manager_id else (self.env.user.name or 'Manager / Planning'))
            emp_name = emp.name if emp else (rec.operating_unit_id.name or 'Work Unit Manager')
            doc_name = rec.planning_name or rec.name or f"Tier 2 Scorecard - {emp_name}"

            details = [
                ("Document Name", f"<strong>{doc_name}</strong>"),
                ("Work Unit / Employee", f"<strong>{emp_name}</strong>"),
                ("Operating Unit", rec.operating_unit_id.name if rec.operating_unit_id else "N/A"),
                ("Manager / Planning", manager_name),
                ("Appraisal Period", f"{period_name} ({fy_name})"),
                ("Accept By Deadline", f'<span style="color: #c53030; font-weight: bold;">{accept_by_str}</span>'),
                ("Total Weight", f"{rec.total_weight:.2f}%"),
                ("Manager Response to Rejection", f'<span style="color: #2b6cb0; font-weight: bold;">{rec.manager_rejection_reply}</span>'),
                ("Current Status", '<span style="background-color: #feebc8; color: #7b341e; padding: 2px 8px; border-radius: 4px; font-weight: bold; font-size: 11px;">NOTIFIED</span>'),
            ]

            send_performance_notification(
                record=rec,
                title="📋 Tier 2 Scorecard Notified for Review",
                badge_text="NOTIFIED",
                badge_bg="#c17540",
                border_color="#c17540",
                intro_text=f"Manager / Planning <strong>{manager_name}</strong> has notified the Tier 2 Scorecard for <strong>{emp_name}</strong> for period <strong>{period_name}</strong> ({fy_name}). Please review cascaded targets and accept or reject before the deadline.",
                details=details,
                action_btn_text="🎯 Review & Accept Tier 2 Scorecard",
                action_btn_color="#541718",
                footer_note=f"Notified to <b>{emp_name}</b> for review and acceptance before <b>{accept_by_str}</b>.",
                recipient_partner_ids=partner_ids,
                activity_user_id=emp_user.id if emp_user else False,
                activity_summary=f"Review Tier 2 Scorecard ({period_name}) - Deadline: {accept_by_str}",
                activity_deadline=rec.accept_by,
            )

    def action_accept(self):
        for rec in self:
            if not (rec.is_current_employee or self.env.is_admin()):
                raise UserError('Only the assigned employee can accept this Tier 2 Scorecard.')
            if round(rec.total_weight, 2) != 100.0:
                raise UserError(
                    f"Tier 2 Scorecard '{rec.planning_name or rec.name or rec.display_name}' cannot be accepted "
                    f"because its Total Weight is {round(rec.total_weight, 2)}% (must be exactly 100%)."
                )
            user_emp_id = self.env.user.sudo().employee_id.id or rec.sudo().employee_id.id
            rec.sudo().write({
                'state': 'accepted',
                'accepted_by': user_emp_id,
            })
            
            manager = (
                rec.manager_id
                or (rec.operating_unit_id.parent_unit.manager_id if rec.operating_unit_id and rec.operating_unit_id.parent_unit else False)
                or getattr(rec.employee_id, 'planning_parent_id', False)
                or rec.employee_id.parent_id
                or rec.employee_id.coach_id
            )
            mgr_user = manager.user_id if manager else False
            mgr_partner = mgr_user.partner_id if mgr_user else False
            partner_ids = [mgr_partner.id] if mgr_partner else []

            period_name = rec.appraisal_period_id.name if rec.appraisal_period_id else ''
            fy_name = rec.fiscal_year_id.name if rec.fiscal_year_id else ''
            emp_name = rec.employee_id.name if rec.employee_id else (rec.operating_unit_id.name or 'Work Unit Manager')
            manager_name = manager.name if manager else 'Manager / Planning'
            doc_name = rec.planning_name or rec.name or f"Tier 2 Scorecard - {emp_name}"

            try:
                rec.activity_feedback(['mail.mail_activity_data_todo'], feedback="Tier 2 Scorecard accepted by employee.")
            except Exception:
                pass

            details = [
                ("Document Name", f"<strong>{doc_name}</strong>"),
                ("Work Unit / Employee", f"<strong>{emp_name}</strong>"),
                ("Operating Unit", rec.operating_unit_id.name if rec.operating_unit_id else "N/A"),
                ("Appraisal Period", f"{period_name} ({fy_name})"),
                ("Total Weight", f"{rec.total_weight:.2f}%"),
                ("Accepted By", f"<strong>{rec.accepted_by.name or emp_name}</strong>"),
                ("Current Status", '<span style="background-color: #dcfce7; color: #166534; padding: 2px 8px; border-radius: 4px; font-weight: bold; font-size: 11px;">ACCEPTED</span>'),
            ]

            send_performance_notification(
                record=rec,
                title="✅ Tier 2 Scorecard Accepted",
                badge_text="ACCEPTED",
                badge_bg="#28a745",
                border_color="#28a745",
                intro_text=f"<strong>{emp_name}</strong> has reviewed and <strong>ACCEPTED</strong> the Tier 2 Scorecard for period <strong>{period_name}</strong> ({fy_name}).",
                details=details,
                action_btn_text="🎯 Open & Confirm Tier 2 Scorecard",
                action_btn_color="#166534",
                footer_note=f"Manager / Planning <b>{manager_name}</b>, please confirm this Tier 2 scorecard.",
                recipient_partner_ids=partner_ids,
                activity_user_id=mgr_user.id if mgr_user else False,
                activity_summary=f"Tier 2 Scorecard Accepted by {emp_name} - Action: Confirm",
            )

    def action_auto_accept(self):
        """Automatically accept scorecards whose deadline has passed without employee response."""
        for rec in self:
            if rec.state != 'notified':
                continue
            rec.sudo().write({
                'state': 'auto_accepted',
                'accepted_by': False,
            })
            try:
                rec.activity_feedback(['mail.mail_activity_data_todo'], feedback="Tier 2 Scorecard automatically accepted by system.")
            except Exception:
                pass

            period_name = rec.appraisal_period_id.name if rec.appraisal_period_id else ''
            fy_name = rec.fiscal_year_id.name if rec.fiscal_year_id else ''
            emp_name = rec.employee_id.name if rec.employee_id else (rec.operating_unit_id.name or 'Work Unit Manager')
            doc_name = rec.planning_name or rec.name or f"Tier 2 Scorecard - {emp_name}"
            deadline_str = str(rec.accept_by) if rec.accept_by else 'N/A'

            details = [
                ("Document Name", f"<strong>{doc_name}</strong>"),
                ("Work Unit / Employee", f"<strong>{emp_name}</strong>"),
                ("Operating Unit", rec.operating_unit_id.name if rec.operating_unit_id else "N/A"),
                ("Appraisal Period", f"{period_name} ({fy_name})"),
                ("Total Weight", f"{rec.total_weight:.2f}%"),
                ("Acceptance Deadline", deadline_str),
                ("Current Status", '<span style="background-color: #ede9fe; color: #5b21b6; padding: 2px 8px; border-radius: 4px; font-weight: bold; font-size: 11px;">AUTO-ACCEPTED</span>'),
            ]

            send_performance_notification(
                record=rec,
                title="⚡ Tier 2 Scorecard Automatically Accepted",
                badge_text="AUTO-ACCEPTED",
                badge_bg="#6d28d9",
                border_color="#6d28d9",
                intro_text=f"The Tier 2 Scorecard for <strong>{emp_name}</strong> ({period_name} {fy_name}) has been <strong>AUTOMATICALLY ACCEPTED</strong> by the system because the deadline (<strong>{deadline_str}</strong>) passed without employee review.",
                details=details,
                action_btn_text="🎯 View Auto-Accepted Scorecard",
                action_btn_color="#5b21b6",
                footer_note="Scorecard accepted automatically by system policy.",
            )

    def action_reject(self):
        for rec in self:
            if not (rec.is_current_employee or self.env.is_admin()):
                raise UserError('Only the assigned employee can reject this Tier 2 Scorecard.')
        return {
            'name': 'Reject Scorecard',
            'type': 'ir.actions.act_window',
            'res_model': 'performance.rejection.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_res_model': self._name,
                'default_res_id': self.id,
            },
        }

    def action_confirm(self):
        raise UserError('Confirm action is no longer required on scorecards. Once accepted by the employee, the scorecard targets are finalized and active for appraisal.')

    def action_reset_draft(self):
        for rec in self:
            if rec.state == 'rejected':
                if not rec.manager_rejection_reply or not rec.manager_rejection_reply.strip():
                    return {
                        'name': 'Reply to Employee Rejection Reason',
                        'type': 'ir.actions.act_window',
                        'res_model': 'performance.rejection.reply.wizard',
                        'view_mode': 'form',
                        'target': 'new',
                        'context': {
                            'default_res_model': rec._name,
                            'default_res_id': rec.id,
                            'default_action_type': 'reset_draft',
                            'default_rejection_reason': rec.rejection_reason,
                        },
                    }
        for rec in self:
            if rec.is_current_employee and not (rec.is_current_manager or rec.is_planning_role or rec.is_admin_role or self.env.is_admin()):
                raise UserError('Employees are not permitted to reset scorecards to draft.')
            if rec.state in ('accepted', 'auto_accepted'):
                if not (rec.is_planning_role or rec.is_admin_role or self.env.is_admin()):
                    raise UserError('Once accepted, only the Planning administrator can reset this Tier 2 Scorecard to draft.')
            elif not (rec.is_current_manager or rec.is_planning_role or rec.is_admin_role or self.env.is_admin()):
                raise UserError('Only the Manager or Planning administrator can reset this Tier 2 Scorecard to draft.')
            rec.write({'state': 'draft'})
            rec.message_post(body='Tier 2 Scorecard has been reset to draft.')

    def write(self, vals):
        user = self.env.user
        is_planning_or_admin = (
            user.has_group('performance_management.group_performance_planning')
            or user.has_group('performance_management.group_performance_admin')
            or self.env.is_admin()
        )
        for rec in self:
            if rec.state == 'rejected' and vals.get('state') in ('notified', 'draft'):
                reply = vals.get('manager_rejection_reply') or rec.manager_rejection_reply
                if not reply or not str(reply).strip():
                    raise UserError("You must provide a reply/response to the employee's rejection reason before re-notifying or resetting to draft.")
            if not self.env.su and ({'employee_id', 'manager_id'} & set(vals.keys())):
                if not is_planning_or_admin:
                    raise UserError('Only the Planning role or Administrator can change the Employee or Manager on a Tier 2 Scorecard.')
            if rec.is_current_employee and not (rec.is_current_manager or is_planning_or_admin):
                allowed_fields = {'state', 'accepted_by', 'rejection_reason', 'manager_rejection_reply'}
                if not set(vals.keys()).issubset(allowed_fields):
                    raise UserError('Employees are not permitted to edit scorecards.')
            if rec.state in ('accepted', 'auto_accepted', 'appraisal_started'):
                allowed_fields = {'state', 'accepted_by', 'rejection_reason', 'manager_rejection_reply'}
                if is_planning_or_admin:
                    allowed_fields |= {'employee_id', 'manager_id', 'job_id', 'operating_unit_id', 'fiscal_year_id', 'appraisal_period_id'}
                if not set(vals.keys()).issubset(allowed_fields):
                    raise UserError(
                        'This Tier 2 Scorecard is %s and can no longer be edited.'
                        % dict(rec._fields['state'].selection).get(rec.state, rec.state)
                    )
        res = super().write(vals)
        if 'employee_id' in vals:
            for rec in self:
                emp_sudo = rec.sudo().employee_id
                extra_vals = {'employee_image_128': emp_sudo.image_128 if emp_sudo else False}
                if 'job_id' not in vals and emp_sudo and emp_sudo.job_id:
                    extra_vals['job_id'] = emp_sudo.job_id.id
                super(T2Scorecard, rec.sudo()).write(extra_vals)
        return res

    def unlink(self):
        for rec in self:
            if rec.state in ('accepted', 'auto_accepted', 'appraisal_started'):
                raise UserError(
                    'This Tier 2 Scorecard is %s and cannot be deleted.'
                    % dict(rec._fields['state'].selection).get(rec.state, rec.state)
                )
        return super().unlink()

    def action_populate_lines(self):
        from collections import defaultdict
        for rec in self:
            if not (rec.is_current_manager or rec.is_planning_role or rec.is_admin_role or self.env.is_admin()):
                raise UserError('Employees are not permitted to populate scorecard lines.')
        Measure = self.env['performance.measure']
        Line = self.env['t2.scorecard.line']
        OperatingUnit = self.env['operating.unit'].sudo()
        Objective = self.env['performance.objective'].sudo()

        branch_types = ('branch', 'sub_branch', 'service_center')
        vals_list = []
        for scorecard in self:
            # 1. Direct match by employee
            measures = Measure.search([
                ('objective_id.employee_id', '=', scorecard.employee_id.id),
                ('objective_id.active', '=', True),
                ('active', '=', True),
            ])

            # 2. Direct match by operating unit
            if not measures and scorecard.operating_unit_id:
                measures = Measure.search([
                    ('objective_id.employee_operating_unit_id', '=', scorecard.operating_unit_id.id),
                    ('objective_id.active', '=', True),
                    ('active', '=', True),
                ])

            # 3. If no direct measures and this is a branch or district/area unit/manager, cascade from 100% template objectives
            if not measures:
                unit = scorecard.operating_unit_id
                is_branch = unit and hasattr(unit, 'work_unit_type') and unit.work_unit_type in branch_types
                if not is_branch and scorecard.employee_id:
                    emp_ou = scorecard.employee_id.default_operating_unit_id
                    if emp_ou and hasattr(emp_ou, 'work_unit_type') and emp_ou.work_unit_type in branch_types:
                        is_branch = True

                district_area_types = ('district_office', 'area_office', 'district', 'area')
                def _is_dist_area(u):
                    if not u:
                        return False
                    w = getattr(u, 'work_unit_type', '') or ''
                    if w in district_area_types:
                        return True
                    nm = (u.name or '').lower()
                    return 'district' in nm or 'area' in nm

                is_dist_area = _is_dist_area(unit)
                if not is_dist_area and scorecard.employee_id:
                    is_dist_area = _is_dist_area(scorecard.employee_id.default_operating_unit_id)

                if is_branch:
                    branch_ous = OperatingUnit.search([('work_unit_type', 'in', branch_types)])
                    branch_objs = Objective.search([
                        ('active', '=', True),
                        ('employee_operating_unit_id', 'in', branch_ous.ids),
                    ])
                    unit_map = defaultdict(lambda: self.env['performance.measure'])
                    for b_obj in branch_objs:
                        unit_map[b_obj.employee_operating_unit_id.id] |= b_obj.measure_ids.filtered(lambda m: m.active)
                    for b_ou_id, b_measures in unit_map.items():
                        if round(sum(b_measures.mapped('weight')), 2) == 100.0:
                            measures = b_measures
                            break
                elif is_dist_area:
                    dist_area_ous = OperatingUnit.search([]).filtered(lambda u: _is_dist_area(u))
                    dist_objs = Objective.search([
                        ('active', '=', True),
                        ('employee_operating_unit_id', 'in', dist_area_ous.ids),
                    ])
                    unit_map = defaultdict(lambda: self.env['performance.measure'])
                    for d_obj in dist_objs:
                        unit_map[d_obj.employee_operating_unit_id.id] |= d_obj.measure_ids.filtered(lambda m: m.active)
                    for d_ou_id, d_measures in unit_map.items():
                        if round(sum(d_measures.mapped('weight')), 2) == 100.0:
                            measures = d_measures
                            break

            existing_measure_ids = set(scorecard.line_ids.mapped('measure_id').ids)

            for measure in measures:
                if measure.id in existing_measure_ids:
                    continue
                vals_list.append({
                    'scorecard_id': scorecard.id,
                    'measure_id': measure.id,
                })

        if not vals_list:
            return Line.browse()

        new_lines = Line.create(vals_list)
        self._compute_total_weight()
        for scorecard in self:
            if round(scorecard.total_weight, 2) != 100.0:
                raise UserError(
                    f"Populated Tier 2 Scorecard lines for '{scorecard.planning_name or scorecard.employee_id.name}' "
                    f"total {round(scorecard.total_weight, 2)}% (must be exactly 100%). "
                    "Please adjust the Strategic Objectives and measures."
                )
        return new_lines


class T2ScorecardLine(models.Model):
    _name = "t2.scorecard.line"
    _description = "Tier 2 Scorecard Line"

    scorecard_id = fields.Many2one(
        "t2.scorecard",
        required=True,
        ondelete="cascade",
    )
    state = fields.Selection(
        related='scorecard_id.state',
        string='Status',
        readonly=True,
        store=True,
    )
    scorecard_employee_id = fields.Many2one(
        related='scorecard_id.employee_id',
        store=True, readonly=True,
    )
    period_name = fields.Char(
        related='scorecard_id.planning_name',
        store=True,
        readonly=True,
    )
    period_code = fields.Selection(
        selection=[
            ('Q1', 'Q1'),
            ('Q2', 'Q2'),
            ('H1', 'H1'),
            ('Q3', 'Q3'),
            ('Q4', 'Q4'),
            ('H2', 'H2'),
            ('ANNUAL', 'Annual'),
        ],
        string='Period Code',
        compute='_compute_period_code',
        store=True,
        readonly=True,
    )

    @api.depends('scorecard_id.appraisal_period_id', 'scorecard_id.appraisal_period_id.code', 'scorecard_id.appraisal_period_id.name', 'scorecard_id.planning_name', 'scorecard_id.start_date', 'scorecard_id.end_date', 'scorecard_id.fiscal_year_id')
    def _compute_period_code(self):
        for line in self:
            sc = line.scorecard_id
            period = sc.appraisal_period_id
            code = period.code if period and period.code else False
            if not code:
                code = detect_period_type(
                    period_rec=period,
                    start_date=sc.start_date,
                    end_date=sc.end_date,
                    fiscal_year=sc.fiscal_year_id,
                )
            line.period_code = code if code in ('Q1', 'Q2', 'H1', 'Q3', 'Q4', 'H2', 'ANNUAL') else 'H1'

    measure_id = fields.Many2one(
        'performance.measure',
        string='Performance Measure',
        required=True,
        ondelete='restrict',
        domain="['|', '|', ('objective_id.employee_id', '=', scorecard_employee_id), ('objective_id.employee_operating_unit_id.work_unit_type', 'in', ('branch', 'sub_branch', 'service_center')), ('objective_id.employee_operating_unit_id.work_unit_type', 'in', ('district_office', 'area_office'))]",
    )
    objective_id = fields.Many2one(
        'performance.objective',
        compute='_compute_measure_snapshot',
        store=True, readonly=True,
        string='Strategic Objective',
    )
    perspective_id = fields.Many2one(
        'performance.perspective',
        compute='_compute_measure_snapshot',
        store=True, readonly=True,
        string='Perspective',
    )
    perspective_name = fields.Char(
        related='perspective_id.name',
        store=True,
        readonly=True,
    )
    weight = fields.Float(
        compute='_compute_measure_snapshot',
        store=True, readonly=True, digits=(16, 2), string='Weight (%)',
    )
    target_type = fields.Selection([
        ('number', 'Number'),
        ('percent', 'Percent'),
        ('expense', 'Expense'),
        ('hours', 'Hours'),
        ('days', 'Days'),
        ('text', 'Text'),
    ], compute='_compute_measure_snapshot', store=True, readonly=True, string='Target Type')

    @api.depends('measure_id')
    def _compute_measure_snapshot(self):
        for line in self:
            m = line.measure_id.sudo()
            if m:
                line.objective_id = m.objective_id.id if m.objective_id else False
                line.perspective_id = m.objective_id.perspective_id.id if m.objective_id and m.objective_id.perspective_id else False
                line.weight = m.weight or 0.0
                line.target_type = m.target_type or 'number'
            else:
                line.objective_id = False
                line.perspective_id = False
                line.weight = 0.0
                line.target_type = False

    baseline = fields.Float(string='Baseline')
    q1_target = fields.Float(string='Q1 Target')
    h1_target = fields.Float(string='H1 Target')
    q3_target = fields.Float(string='Q3 Target')
    h2_target = fields.Float(string='H2 Target')
    annual_target = fields.Float(string='Annual Target')
    target_description = fields.Text(string='Target Description')

    def write(self, vals):
        allowed_target_fields = {
            'baseline', 'q1_target', 'h1_target', 'q3_target', 'h2_target',
            'annual_target', 'target_description', 'sequence'
        }
        if not self.env.su:
            for rec in self:
                sc = rec.scorecard_id
                if sc:
                    if sc.is_current_employee and not (sc.is_current_manager or sc.is_planning_role or sc.is_admin_role or self.env.is_admin()):
                        raise UserError('Employees are not permitted to edit scorecard lines.')
                    if sc.state != 'draft':
                        raise UserError('Scorecard lines and targets can only be edited when the Scorecard is in Draft state.')
                    disallowed = set(vals.keys()) - allowed_target_fields
                    if disallowed and not (sc.is_admin_role or self.env.is_admin()):
                        raise UserError(
                            f"Editing measurement definitions or weights is not allowed on scorecard lines. "
                            f"Only targets may be adjusted during draft."
                        )
        return super().write(vals)

    def unlink(self):
        for rec in self:
            sc = rec.scorecard_id
            if sc:
                if sc.is_current_employee and not (sc.is_current_manager or sc.is_planning_role or sc.is_admin_role or self.env.is_admin()):
                    raise UserError('Employees are not permitted to delete scorecard lines.')
                if sc.state != 'draft':
                    raise UserError('Scorecard lines can only be deleted when the Scorecard is in Draft state.')
                if not (sc.is_admin_role or self.env.is_admin()):
                    raise UserError('Manual deletion of scorecard lines is restricted. Scorecard lines are populated automatically from objectives/templates.')
        return super().unlink()
