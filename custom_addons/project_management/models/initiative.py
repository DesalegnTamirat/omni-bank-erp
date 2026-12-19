# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError

class PmInitiative(models.Model):
    _name = 'pm.initiative'
    _description = 'Strategic Initiative'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'date_start desc, id desc'

    # Feedback Line 35: Initiative name
    name = fields.Char(string='Initiative Name', required=True, tracking=True)
    code = fields.Char(string='ID / Ref', readonly=True, copy=False, default=lambda self: _('New'), tracking=True)
    
    # Feedback Line 36: Strategic issues
    strategic_issue_id = fields.Many2one('pm.strategic.issue', string='Strategic Issues', tracking=True, index=True)

    # Feedback Line 37: Strategic objectives: list
    strategic_objective_ids = fields.Many2many(
        'pm.strategic.objective',
        'pm_strategic_objective_initiative_rel',
        'initiative_id',
        'objective_id',
        string='Strategic Objectives',
        tracking=True
    )

    # Feedback Line 38: Strategic sources :list
    strategic_source_ids = fields.Many2many(
        'pm.strategic.source',
        'pm_initiative_source_rel',
        'initiative_id',
        'source_id',
        string='Strategic Sources',
        tracking=True
    )

    # Feedback Line 39-40: Start date & End date
    date_start = fields.Date(string='Start Date', tracking=True)
    date_end = fields.Date(string='Target End Date', tracking=True)

    # Feedback Line 41: Description & Scope / Deliverables Notes
    description = fields.Html(string='Description', help='Context, scope, and objectives of this initiative.')
    in_scope = fields.Html(string='In Scope', help='Activities, systems, and deliverables explicitly within the scope of this initiative.')
    out_of_scope = fields.Html(string='Out of Scope', help='Items explicitly excluded from the scope of this initiative.')
    key_deliverables_note = fields.Html(string='Key Deliverables', help='High-level strategic deliverables note for this initiative.')
    active = fields.Boolean(string='Active', default=True)

    # Feedback Line 46: Make editable: status, health in each menu
    state = fields.Selection([
        ('draft', 'Draft / Proposed'),
        ('in_progress', 'Active / In Progress'),
        ('achieved', 'Achieved'),
        ('cancelled', 'Cancelled')
    ], string='Status', default='draft', tracking=True)

    health_state = fields.Selection([
        ('on_track', 'On Track'),
        ('at_risk', 'At Risk'),
        ('off_track', 'Off Track'),
        ('on_hold', 'On Hold'),
        ('done', 'Done')
    ], string='Health', default='on_track', tracking=True)

    # Feedback Line 42: Aligned Projects – list of projects – as is
    project_ids = fields.One2many('pm.project', 'initiative_id', string='Aligned Projects')
    project_count = fields.Integer(string='Total Projects', compute='_compute_project_stats', store=True)
    objective_weight = fields.Float(
        string='Weight in Objective (%)',
        default=0.0,
        tracking=True,
        help='Percentage contribution of this initiative to its aligned Strategic Objective (total across all initiatives in one Objective cannot exceed 100%).',
    )
    progress_rate = fields.Float(string='Progress (%)', compute='_compute_project_stats', store=True)
    expected_progress_rate = fields.Float(string='Expected Progress (%)', compute='_compute_expected_progress_rate', store=True)
    owner_id = fields.Many2one('res.users', string='Initiative Lead', default=lambda self: self.env.user, tracking=True)
    initiative_owner = fields.Selection(
        selection='_get_work_unit_selection',
        string='Initiative Owner',
        tracking=True,
        help='Work unit (Process Owner or Lead Office) owning this initiative.',
    )
    kpi_ids = fields.One2many('pm.initiative.kpi', 'initiative_id', string='KPIs')
    benefit_ids = fields.One2many('pm.initiative.benefit', 'initiative_id', string='Expected Benefits')

    @api.model
    def _get_work_unit_selection(self):
        return self.env['pm.project.risk']._get_work_unit_selection()

    @api.onchange('strategic_issue_id')
    def _onchange_strategic_issue_id(self):
        if self.strategic_issue_id:
            objs = self.env['pm.strategic.objective'].search([('strategic_issue_id', '=', self.strategic_issue_id.id)])
            if objs and not self.strategic_objective_ids:
                self.strategic_objective_ids = objs

    @api.onchange('strategic_objective_ids')
    def _onchange_strategic_objective_ids(self):
        if self.strategic_objective_ids:
            # Auto-infer strategic sources linked to the selected objectives
            sources = self.strategic_objective_ids.mapped('strategic_source_ids')
            if sources:
                self.strategic_source_ids = self.strategic_source_ids | sources
            # Auto-infer strategic issue if not set
            if not self.strategic_issue_id:
                issues = self.strategic_objective_ids.mapped('strategic_issue_id')
                if issues:
                    self.strategic_issue_id = issues[0]

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('code') or vals.get('code') == _('New'):
                vals['code'] = self.env['ir.sequence'].next_by_code('pm.initiative') or _('New')
        return super().create(vals_list)

    @api.constrains('date_start', 'date_end')
    def _check_initiative_dates(self):
        for rec in self:
            if rec.date_start and rec.date_end and rec.date_end < rec.date_start:
                raise ValidationError(_(
                    "Initiative '%s': End Date (%s) cannot be earlier than Start Date (%s)!"
                ) % (rec.name, rec.date_end, rec.date_start))

    @api.constrains('objective_weight', 'strategic_objective_ids', 'state')
    def _check_objective_weight(self):
        for rec in self:
            if rec.objective_weight < 0.0:
                raise ValidationError(_(
                    "Initiative '%s': Weight in Objective (%.2f%%) cannot be negative."
                ) % (rec.name, rec.objective_weight))
            if rec.state != 'cancelled':
                for obj in rec.strategic_objective_ids:
                    active_inits = obj.initiative_ids.filtered(lambda i: i.state != 'cancelled')
                    total_weight = sum(i.objective_weight for i in active_inits)
                    if round(total_weight, 2) > 100.0:
                        raise ValidationError(_(
                            "Initiative '%s': Total initiative weight under Strategic Objective '%s' is %.2f%%, which exceeds 100%%!"
                        ) % (rec.name, obj.name, total_weight))

    @api.depends('project_ids', 'project_ids.status', 'project_ids.progress_rate', 'project_ids.initiative_weight')
    def _compute_project_stats(self):
        for rec in self:
            rec.project_count = len(rec.project_ids)
            active_projects = rec.project_ids.filtered(lambda p: p.status not in ('cancelled',))
            if active_projects:
                total_weight = sum(p.initiative_weight for p in active_projects)
                if total_weight > 0.0:
                    weighted = sum(p.progress_rate * p.initiative_weight for p in active_projects) / 100.0
                    rec.progress_rate = min(100.0, weighted)
                else:
                    rec.progress_rate = sum(p.progress_rate for p in active_projects) / len(active_projects)
            else:
                rec.progress_rate = 0.0

    @api.depends('date_end', 'project_ids', 'project_ids.status', 'project_ids.expected_progress_rate', 'project_ids.initiative_weight')
    def _compute_expected_progress_rate(self):
        today = fields.Date.today()
        for rec in self:
            active_projects = rec.project_ids.filtered(lambda p: p.status not in ('cancelled',))
            if active_projects:
                total_weight = sum(p.initiative_weight for p in active_projects)
                if total_weight > 0.0:
                    weighted = sum(p.expected_progress_rate * p.initiative_weight for p in active_projects) / 100.0
                    rec.expected_progress_rate = min(100.0, weighted)
                else:
                    rec.expected_progress_rate = sum(p.expected_progress_rate for p in active_projects) / len(active_projects)
            elif rec.date_end and rec.date_end < today:
                rec.expected_progress_rate = 100.0
            else:
                rec.expected_progress_rate = 0.0

    def unlink(self):
        """Soft delete: archive instead of permanent deletion."""
        return self.write({'active': False})


class PmInitiativeKpi(models.Model):
    _name = 'pm.initiative.kpi'
    _description = 'Initiative KPI'
    _order = 'sequence, id asc'

    initiative_id = fields.Many2one('pm.initiative', string='Initiative', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(string='Sequence', default=10)
    name = fields.Char(string='KPI Name', required=True)
    target = fields.Char(string='Target')
    remark = fields.Text(string='Remark')


class PmInitiativeBenefit(models.Model):
    _name = 'pm.initiative.benefit'
    _description = 'Initiative Expected Benefit'
    _order = 'sequence, id asc'

    initiative_id = fields.Many2one('pm.initiative', string='Initiative', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(string='Sequence', default=10)
    name = fields.Char(string='Expected Benefit', required=True)
    benefit_type = fields.Selection([
        ('capability', 'Capability'),
        ('financial', 'Financial'),
        ('customer', 'Customer'),
    ], string='Type', default='capability', required=True)
    baseline = fields.Char(string='Baseline')
    target = fields.Char(string='Target')
    realization_date = fields.Date(string='Realization Date')
    remark = fields.Text(string='Remark')

