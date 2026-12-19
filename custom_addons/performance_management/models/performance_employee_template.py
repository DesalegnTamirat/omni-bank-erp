# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError


class PerformanceEmployeeTemplate(models.Model):
    _name = 'performance.employee.template'
    _description = 'Employee-Level Scorecard Template'
    _order = 'operating_unit_id, job_id, employee_id'

    name = fields.Char(string='Template Name', compute='_compute_name', store=True)
    employee_id = fields.Many2one(
        'hr.employee',
        string='Employee',
        required=True,
        index=True,
        help='Specific employee who requires a custom Tier 3 scorecard out of 100% rather than the shared position scorecard.',
    )
    operating_unit_id = fields.Many2one(
        'operating.unit',
        string='Work Unit',
        required=True,
        index=True,
    )
    job_id = fields.Many2one(
        'hr.job',
        string='Job Position',
        required=True,
        index=True,
    )
    active = fields.Boolean(default=True)
    line_ids = fields.One2many(
        'performance.employee.template.line',
        'template_id',
        string='Scorecard Lines',
        copy=True,
    )
    total_weight = fields.Float(
        string='Total Weight (%)',
        compute='_compute_total_weight',
        store=True,
        digits=(5, 2),
    )
    weight_status = fields.Selection([
        ('complete', 'Complete (100%)'),
        ('incomplete', 'Incomplete (<100%)'),
        ('exceeded', 'Exceeded (>100%)'),
    ], string='Weight Status', compute='_compute_weight_status', store=True)
    line_count = fields.Integer(compute='_compute_line_count', string='KPI Count')
    perspective_summary = fields.Char(compute='_compute_perspective_summary', string='Perspectives')
    notes = fields.Text(string='Reason / Special Case Notes')

    @api.depends('employee_id', 'operating_unit_id', 'job_id')
    def _compute_name(self):
        for rec in self:
            emp_name = rec.employee_id.name if rec.employee_id else ''
            unit_name = rec.operating_unit_id.name if rec.operating_unit_id else ''
            job_name = rec.job_id.name if rec.job_id else ''
            details = ' - '.join([p for p in (unit_name, job_name) if p])
            if emp_name and details:
                rec.name = f"{emp_name} ({details})"
            elif emp_name:
                rec.name = emp_name
            else:
                rec.name = "New Employee Scorecard Template"

    @api.onchange('employee_id')
    def _onchange_employee_id(self):
        if not self.employee_id:
            return
        emp = self.employee_id.sudo()
        OperatingUnit = self.env['operating.unit'].sudo()
        ou = OperatingUnit.search([('manager_id', '=', emp.id)], limit=1)
        if not ou and getattr(emp, 'default_operating_unit_id', False):
            ou = emp.default_operating_unit_id
        if not ou and getattr(emp, 'operating_unit_ids', False):
            ou = emp.operating_unit_ids[:1]
        if not ou and emp.department_id and getattr(emp.department_id, 'operating_unit_id', False):
            ou = emp.department_id.operating_unit_id
        if ou:
            self.operating_unit_id = ou.id
        job = emp.job_id or (emp.job_position if hasattr(emp, 'job_position') else False)
        if job:
            self.job_id = job.id

    @api.constrains('employee_id', 'active')
    def _check_unique_active_employee(self):
        for rec in self.filtered('active'):
            dup = self.search([
                ('id', '!=', rec.id),
                ('employee_id', '=', rec.employee_id.id),
                ('active', '=', True),
            ], limit=1)
            if dup:
                raise ValidationError(
                    _("An active Employee Scorecard Template already exists for '%s' (%s). "
                      "Please update or archive it first.") % (rec.employee_id.name, dup.name)
                )

    @api.depends('line_ids.weight')
    def _compute_total_weight(self):
        for rec in self:
            rec.total_weight = sum(rec.line_ids.mapped('weight'))

    @api.depends('total_weight')
    def _compute_weight_status(self):
        for rec in self:
            tw = round(rec.total_weight, 2)
            if tw == 100.0:
                rec.weight_status = 'complete'
            elif tw > 100.0:
                rec.weight_status = 'exceeded'
            else:
                rec.weight_status = 'incomplete'

    @api.depends('line_ids')
    def _compute_line_count(self):
        for rec in self:
            rec.line_count = len(rec.line_ids)

    @api.depends('line_ids.perspective_id')
    def _compute_perspective_summary(self):
        for rec in self:
            names = [p.name for p in rec.line_ids.mapped('perspective_id') if p.name]
            rec.perspective_summary = ', '.join(dict.fromkeys(names)) if names else 'None'

    def _sync_to_job_measures(self):
        JobTemplate = self.env['performance.job.template']
        for template in self:
            if template.employee_id:
                JobTemplate._sync_single_template_to_job_measures(
                    template, employee_id=template.employee_id.id
                )

    def action_load_from_position_template(self):
        """Copy KPI lines from the matching active Position Scorecard Template as a starting point."""
        self.ensure_one()
        if not self.operating_unit_id or not self.job_id:
            raise UserError(_("Please select both Work Unit and Job Position before loading from a Position Template."))

        JobTemplate = self.env['performance.job.template'].sudo()
        pos_tpl = JobTemplate.search([
            ('active', '=', True),
            ('operating_unit_id', '=', self.operating_unit_id.id),
            ('job_id', '=', self.job_id.id),
        ], limit=1)
        if not pos_tpl and self.operating_unit_id.work_unit_type in ('branch', 'sub_branch', 'service_center'):
            pos_tpl = JobTemplate.search([
                ('active', '=', True),
                ('is_branch_unit', '=', True),
                ('job_id', '=', self.job_id.id),
            ], limit=1)
        if not pos_tpl:
            pos_tpl = JobTemplate.search([
                ('active', '=', True),
                ('is_district_area_unit', '=', True),
                ('job_id', '=', self.job_id.id),
            ], limit=1)
        if not pos_tpl or not pos_tpl.line_ids:
            raise UserError(_(
                "No matching active Position Scorecard Template found for Work Unit '%s' and Job Position '%s'."
            ) % (self.operating_unit_id.name, self.job_id.name))

        OU = self.env['performance.measure'].sudo()
        unit_measures = OU.search([('objective_id.employee_operating_unit_id', '=', self.operating_unit_id.id)])
        unit_measure_ids = set(unit_measures.ids)

        existing_names = {(l.name or '').strip().lower() for l in self.line_ids}
        lines_to_add = []
        for l in pos_tpl.line_ids:
            lname = (l.name or '').strip()
            if lname.lower() in existing_names:
                continue
            parent_m = l.parent_measure_id
            if parent_m.id not in unit_measure_ids:
                # Match same measure name inside this operating unit if cascaded from another branch
                matched_m = unit_measures.filtered(lambda m: (m.name or '').strip().lower() == (parent_m.name or '').strip().lower())[:1]
                parent_m = matched_m or parent_m
            lines_to_add.append((0, 0, {
                'sequence': l.sequence,
                'parent_measure_id': parent_m.id,
                'name': lname,
                'weight': l.weight,
                'max_score': l.max_score,
                'target_type': l.target_type,
            }))
        if not lines_to_add:
            raise UserError(_("All KPIs from the matching Position Scorecard Template are already present."))
        self.write({'line_ids': lines_to_add})

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._sync_to_job_measures()
        return records

    def write(self, vals):
        res = super().write(vals)
        self._sync_to_job_measures()
        return res

    def unlink(self):
        JobTemplate = self.env['performance.job.template']
        for template in self:
            if template.operating_unit_id and template.job_id and template.employee_id:
                JobTemplate._cleanup_measures_for_template(
                    template.operating_unit_id.id,
                    template.job_id.id,
                    employee_id=template.employee_id.id,
                )
        return super().unlink()


