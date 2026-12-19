# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError

class PmMilestone(models.Model):
    _name = 'pm.milestone'
    _description = 'Project Milestone'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'sequence, date_deadline asc, id desc'

    name = fields.Char(string='Milestone Name', required=True, tracking=True)
    code = fields.Char(string='Milestone Code / ID', readonly=True, copy=False, default=lambda self: _('New'))
    sequence = fields.Integer(string='Sequence', default=10)
    project_id = fields.Many2one('pm.project', string='Project', required=True, ondelete='cascade', tracking=True)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('code') or vals.get('code') == _('New'):
                vals['code'] = self.env['ir.sequence'].next_by_code('pm.milestone') or _('New')
        return super().create(vals_list)
    
    weight = fields.Float(string='Weight (%)', default=1.0, help='Weight of this milestone towards the overall project.', tracking=True)
    date_start = fields.Date(string='Start Date')
    date_deadline = fields.Date(string='Target Deadline', tracking=True)
    
    # Auto-computed state based on deliverable and task progress rollups
    state = fields.Selection([
        ('draft', 'Planned'),
        ('in_progress', 'In Progress'),
        ('at_risk', 'At Risk'),
        ('completed', 'Completed'),
        ('cancelled', 'Cancelled')
    ], string='Status', compute='_compute_milestone_state', store=True, readonly=False, default='draft', tracking=True)
    is_state_manual = fields.Boolean(string='Manual Status Override', default=False)
    
    description = fields.Html(string='Milestone Scope & Objectives')
    color = fields.Integer(default=0)
    active = fields.Boolean(string='Active', default=True)

    deliverable_ids = fields.One2many('pm.deliverable', 'milestone_id', string='Deliverables')
    task_ids = fields.One2many('pm.task', 'milestone_id', string='Tasks')
    subtask_ids = fields.One2many('pm.task.subtask', 'milestone_id', string='Sub-tasks')
    test_case_ids = fields.One2many('pm.test.case', 'milestone_id', string='Test Cases & Results')
    document_ids = fields.One2many('pm.project.document', 'milestone_id', string='Requirements & Gap Analysis')
    
    deliverable_count = fields.Integer(string='Total Deliverables', compute='_compute_task_stats', store=True)
    task_count = fields.Integer(string='Total Tasks', compute='_compute_task_stats', store=True)
    closed_task_count = fields.Integer(string='Completed Tasks', compute='_compute_task_stats', store=True)
    progress_rate = fields.Float(string='Progress (%)', compute='_compute_task_stats', store=True)
    expected_progress_rate = fields.Float(string='Expected Progress (%)', compute='_compute_expected_progress_rate', store=True)

    @api.constrains('date_start', 'date_deadline', 'project_id', 'deliverable_ids')
    def _check_milestone_dates(self):
        for rec in self:
            if rec.date_start and rec.date_deadline and rec.date_deadline < rec.date_start:
                raise ValidationError(_("Milestone '%s': Target Deadline (%s) cannot be earlier than Start Date (%s)!") % (
                    rec.name, rec.date_deadline, rec.date_start
                ))
            if rec.project_id:
                if rec.project_id.date_start and rec.date_start and rec.date_start < rec.project_id.date_start:
                    raise ValidationError(_("Milestone '%s': Start Date (%s) cannot be earlier than the Project's Start Date (%s)!") % (
                        rec.name, rec.date_start, rec.project_id.date_start
                    ))
                if rec.project_id.date_end and rec.date_deadline and rec.date_deadline > rec.project_id.date_end:
                    raise ValidationError(_("Milestone '%s': Deadline (%s) cannot exceed the Project's Target End Date (%s)!") % (
                        rec.name, rec.date_deadline, rec.project_id.date_end
                    ))
            # Validate milestone bounds vs its child deliverables
            for deliv in rec.deliverable_ids:
                if rec.date_start and deliv.date_start and deliv.date_start < rec.date_start:
                    raise ValidationError(_(
                        "Milestone '%s': Start Date (%s) cannot be later than Deliverable '%s' Start Date (%s)!"
                    ) % (rec.name, rec.date_start, deliv.name, deliv.date_start))
                if rec.date_deadline and deliv.date_deadline and deliv.date_deadline > rec.date_deadline:
                    raise ValidationError(_(
                        "Milestone '%s': Target Deadline (%s) cannot be earlier than Deliverable '%s' Target Deadline (%s)!"
                    ) % (rec.name, rec.date_deadline, deliv.name, deliv.date_deadline))

    @api.constrains('weight', 'project_id', 'deliverable_ids')
    def _check_milestone_weight(self):
        for rec in self:
            if rec.weight <= 0:
                raise ValidationError(_(
                    "Milestone '%s': Weight must be greater than zero."
                ) % rec.name)
            if rec.project_id:
                milestones = self.env['pm.milestone'].search([('project_id', '=', rec.project_id.id)])
                total_weight = sum(m.weight for m in milestones)
                if round(total_weight, 2) > 100.0:
                    raise ValidationError(_(
                        "Milestone '%s': Total milestone weight under Project '%s' is %.2f%%, which exceeds 100%%!"
                    ) % (rec.name, rec.project_id.name, total_weight))
            if rec.deliverable_ids:
                total_deliv_weight = sum(d.weight for d in rec.deliverable_ids)
                if round(total_deliv_weight, 2) > round(rec.weight, 2):
                    raise ValidationError(_(
                        "Milestone '%s': Allocated weight (%.2f%%) cannot be less than the total weight of its deliverables (%.2f%%)!"
                    ) % (rec.name, rec.weight, total_deliv_weight))

    @api.depends('deliverable_ids', 'deliverable_ids.progress_rate', 'deliverable_ids.weight', 'deliverable_ids.state',
                 'task_ids', 'task_ids.is_closed', 'task_ids.progress_rate', 'task_ids.weight', 'state')
    def _compute_task_stats(self):
        for rec in self:
            total_tasks = len(rec.task_ids)
            closed_tasks = len(rec.task_ids.filtered(lambda t: t.is_closed))
            rec.task_count = total_tasks
            rec.closed_task_count = closed_tasks
            rec.deliverable_count = len(rec.deliverable_ids)
            
            if rec.state == 'completed':
                rec.progress_rate = 100.0
                continue

            # Weighted rollup: Deliverables -> Milestone
            if rec.deliverable_ids:
                total_d_weight = sum(d.weight for d in rec.deliverable_ids)
                if total_d_weight > 0:
                    rec.progress_rate = sum(d.progress_rate * d.weight for d in rec.deliverable_ids) / total_d_weight
                else:
                    rec.progress_rate = sum(d.progress_rate for d in rec.deliverable_ids) / len(rec.deliverable_ids)
            elif total_tasks > 0:
                total_t_weight = sum(t.weight for t in rec.task_ids)
                if total_t_weight > 0:
                    rec.progress_rate = sum(t.progress_rate * t.weight for t in rec.task_ids) / total_t_weight
                else:
                    rec.progress_rate = sum(t.progress_rate for t in rec.task_ids) / total_tasks
            else:
                rec.progress_rate = 0.0

    @api.depends(
        'date_deadline',
        'deliverable_ids', 'deliverable_ids.expected_progress_rate', 'deliverable_ids.weight',
        'task_ids', 'task_ids.date_deadline', 'task_ids.weight',
    )
    def _compute_expected_progress_rate(self):
        today = fields.Date.today()
        for rec in self:
            if rec.date_deadline and rec.date_deadline < today:
                rec.expected_progress_rate = 100.0
            elif rec.deliverable_ids:
                total_d_weight = sum(d.weight for d in rec.deliverable_ids)
                if total_d_weight > 0:
                    rec.expected_progress_rate = sum(d.expected_progress_rate * d.weight for d in rec.deliverable_ids) / total_d_weight
                else:
                    rec.expected_progress_rate = sum(d.expected_progress_rate for d in rec.deliverable_ids) / len(rec.deliverable_ids)
            elif rec.task_ids:
                total_t_weight = sum(t.weight for t in rec.task_ids)
                if total_t_weight > 0:
                    rec.expected_progress_rate = sum(
                        (100.0 if t.date_deadline and t.date_deadline < today else 0.0) * t.weight
                        for t in rec.task_ids
                    ) / total_t_weight
                else:
                    rec.expected_progress_rate = sum(
                        (100.0 if t.date_deadline and t.date_deadline < today else 0.0)
                        for t in rec.task_ids
                    ) / len(rec.task_ids)
            else:
                rec.expected_progress_rate = 0.0

    @api.depends('task_count', 'closed_task_count', 'progress_rate', 'date_deadline', 'is_state_manual',
                 'deliverable_ids.state', 'task_ids.is_blocked', 'task_ids.is_closed')
    def _compute_milestone_state(self):
        today = fields.Date.today()
        for rec in self:
            if rec.is_state_manual and rec.state:
                continue
            if rec.state in ('completed', 'cancelled'):
                continue
            if (rec.progress_rate >= 100.0) or (rec.task_count > 0 and rec.closed_task_count == rec.task_count and rec.deliverable_count > 0 and all(d.state == 'completed' for d in rec.deliverable_ids)):
                rec.state = 'completed'
                continue
            has_at_risk_deliv = any(d.state == 'at_risk' for d in rec.deliverable_ids)
            has_blocked_task = any(t.is_blocked and not t.is_closed for t in rec.task_ids)
            is_overdue = rec.date_deadline and rec.date_deadline < today and rec.progress_rate < 100.0
            
            if has_at_risk_deliv or has_blocked_task or is_overdue:
                rec.state = 'at_risk'
            elif rec.progress_rate > 0.0 or any(d.state == 'in_progress' for d in rec.deliverable_ids) or any(not t.is_closed and (t.stage_id.name or '').strip().lower() != 'to do' for t in rec.task_ids):
                rec.state = 'in_progress'
            else:
                rec.state = 'draft'

    @api.onchange('state')
    def _onchange_state(self):
        if self.state == 'completed':
            self.progress_rate = 100.0
            self.is_state_manual = True
        elif self.state:
            self.is_state_manual = True

    def write(self, vals):
        if 'state' in vals and 'is_state_manual' not in vals and not self.env.context.get('skip_state_manual'):
            vals['is_state_manual'] = True
        return super().write(vals)

    def unlink(self):
        """Soft delete: archive milestone instead of permanent deletion."""
        return self.write({'active': False})
