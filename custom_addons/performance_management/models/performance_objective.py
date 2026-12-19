# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import ValidationError


class PerformanceObjective(models.Model):
    _name = 'performance.objective'
    _description = 'Strategic Objective (Cascaded)'
    _order = 'perspective_id, name'

    _DISTRICT_WORK_UNIT_TYPES = ('district_office', 'area_office', 'district', 'area')
    _BRANCH_WORK_UNIT_TYPES = ('branch', 'sub_branch', 'service_center')

    name = fields.Char(required=True, string='Strategic Objective')
    employee_id = fields.Many2one('hr.employee', string='Belongs To', required=True, default=lambda self: self.env.user.employee_id)
    perspective_id = fields.Many2one('performance.perspective', string='Perspective')

    coach_id = fields.Many2one(
        'hr.employee',
        string='Coach / Cascading Director',
        compute='_compute_coach_id',
        store=True,
        readonly=False,
    )

    employee_operating_unit_id = fields.Many2one(
        'operating.unit',
        compute='_compute_operating_units',
        store=True,
        string='Operating Unit (managed by Employee)',
        help='The Work Unit this Employee is the manager of, if any.',
    )
    coach_operating_unit_id = fields.Many2one(
        'operating.unit',
        compute='_compute_coach_operating_unit_id',
        store=True,
        readonly=False,
        string='Operating Unit (managed by Coach)',
        help='The Work Unit / Directorate this Objective cascades from.',
    )
    is_district_unit = fields.Boolean(
        string='Is District Unit',
        compute='_compute_is_district_unit',
    )
    measure_count = fields.Integer(
        compute='_compute_measure_count',
    )

    @api.depends('measure_ids')
    def _compute_measure_count(self):
        for rec in self:
            rec.measure_count = len(rec.measure_ids)

    def _get_employee_operating_unit(self, employee):
        """Resolve the primary operating unit for an employee (preferring the unit they manage)."""
        if not employee:
            return False
        OperatingUnit = self.env['operating.unit'].sudo()
        ou = OperatingUnit.search([('manager_id', '=', employee.id)], limit=1)
        if not ou and getattr(employee, 'default_operating_unit_id', None):
            ou = employee.default_operating_unit_id
        if not ou and getattr(employee, 'operating_unit_ids', None):
            ou = employee.operating_unit_ids[0]
        if not ou and getattr(employee, 'department_id', None) and getattr(employee.department_id, 'operating_unit_id', None):
            ou = employee.department_id.operating_unit_id
        return ou

    def _is_ou_district(self, ou):
        if not ou:
            return False
        w_type = getattr(ou, 'work_unit_type', '') or ''
        ou_name = (ou.name or '').lower()
        return (w_type in self._DISTRICT_WORK_UNIT_TYPES) or ('district' in ou_name) or ('area' in ou_name)

    @api.model
    def _register_hook(self):
        """Automatically recalculate and commit operating units for all objectives on registry load / upgrade."""
        super()._register_hook()
        try:
            objectives = self.sudo().search([])
            for obj in objectives:
                obj._compute_operating_units()
                obj._compute_coach_operating_unit_id()
                obj._compute_coach_id()
                self.env.cr.execute("""
                    UPDATE performance_objective
                    SET employee_operating_unit_id = %s,
                        coach_operating_unit_id = %s,
                        coach_id = %s
                    WHERE id = %s
                """, (
                    obj.employee_operating_unit_id.id or None,
                    obj.coach_operating_unit_id.id or None,
                    obj.coach_id.id or None,
                    obj.id
                ))
            self.env.invalidate_all()
        except Exception:
            pass

    @api.depends('employee_id')
    def _compute_operating_units(self):
        for rec in self:
            rec.employee_operating_unit_id = rec._get_employee_operating_unit(rec.employee_id)

    @api.depends('employee_operating_unit_id', 'employee_operating_unit_id.work_unit_type', 'employee_id')
    def _compute_is_district_unit(self):
        for rec in self:
            ou = rec.employee_operating_unit_id or rec._get_employee_operating_unit(rec.employee_id)
            rec.is_district_unit = rec._is_ou_district(ou)

    @api.depends(
        'employee_id',
        'employee_id.coach_id',
        'employee_operating_unit_id',
        'parent_objective_id',
        'parent_objective_id.employee_operating_unit_id',
        'parent_objective_id.employee_id',
    )
    def _compute_coach_operating_unit_id(self):
        for rec in self:
            emp = rec.employee_id
            emp_ou = rec.employee_operating_unit_id or rec._get_employee_operating_unit(emp)
            if rec._is_ou_district(emp_ou):
                if rec.parent_objective_id:
                    rec.coach_operating_unit_id = (
                        rec.parent_objective_id.employee_operating_unit_id
                        or rec._get_employee_operating_unit(rec.parent_objective_id.employee_id)
                    )
                elif not rec._origin and not rec.coach_operating_unit_id and emp and emp.coach_id:
                    rec.coach_operating_unit_id = rec._get_employee_operating_unit(emp.coach_id)
            else:
                coach = emp.coach_id if emp else False
                rec.coach_operating_unit_id = rec._get_employee_operating_unit(coach)

    @api.depends(
        'employee_id',
        'employee_id.coach_id',
        'employee_operating_unit_id',
        'coach_operating_unit_id',
        'coach_operating_unit_id.manager_id',
        'parent_objective_id',
        'parent_objective_id.employee_id',
    )
    def _compute_coach_id(self):
        for rec in self:
            emp = rec.employee_id
            emp_ou = rec.employee_operating_unit_id or rec._get_employee_operating_unit(emp)
            if rec._is_ou_district(emp_ou):
                if rec.coach_operating_unit_id:
                    if (
                        rec.parent_objective_id
                        and rec.parent_objective_id.employee_operating_unit_id == rec.coach_operating_unit_id
                        and rec.parent_objective_id.employee_id
                    ):
                        rec.coach_id = rec.parent_objective_id.employee_id
                    else:
                        rec.coach_id = rec.coach_operating_unit_id.manager_id or False
                elif rec.parent_objective_id:
                    rec.coach_id = rec.parent_objective_id.employee_id or False
                else:
                    rec.coach_id = False
            else:
                rec.coach_id = emp.coach_id if emp else False

    @api.onchange('coach_operating_unit_id')
    def _onchange_coach_operating_unit_id(self):
        emp_ou = self.employee_operating_unit_id or self._get_employee_operating_unit(self.employee_id)
        if not self._is_ou_district(emp_ou):
            return

        with self.env.protecting([self._fields['coach_operating_unit_id'], self._fields['coach_id']], self):
            if self.coach_operating_unit_id:
                expected_manager = self.coach_operating_unit_id.manager_id
                if expected_manager:
                    self.coach_id = expected_manager
                elif not (
                    self.coach_id
                    and self._get_employee_operating_unit(self.coach_id) == self.coach_operating_unit_id
                ):
                    self.coach_id = False

                if self.parent_objective_id:
                    parent_ou = (
                        self.parent_objective_id.employee_operating_unit_id
                        or self._get_employee_operating_unit(self.parent_objective_id.employee_id)
                    )
                    if parent_ou != self.coach_operating_unit_id:
                        self.parent_objective_id = False
            else:
                self.coach_id = False
                self.parent_objective_id = False

    @api.onchange('coach_id')
    def _onchange_coach_id(self):
        emp_ou = self.employee_operating_unit_id or self._get_employee_operating_unit(self.employee_id)
        if not self._is_ou_district(emp_ou):
            return

        with self.env.protecting([self._fields['coach_operating_unit_id'], self._fields['coach_id']], self):
            if self.coach_id:
                if self.coach_operating_unit_id and self.coach_operating_unit_id.manager_id == self.coach_id:
                    coach_ou = self.coach_operating_unit_id
                else:
                    coach_ou = self._get_employee_operating_unit(self.coach_id)
                    self.coach_operating_unit_id = coach_ou or False

                if self.parent_objective_id:
                    matches_coach = self.parent_objective_id.employee_id == self.coach_id
                    matches_ou = bool(coach_ou and self.parent_objective_id.employee_operating_unit_id == coach_ou)
                    if not (matches_coach or matches_ou):
                        self.parent_objective_id = False
            else:
                if self.coach_operating_unit_id and self.coach_operating_unit_id.manager_id:
                    self.coach_operating_unit_id = False
                    self.parent_objective_id = False

    @api.depends('employee_id', 'coach_id', 'coach_operating_unit_id', 'perspective_id', 'employee_operating_unit_id')
    def _compute_allowed_parent_objectives(self):
        Objective = self.env['performance.objective'].sudo()
        OperatingUnit = self.env['operating.unit'].sudo()

        for rec in self:
            emp = rec.employee_id
            if not emp:
                rec.allowed_parent_objective_ids = False
                continue

            ou = rec.employee_operating_unit_id or rec._get_employee_operating_unit(emp)
            is_district = rec._is_ou_district(ou)

            domain = [('active', '=', True)]

            if is_district:
                if rec.coach_operating_unit_id:
                    # Specific cascading directorate selected: filter strictly to its objectives!
                    domain.append(('employee_operating_unit_id', '=', rec.coach_operating_unit_id.id))
                elif rec.coach_id and rec.coach_id != emp.coach_id:
                    domain.append(('employee_id', '=', rec.coach_id.id))
                else:
                    directorates = getattr(ou, 'allowed_directorate_ids', None) if ou else False
                    if directorates:
                        directorate_managers = directorates.mapped('manager_id').filtered(lambda m: m.id)
                        allowed_emp_ids = set(directorate_managers.ids)
                        if emp.coach_id:
                            allowed_emp_ids.add(emp.coach_id.id)
                        domain.append('|')
                        domain.append(('employee_id', 'in', list(allowed_emp_ids)))
                        domain.append(('employee_operating_unit_id', 'in', directorates.ids))
                    else:
                        # District can cascade from any Directorate/Corporate objective (excluding branches & districts)
                        excluded_ous = OperatingUnit.search([
                            ('work_unit_type', 'in', list(self._DISTRICT_WORK_UNIT_TYPES) + list(self._BRANCH_WORK_UNIT_TYPES))
                        ])
                        if excluded_ous:
                            domain.append(('employee_operating_unit_id', 'not in', excluded_ous.ids))
            else:
                if emp.coach_id:
                    domain.append(('employee_id', '=', emp.coach_id.id))
                else:
                    rec.allowed_parent_objective_ids = False
                    continue

            if rec.perspective_id:
                domain.append(('perspective_id', '=', rec.perspective_id.id))

            if rec.id and isinstance(rec.id, int):
                domain.append(('id', '!=', rec.id))

            rec.allowed_parent_objective_ids = Objective.search(domain)

    allowed_parent_objective_ids = fields.Many2many(
        'performance.objective',
        compute='_compute_allowed_parent_objectives',
        string='Allowed Parent Objectives',
    )
    parent_objective_id = fields.Many2one(
        'performance.objective',
        string='Cascades From',
        domain="[('id', 'in', allowed_parent_objective_ids)]",
        help="Select the parent Strategic Objective this objective cascades from. "
             "For District Offices, objectives from configured Directorates are selectable.",
    )

    measure_ids = fields.One2many(
        'performance.measure',
        'objective_id',
        string='Measures',
    )
    total_weight = fields.Float(
        compute='_compute_total_weight',
        store=True,
        aggregator='sum',
    )
    unit_total_weight = fields.Float(
        compute='_compute_unit_total_weight',
    )
    _unique_employee_name = models.Constraint(
        'unique(employee_id, name)',
        'This employee already has an Objective with this exact name.',
    )

    @api.onchange('employee_id')
    def _onchange_employee_id(self):
        if self.employee_id:
            emp_ou = self._get_employee_operating_unit(self.employee_id)
            self.employee_operating_unit_id = emp_ou

            if not self.parent_objective_id:
                coach = self.employee_id.coach_id
                with self.env.protecting([self._fields['coach_operating_unit_id'], self._fields['coach_id']], self):
                    if coach:
                        coach_ou = self._get_employee_operating_unit(coach)
                        self.coach_operating_unit_id = coach_ou
                        if self._is_ou_district(emp_ou) and coach_ou and coach_ou.manager_id:
                            self.coach_id = coach_ou.manager_id
                        else:
                            self.coach_id = coach
                    else:
                        self.coach_id = False
                        self.coach_operating_unit_id = False

    @api.constrains('employee_id')
    def _check_employee_is_operating_unit_manager(self):
        OperatingUnit = self.env['operating.unit'].sudo()
        for rec in self:
            if rec.employee_id:
                # Allow if employee is manager of an Operating Unit or top executive (no coach)
                is_manager = bool(OperatingUnit.search([('manager_id', '=', rec.employee_id.id)], limit=1))
                is_ceo = not bool(rec.employee_id.coach_id)
                if not is_manager and not is_ceo:
                    raise ValidationError(
                        "Strategic Objectives (Tier 2) can only be created for Operating Unit Managers.\n\n"
                        f"Employee '{rec.employee_id.name}' is not currently assigned as a Manager of any Operating Unit. "
                        "Please assign this employee as an Operating Unit Manager in the Operating Unit configuration first, "
                        "or configure Tier 3 Job KPIs for regular non-manager employees."
                    )

    @api.constrains('measure_ids')
    def _check_has_measures(self):
        for rec in self:
            if not rec.measure_ids:
                raise ValidationError(
                    'This Objective must have at least one Measure before it can be saved.'
                )



    def _compute_unit_total_weight(self):
        for rec in self:
            if not rec.employee_operating_unit_id:
                rec.unit_total_weight = rec.total_weight
                continue
            siblings = self.search([
                ('employee_operating_unit_id', '=', rec.employee_operating_unit_id.id),
                ('active', '=', True),
            ])
            rec.unit_total_weight = sum(siblings.mapped('total_weight'))

    @api.depends('measure_ids.weight', 'measure_ids.active')
    def _compute_total_weight(self):
        for rec in self:
            active_measures = rec.measure_ids.filtered(lambda m: m.active)
            rec.total_weight = sum(active_measures.mapped('weight'))

    active = fields.Boolean(default=True)

    def write(self, vals):
        res = super().write(vals)
        if 'perspective_id' in vals:
            self.mapped('measure_ids')._sync_open_draft_records()
        return res

    def unlink(self):
        CorpLine = self.env['corporate.scorecard.line'].sudo()
        CorpAppLine = self.env['corporate.appraisal.line'].sudo()
        T2Line = self.env['t2.scorecard.line'].sudo()
        T2AppraisalLine = self.env['t2.appraisal.line'].sudo()
        TemplateLine = self.env['performance.job.template.line'].sudo()

        to_unlink = self.browse()
        for rec in self:
            measure_ids = rec.measure_ids.ids
            is_used = False
            if measure_ids:
                is_used = (
                    CorpLine.search_count([('measure_id', 'in', measure_ids)]) > 0
                    or CorpAppLine.search_count([('measure_id', 'in', measure_ids)]) > 0
                    or T2Line.search_count([('measure_id', 'in', measure_ids)]) > 0
                    or T2AppraisalLine.search_count([('measure_id', 'in', measure_ids)]) > 0
                    or TemplateLine.search_count([('parent_measure_id', 'in', measure_ids)]) > 0
                )
            if is_used:
                rec.write({'active': False})
                rec.measure_ids.write({'active': False})
            else:
                to_unlink |= rec
        if to_unlink:
            return super(PerformanceObjective, to_unlink).unlink()
        return True

    # @api.onchange('parent_measure_id')
    # def _onchange_parent_measure_id(self):
    #     if self.parent_measure_id:
    #         self.perspective_id = self.parent_measure_id.perspective_id

    # @api.constrains('employee_id', 'parent_measure_id')
    # def _check_parent_required(self):
    #     for rec in self:
    #         if rec.employee_id.coach_id and not rec.parent_measure_id:
    #             raise ValidationError(
    #                 'This employee has a Coach — you must select which of '
    #                 'the Coach\'s Measures this Objective cascades from.'
    #             )
    @api.onchange('parent_objective_id')
    def _onchange_parent_objective_id(self):
        if self.parent_objective_id:
            self.perspective_id = self.parent_objective_id.perspective_id
            emp_ou = self.employee_operating_unit_id or self._get_employee_operating_unit(self.employee_id)
            if self._is_ou_district(emp_ou):
                with self.env.protecting([self._fields['coach_operating_unit_id'], self._fields['coach_id']], self):
                    parent_ou = (
                        self.parent_objective_id.employee_operating_unit_id
                        or self._get_employee_operating_unit(self.parent_objective_id.employee_id)
                    )
                    self.coach_operating_unit_id = parent_ou or False
                    self.coach_id = self.parent_objective_id.employee_id or (parent_ou.manager_id if parent_ou else False)

    @api.constrains('employee_id', 'parent_objective_id')
    def _check_parent_required(self):
        for rec in self:
            if rec.employee_id.coach_id and not rec.parent_objective_id:
                raise ValidationError(
                    'This employee has a Coach, so you must select which of the '
                    "Coach's Objectives this Objective cascades from."
                )


class HrEmployee(models.Model):
    _inherit = 'hr.employee'

    def write(self, vals):
        res = super().write(vals)
        if any(f in vals for f in ('coach_id', 'department_id', 'default_operating_unit_id', 'operating_unit_ids')):
            for emp in self:
                objectives = self.env['performance.objective'].sudo().search([
                    '|',
                    ('employee_id', '=', emp.id),
                    ('coach_id', '=', emp.id),
                ])
                for obj in objectives:
                    obj._compute_operating_units()
                    obj._compute_coach_operating_unit_id()
                    obj._compute_coach_id()
                    self.env.cr.execute("""
                        UPDATE performance_objective
                        SET employee_operating_unit_id = %s,
                            coach_operating_unit_id = %s,
                            coach_id = %s
                        WHERE id = %s
                    """, (
                        obj.employee_operating_unit_id.id or None,
                        obj.coach_operating_unit_id.id or None,
                        obj.coach_id.id or None,
                        obj.id
                    ))
                self.env.invalidate_all()
        return res