class PerformanceEmployeeTemplateLine(models.Model):
    _name = 'performance.employee.template.line'
    _description = 'Employee-Level Scorecard Template Line'
    _order = 'sequence, id'

    sequence = fields.Integer(default=10)
    template_id = fields.Many2one(
        'performance.employee.template',
        string='Employee Scorecard Template',
        required=True,
        ondelete='cascade',
        index=True,
    )
    employee_id = fields.Many2one(
        'hr.employee',
        related='template_id.employee_id',
        store=True,
        readonly=True,
    )
    operating_unit_id = fields.Many2one(
        'operating.unit',
        related='template_id.operating_unit_id',
        store=True,
        readonly=True,
    )
    job_id = fields.Many2one(
        'hr.job',
        related='template_id.job_id',
        store=True,
        readonly=True,
    )
    parent_measure_id = fields.Many2one(
        'performance.measure',
        string='Operating Unit Measure',
        required=True,
        domain="[('objective_id.employee_operating_unit_id', '=', operating_unit_id)]",
        help="Select the Operating Unit (Tier 2) Measure to cascade from. Perspective and Strategic Objective will automatically populate.",
    )
    parent_objective_id = fields.Many2one(
        'performance.objective',
        related='parent_measure_id.objective_id',
        store=True,
        readonly=True,
        string='Strategic Objective',
    )
    perspective_id = fields.Many2one(
        'performance.perspective',
        related='parent_measure_id.objective_id.perspective_id',
        store=True,
        readonly=True,
        string='Perspective',
    )
    perspective_name = fields.Char(
        related='perspective_id.name',
        store=True,
        readonly=True,
    )
    name = fields.Char(
        string='Employee Measure',
        required=True,
        help='The specific Tier 3 measurement for this employee scorecard.',
    )
    weight = fields.Float(
        string='Weight (%)',
        required=True,
        digits=(5, 2),
        default=0.0,
    )
    max_score = fields.Float(
        string='Max Score',
        digits=(5, 2),
        default=0.0,
        help='Optional maximum score for this measure. Leave 0 to inherit from Operating Unit Measure Max Score or default to Weight (%).',
    )
    target_type = fields.Selection([
        ('number', 'Number'),
        ('percent', 'Percent'),
        ('expense', 'Expense'),
        ('hours', 'Hours'),
        ('days', 'Days'),
        ('text', 'Text'),
    ], string='Target Type', default='percent', required=True)
    job_measure_id = fields.Many2one(
        'performance.job.measure',
        string='Linked Measure',
        ondelete='set null',
    )

    @api.onchange('parent_measure_id')
    def _onchange_parent_measure_id(self):
        if self.parent_measure_id:
            if not self.target_type or self.target_type == 'number':
                self.target_type = self.parent_measure_id.target_type or 'percent'

    @api.constrains('weight')
    def _check_weight(self):
        for rec in self:
            if rec.weight <= 0 or rec.weight > 100:
                raise ValidationError(_('Weight must be greater than 0 and no more than 100.'))
