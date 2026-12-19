# -*- coding: utf-8 -*-
from odoo import api, fields, models
from odoo.exceptions import ValidationError


class PerformanceJobObjective(models.Model):
    _name = 'performance.job.objective'
    _description = 'Key Performance Indicator (Tier3 - Job Position)'
    _order = 'perspective_id, name'

    name = fields.Char(required=True, string='Key Performance Indicator')

    operating_unit_id = fields.Many2one('operating.unit', string='Work Unit', required=True)
    job_id = fields.Many2one('hr.job', string='Job Position', required=True)
    employee_id = fields.Many2one(
        'hr.employee',
        string='Employee Override',
        index=True,
        ondelete='cascade',
        help='If set, this KPI belongs to a specific Employee Scorecard Template rather than a shared position template.',
    )

    parent_measure_id = fields.Many2one(
        'performance.measure',
        string='KPI (from Work Unit)',
        domain="[('objective_id.employee_operating_unit_id', '=', operating_unit_id)]",
        required=True,
        ondelete='cascade',
        help="Select the specific KPI/Measure from this Work Unit's own "
             "Strategic Objective. The Objective and Perspective below are "
             "derived automatically from this choice.",
    )
    parent_objective_id = fields.Many2one(
        related='parent_measure_id.objective_id',
        store=True, readonly=True,
        string='Directorate Objective',
    )
    perspective_id = fields.Many2one(
        related='parent_measure_id.objective_id.perspective_id',
        store=True, readonly=True,
    )

    measure_ids = fields.One2many(
        'performance.job.measure', 'job_objective_id', string='Measurements',
    )
    measure_count = fields.Integer(compute='_compute_measure_count')
    total_weight = fields.Float(compute='_compute_total_weight', store=True)

    active = fields.Boolean(default=True)

    @api.depends('measure_ids')
    def _compute_measure_count(self):
        for rec in self:
            rec.measure_count = len(rec.measure_ids)

    @api.depends('measure_ids.weight')
    def _compute_total_weight(self):
        for rec in self:
            rec.total_weight = sum(rec.measure_ids.mapped('weight'))

    @api.constrains('measure_ids')
    def _check_has_measures(self):
        for rec in self:
            if not rec.measure_ids:
                raise ValidationError(
                    'This KPI must have at least one Measurement before it can be saved.'
                )

    def init(self):
        self.env.cr.execute(
            "ALTER TABLE performance_job_objective DROP CONSTRAINT IF EXISTS performance_job_objective_unique_kpi_per_job"
        )
        self.env.cr.execute(
            "ALTER TABLE performance_job_objective DROP CONSTRAINT IF EXISTS performance_job_objective__unique_kpi_per_job"
        )

    @api.constrains('operating_unit_id', 'job_id', 'employee_id', 'name')
    def _check_unique_kpi_per_job(self):
        for rec in self:
            if not rec.operating_unit_id or not rec.job_id or not rec.name:
                continue
            dup = self.search([
                ('id', '!=', rec.id),
                ('operating_unit_id', '=', rec.operating_unit_id.id),
                ('job_id', '=', rec.job_id.id),
                ('employee_id', '=', rec.employee_id.id if rec.employee_id else False),
                ('name', '=', rec.name),
            ], limit=1)
            if dup:
                scope = f"Employee '{rec.employee_id.name}'" if rec.employee_id else "this Job Position"
                raise ValidationError(
                    f"A KPI named '{rec.name}' already exists for {scope} in Work Unit '{rec.operating_unit_id.name}'."
                )

    def write(self, vals):
        res = super().write(vals)
        if {'parent_measure_id', 'parent_objective_id', 'perspective_id'} & set(vals.keys()):
            self.mapped('measure_ids')._sync_open_draft_t3_records()
        return res

    def unlink(self):
        T3Line = self.env['t3.scorecard.line'].sudo()
        T3AppLine = self.env['t3.appraisal.line'].sudo()
        to_unlink = self.browse()
        for rec in self:
            m_ids = rec.measure_ids.ids
            is_used = bool(m_ids and (
                T3Line.search_count([('job_measure_id', 'in', m_ids)]) > 0
                or T3AppLine.search_count([('job_measure_id', 'in', m_ids)]) > 0
            ))
            if is_used:
                rec.write({'active': False})
                rec.measure_ids.write({'active': False})
            else:
                to_unlink |= rec
        if to_unlink:
            return super(PerformanceJobObjective, to_unlink).unlink()
        return True


