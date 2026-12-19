# -*- coding: utf-8 -*-

from odoo import api, fields, models
from odoo.exceptions import ValidationError


class PerformanceMeasure(models.Model):
    _name = 'performance.measure'
    _description = 'Performance Measure'
    _order = 'objective_id, name'

    name = fields.Char(
        required=True,
        string='Performance Measure'
    )

    perspective_id = fields.Many2one(
        'performance.perspective',
        related='objective_id.perspective_id',
        store=True,
        readonly=True,
        string='Perspective',
    )
    kpi = fields.Text(string='KPI')

    objective_id = fields.Many2one(
        'performance.objective',
        string='Strategic Objective',
        required=True,
        ondelete='cascade',
    )

    weight = fields.Float(
        string='Weight (%)',
        required=True,
        digits=(5, 2),
    )

    max_score = fields.Float(
        string='Max Score',
        digits=(5, 2),
        default=0.0,
        help='Optional maximum score for this measure. Leave 0 to default to Weight (%) in appraisals.',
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

    def _sync_open_draft_records(self):
        """Propagate measure/objective changes only to draft scorecards/appraisals in the current open fiscal year."""
        if not self:
            return
        open_fy_ids = self.env['performance.fiscal.year']._get_open_fiscal_year_ids()
        if not open_fy_ids:
            return

        measure_ids = self.ids
        for sc_model in ('corporate.scorecard.line', 't2.scorecard.line'):
            sc_lines = self.env[sc_model].sudo().search([
                ('measure_id', 'in', measure_ids),
                ('scorecard_id.fiscal_year_id', 'in', open_fy_ids),
                ('scorecard_id.state', '=', 'draft'),
            ])
            if sc_lines:
                sc_lines._compute_measure_snapshot()

        for app_line_model in ('corporate.appraisal.line', 't2.appraisal.line'):
            app_lines = self.env[app_line_model].sudo().search([
                ('measure_id', 'in', measure_ids),
                ('appraisal_id.fiscal_year_id', 'in', open_fy_ids),
                ('appraisal_id.state', '=', 'draft'),
            ])
            if app_lines:
                for line in app_lines:
                    m = line.measure_id.sudo()
                    obj = m.objective_id if m else False
                    line.write({
                        'objective_id': obj.id if obj else False,
                        'perspective_id': obj.perspective_id.id if obj and obj.perspective_id else False,
                        'planned_weight': m.weight or 0.0,
                    })
                app_lines._compute_measure_snapshot()
                app_lines._compute_weight()
                app_lines._compute_scores()
                parent_apps = app_lines.mapped('appraisal_id')
                if parent_apps:
                    parent_apps._compute_employee_score()
                    if hasattr(parent_apps, '_compute_average_score'):
                        parent_apps._compute_average_score()
                    parent_apps._compute_performance_rating()

        job_measures = self.env['performance.job.measure'].sudo().search([
            ('job_objective_id.parent_measure_id', 'in', measure_ids),
        ])
        if job_measures:
            job_measures._sync_open_draft_t3_records()

    def write(self, vals):
        res = super().write(vals)
        sync_fields = {'objective_id', 'perspective_id', 'weight', 'target_type', 'max_score'}
        if sync_fields & set(vals.keys()):
            self._sync_open_draft_records()
        return res

    def unlink(self):
        CorpLine = self.env['corporate.scorecard.line'].sudo()
        CorpAppLine = self.env['corporate.appraisal.line'].sudo()
        T2Line = self.env['t2.scorecard.line'].sudo()
        T2AppraisalLine = self.env['t2.appraisal.line'].sudo()
        TemplateLine = self.env['performance.job.template.line'].sudo()
        JobObj = self.env['performance.job.objective'].sudo()

        to_unlink = self.browse()
        for rec in self:
            is_used = (
                CorpLine.search_count([('measure_id', '=', rec.id)]) > 0
                or CorpAppLine.search_count([('measure_id', '=', rec.id)]) > 0
                or T2Line.search_count([('measure_id', '=', rec.id)]) > 0
                or T2AppraisalLine.search_count([('measure_id', '=', rec.id)]) > 0
                or TemplateLine.search_count([('parent_measure_id', '=', rec.id)]) > 0
                or JobObj.search_count([('parent_measure_id', '=', rec.id)]) > 0
            )
            if is_used:
                rec.write({'active': False})
            else:
                to_unlink |= rec
        if to_unlink:
            return super(PerformanceMeasure, to_unlink).unlink()
        return True