class PerformanceJobMeasure(models.Model):
    _name = 'performance.job.measure'
    _description = 'Measurement (Tier3 - Job Position)'
    _order = 'job_objective_id, name'

    name = fields.Char(required=True, string='Measurement')
    job_objective_id = fields.Many2one(
        'performance.job.objective', string='Key Performance Indicator',
        required=True, ondelete='cascade',
    )
    operating_unit_id = fields.Many2one(
        related='job_objective_id.operating_unit_id', store=True, readonly=True,
    )
    job_id = fields.Many2one(
        related='job_objective_id.job_id', store=True, readonly=True,
    )
    employee_id = fields.Many2one(
        related='job_objective_id.employee_id', store=True, readonly=True, index=True,
    )
    perspective_id = fields.Many2one(
        related='job_objective_id.perspective_id', store=True, readonly=True,
    )
    parent_objective_id = fields.Many2one(
        related='job_objective_id.parent_objective_id', store=True, readonly=True,
    )
    weight = fields.Float(string='Weight (%)', required=True, digits=(5, 2))
    max_score = fields.Float(
        string='Max Score',
        digits=(5, 2),
        default=0.0,
        help='Optional maximum score for this measurement. Leave 0 to inherit from Performance Objective Max Score or default to Weight (%).',
    )
    target_type = fields.Selection([
        ('number', 'Number'),
        ('percent', 'Percent'),
        ('expense', 'Expense'),
        ('hours', 'Hours'),
        ('days', 'Days'),
        ('text', 'Text'),
    ], string='Target Type', default='number', required=True)
    active = fields.Boolean(default=True)



    @api.onchange('job_objective_id')
    def _onchange_job_objective_id(self):
        if self.job_objective_id and self.job_objective_id.parent_measure_id:
            self.target_type = self.job_objective_id.parent_measure_id.target_type

    @api.constrains('weight')
    def _check_weight(self):
        for rec in self:
            if rec.weight <= 0 or rec.weight > 100:
                raise ValidationError('Weight must be greater than 0 and no more than 100.')

    @api.constrains('max_score')
    def _check_max_score(self):
        for rec in self:
            if rec.max_score and rec.max_score < 0:
                raise ValidationError('Max Score cannot be negative.')

    def _sync_open_draft_t3_records(self):
        """Propagate Tier 3 job measure changes only to open-FY draft Tier 3 scorecards and appraisals."""
        if not self:
            return
        open_fy_ids = self.env['performance.fiscal.year']._get_open_fiscal_year_ids()
        if not open_fy_ids:
            return

        jm_ids = self.ids
        sc_lines = self.env['t3.scorecard.line'].sudo().search([
            ('job_measure_id', 'in', jm_ids),
            ('scorecard_id.fiscal_year_id', 'in', open_fy_ids),
            ('scorecard_id.state', '=', 'draft'),
        ])
        if sc_lines:
            sc_lines._compute_measure_snapshot()

        app_lines = self.env['t3.appraisal.line'].sudo().search([
            ('job_measure_id', 'in', jm_ids),
            ('appraisal_id.fiscal_year_id', 'in', open_fy_ids),
            ('appraisal_id.state', '=', 'draft'),
        ])
        if app_lines:
            for line in app_lines:
                jm = line.job_measure_id.sudo()
                line.write({
                    'job_objective_id': jm.job_objective_id.id if jm.job_objective_id else False,
                    'parent_objective_id': jm.parent_objective_id.id if jm.parent_objective_id else False,
                    'perspective_id': jm.perspective_id.id if jm.perspective_id else False,
                    'planned_weight': jm.weight or 0.0,
                })
            app_lines._compute_measure_snapshot()
            app_lines._compute_weight()
            app_lines._compute_scores()
            parent_apps = app_lines.mapped('appraisal_id')
            if parent_apps:
                parent_apps._compute_employee_score()
                parent_apps._compute_average_score()
                parent_apps._compute_performance_rating()

    def write(self, vals):
        res = super().write(vals)
        sync_fields = {'job_objective_id', 'perspective_id', 'parent_objective_id', 'weight', 'target_type', 'max_score'}
        if sync_fields & set(vals.keys()):
            self._sync_open_draft_t3_records()
        return res

    def unlink(self):
        T3Line = self.env['t3.scorecard.line'].sudo()
        T3AppLine = self.env['t3.appraisal.line'].sudo()
        to_unlink = self.browse()
        for rec in self:
            is_used = (
                T3Line.search_count([('job_measure_id', '=', rec.id)]) > 0
                or T3AppLine.search_count([('job_measure_id', '=', rec.id)]) > 0
            )
            if is_used:
                rec.write({'active': False})
            else:
                to_unlink |= rec
        if to_unlink:
            return super(PerformanceJobMeasure, to_unlink).unlink()
        return True