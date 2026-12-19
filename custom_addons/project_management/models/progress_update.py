# -*- coding: utf-8 -*-
from datetime import date
from markupsafe import Markup
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError

class PmProjectProgressUpdate(models.Model):
    _name = 'pm.project.progress.update'
    _description = 'Project Periodic Progress Update'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'report_date desc, id desc'

    @api.model
    def _backfill_line_start_dates(self):
        """Populate missing Start Date on existing progress update lines from their source records."""
        for line in self.env['pm.project.update.deliverable.line'].search([
            ('date_start', '=', False), ('deliverable_id', '!=', False),
        ]):
            if line.deliverable_id.date_start:
                line.date_start = line.deliverable_id.date_start
        for line in self.env['pm.project.update.task.line'].search([
            ('date_start', '=', False), ('task_id', '!=', False),
        ]):
            if line.task_id.date_start:
                line.date_start = line.task_id.date_start
        for line in self.env['pm.project.update.milestone.line'].search([
            ('date_start', '=', False), ('milestone_id', '!=', False),
        ]):
            if line.milestone_id.date_start:
                line.date_start = line.milestone_id.date_start

    name = fields.Char(string='Report Title', required=True, tracking=True)
    project_id = fields.Many2one('pm.project', string='Project', required=True, ondelete='cascade', tracking=True)
    report_type = fields.Selection([
        ('weekly', 'Weekly Update'),
        ('bi_weekly', 'Bi-Weekly Update'),
        ('monthly', 'Monthly Update'),
        ('ad_hoc', 'Ad-Hoc / Exception Brief')
    ], string='Report Frequency', default='weekly', required=True, tracking=True)
    report_date = fields.Date(string='Report Date', default=fields.Date.context_today, required=True, tracking=True)
    date_from = fields.Date(string='Period From')
    date_to = fields.Date(string='Period To')

    # Executive Snapshot Metrics (Stored & Immutable upon submit)
    manager_id = fields.Many2one('res.users', string='Project Manager', compute='_compute_manager_id', store=True, readonly=False)
    project_status = fields.Selection([
        ('draft', 'Initiation / Draft'),
        ('active', 'Active / In Progress'),
        ('on_hold', 'On Hold'),
        ('completed', 'Completed'),
        ('cancelled', 'Cancelled')
    ], string='Project Status', store=True)
    health_state = fields.Selection([
        ('initiation', 'Initiation'),
        ('planning', 'Planning'),
        ('on_track', 'On Track'),
        ('at_risk', 'At Risk'),
        ('off_track', 'Off Track'),
        ('on_hold', 'On Hold'),
        ('done', 'Done')
    ], string='Health Status', store=True, readonly=False, tracking=True)
    progress_rate = fields.Float(string='Current Progress (%)', store=True, readonly=False, tracking=True)
    milestones_summary = fields.Char(string='Milestones (Reached/Total)', store=True)
    deliverables_summary = fields.Char(string='Deliverables (Reached/Total)', store=True)
    tasks_summary = fields.Char(string='Tasks (Reached/Total)', store=True)
    project_date_start = fields.Date(string='Project Start', store=True)
    project_date_end = fields.Date(string='Project End', store=True)
    active = fields.Boolean(string='Active', default=True)

    # 7 Sections Under Project Update
    # 1. Project Information (Managed with 1-column lines)
    info_line_ids = fields.One2many(
        'pm.project.update.info.line', 'update_id',
        string='Project Information Lines'
    )

    # 2. Executive Summary (Managed as clean text area)
    executive_summary = fields.Text(
        string='Executive Summary',
        help="High-level narrative of project trajectory, key accomplishments, and current status."
    )

    # 3. Overall Project Status (Managed with parameter lines)
    status_line_ids = fields.One2many(
        'pm.project.update.status.line', 'update_id',
        string='Overall Project Status Lines'
    )

    # 4. Major Activities / Deliverables Reached (Managed with lines)
    deliverable_line_ids = fields.One2many(
        'pm.project.update.deliverable.line', 'update_id',
        string='Major Activities / Deliverables Reached'
    )

    # 5. Task / Activities Completed (Managed with lines)
    task_line_ids = fields.One2many(
        'pm.project.update.task.line', 'update_id',
        string='Task / Activities Completed'
    )

    # 6. Milestones (Managed with lines, green/red delay indicators)
    milestone_line_ids = fields.One2many(
        'pm.project.update.milestone.line', 'update_id',
        string='Milestones'
    )

    # 7. Remark (Managed as clean text area)
    remark = fields.Text(
        string='Remark',
        help="Overall project progress remarks, key decisions needed, or management follow-up."
    )

    # Primary Governance Tabs (Word Doc Paragraph 9-13)
    risk_line_ids = fields.One2many(
        'pm.project.update.risk.line', 'update_id',
        string='Identified Risks'
    )
    challenge_line_ids = fields.One2many(
        'pm.project.update.challenge.line', 'update_id',
        string='Challenges'
    )
    issue_line_ids = fields.One2many(
        'pm.project.update.issue.line', 'update_id',
        string='Issues'
    )

    # Computed One-Page Consolidated Preview for Reading / Executive Sharing
    consolidated_preview_html = fields.Html(
        string='Consolidated One-Page Preview',
        compute='_compute_consolidated_preview_html',
        help='Dynamically rendered executive one-page briefing incorporating all 7 sections and governance.'
    )

    state = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Submitted / Shared'),
        ('reviewed', 'Reviewed by Stakeholders')
    ], string='Status', default='draft', tracking=True)

    @api.constrains('milestone_line_ids', 'deliverable_line_ids', 'task_line_ids', 'risk_line_ids')
    def _check_duplicate_lines(self):
        checks = [
            ('milestone_line_ids', 'milestone_id', _('Milestone')),
            ('deliverable_line_ids', 'deliverable_id', _('Deliverable')),
            ('task_line_ids', 'task_id', _('Task')),
            ('risk_line_ids', 'risk_id', _('Risk')),
        ]
        for rec in self:
            for line_field, ref_field, label in checks:
                seen = set()
                for line in rec[line_field]:
                    target = line[ref_field]
                    if target:
                        if target.id in seen:
                            raise ValidationError(
                                _("Duplicate %s '%s' cannot be added twice to the same Progress Update.")
                                % (label, target.display_name)
                            )
                        seen.add(target.id)

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        project_id = res.get('project_id') or self.env.context.get('default_project_id')
        if project_id:
            p = self.env['pm.project'].browse(project_id)
            if p.exists():
                if 'health_state' in fields_list and 'health_state' not in res:
                    res['health_state'] = p.health_state or 'planning'
                if 'progress_rate' in fields_list and 'progress_rate' not in res:
                    res['progress_rate'] = p.progress_rate or 0.0
                if 'project_status' in fields_list and 'project_status' not in res:
                    res['project_status'] = p.status
                if 'manager_id' in fields_list and 'manager_id' not in res:
                    res['manager_id'] = p.manager_id.id if p.manager_id else False
                if 'project_date_start' in fields_list and 'project_date_start' not in res:
                    res['project_date_start'] = p.date_start
                if 'project_date_end' in fields_list and 'project_date_end' not in res:
                    res['project_date_end'] = p.date_end
                if 'milestones_summary' in fields_list and 'milestones_summary' not in res:
                    m_total = len(p.milestone_ids)
                    m_reached = len(p.milestone_ids.filtered(lambda m: m.progress_rate >= 100.0 or m.state == 'completed'))
                    res['milestones_summary'] = f"{m_reached} / {m_total} reached"
                if 'deliverables_summary' in fields_list and 'deliverables_summary' not in res:
                    d_total = len(p.deliverable_ids)
                    d_reached = len(p.deliverable_ids.filtered(lambda d: d.progress_rate >= 100.0 or d.state == 'completed'))
                    res['deliverables_summary'] = f"{d_reached} / {d_total} reached"
                if 'tasks_summary' in fields_list and 'tasks_summary' not in res:
                    t_total = len(p.task_ids)
                    t_reached = len(p.task_ids.filtered(lambda t: t.progress_rate >= 100.0 or t.state in ('done', 'completed')))
                    res['tasks_summary'] = f"{t_reached} / {t_total} reached"
        return res

    @api.depends('project_id')
    def _compute_manager_id(self):
        for rec in self:
            if rec.project_id and not rec.manager_id:
                rec.manager_id = rec.project_id.manager_id

    def _build_report_title(self, project, report_date=None):
        dt = fields.Date.to_date(report_date) if report_date else fields.Date.today()
        prefix = (project.short_name or project.name or '').strip() if project else ''
        date_str = dt.strftime('%d-%m-%Y')
        return f"{prefix} Progress update as on {date_str}".strip()

    @api.onchange('project_id', 'report_date')
    def _onchange_project_id_title(self):
        for rec in self:
            if rec.project_id:
                if not rec.name or 'Progress update as on' in rec.name:
                    rec.name = rec._build_report_title(rec.project_id, rec.report_date)

    @api.onchange('report_date')
    def _onchange_report_date_lines(self):
        if self.project_id and not self._origin.id:
            self._populate_lines_from_project(self.project_id, clear_existing=True)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('project_id'):
                p = self.env['pm.project'].browse(vals['project_id'])
                if not vals.get('name'):
                    vals['name'] = self._build_report_title(p, vals.get('report_date'))
                if not vals.get('date_from'):
                    vals['date_from'] = fields.Date.today().replace(day=1)
                if not vals.get('date_to'):
                    vals['date_to'] = fields.Date.today()
                if 'manager_id' not in vals:
                    vals['manager_id'] = p.manager_id.id if p.manager_id else False
                if 'project_status' not in vals:
                    vals['project_status'] = p.status
                if 'health_state' not in vals or not vals.get('health_state'):
                    vals['health_state'] = p.health_state or 'planning'
                if 'progress_rate' not in vals or vals.get('progress_rate') is None:
                    vals['progress_rate'] = p.progress_rate or 0.0
                if 'project_date_start' not in vals:
                    vals['project_date_start'] = p.date_start
                if 'project_date_end' not in vals:
                    vals['project_date_end'] = p.date_end
                if 'milestones_summary' not in vals:
                    m_total = len(p.milestone_ids)
                    m_reached = len(p.milestone_ids.filtered(lambda m: m.progress_rate >= 100.0 or m.state == 'completed'))
                    vals['milestones_summary'] = f"{m_reached} / {m_total} reached"
                if 'deliverables_summary' not in vals:
                    d_total = len(p.deliverable_ids)
                    d_reached = len(p.deliverable_ids.filtered(lambda d: d.progress_rate >= 100.0 or d.state == 'completed'))
                    vals['deliverables_summary'] = f"{d_reached} / {d_total} reached"
                if 'tasks_summary' not in vals:
                    t_total = len(p.task_ids)
                    t_reached = len(p.task_ids.filtered(lambda t: t.progress_rate >= 100.0 or t.state in ('done', 'completed')))
                    vals['tasks_summary'] = f"{t_reached} / {t_total} reached"

        records = super().create(vals_list)
        for rec in records:
            if not rec.info_line_ids and rec.project_id:
                rec._populate_lines_from_project(rec.project_id)
        return records

    @api.depends('info_line_ids', 'executive_summary', 'status_line_ids', 'deliverable_line_ids',
                 'task_line_ids', 'milestone_line_ids', 'remark', 'risk_line_ids', 'challenge_line_ids', 'issue_line_ids')
    def _compute_consolidated_preview_html(self):
        for rec in self:
            parts = ['<div style="font-family: inherit; font-size: 13.5px; line-height: 1.6; color: #212529; padding: 10px 15px;">']

            # 1. Project Information
            parts.append('<h4 style="font-weight: 700; color: #0d6efd; margin-top: 10px; margin-bottom: 8px; border-bottom: 2px solid #0d6efd; padding-bottom: 4px;">1. Project Information</h4>')
            if rec.info_line_ids:
                parts.append('<ul style="margin: 4px 0 12px 20px; padding: 0;">')
                for line in rec.info_line_ids:
                    parts.append(f'<li style="margin-bottom: 3px;">{line.name}</li>')
                parts.append('</ul>')
            else:
                parts.append('<p style="color: #6c757d; margin-left: 20px;"><em>No project information lines specified.</em></p>')

            # 2. Executive Summary
            parts.append('<h4 style="font-weight: 700; color: #0d6efd; margin-top: 15px; margin-bottom: 8px; border-bottom: 2px solid #0d6efd; padding-bottom: 4px;">2. Executive Summary</h4>')
            if rec.executive_summary:
                parts.append(f'<div style="background-color: #f8f9fa; border-left: 4px solid #0d6efd; padding: 8px 12px; margin-bottom: 12px; white-space: pre-wrap;">{Markup.escape(rec.executive_summary)}</div>')
            else:
                parts.append('<p style="color: #6c757d; margin-left: 20px;"><em>No executive summary entered.</em></p>')

            # 3. Overall Project Status
            parts.append('<h4 style="font-weight: 700; color: #0d6efd; margin-top: 15px; margin-bottom: 8px; border-bottom: 2px solid #0d6efd; padding-bottom: 4px;">3. Overall Project Status</h4>')
            if rec.status_line_ids:
                parts.append('<table style="width: 100%; border-collapse: collapse; margin-bottom: 12px; font-size: 13px;">')
                parts.append('<tr style="background-color: #e9ecef;"><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Parameter</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Status / Value</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Health</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Notes</th></tr>')
                for s in rec.status_line_ids:
                    if s.health in ('on_track', 'on_budget', 'in_scope'):
                        color = "#198754"
                    elif s.health == 'at_risk':
                        color = "#ffc107"
                    elif s.health in ('off_track', 'out_of_budget', 'out_of_scope'):
                        color = "#dc3545"
                    elif s.health == 'progressing':
                        color = "#0d6efd"
                    else:
                        color = "#6c757d"
                    health_label = dict(s._fields['health'].selection).get(s.health, s.health or '')
                    parts.append(f'<tr><td style="border: 1px solid #dee2e6; padding: 6px 10px; font-weight: bold;">{s.name}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{s.value or ""}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px; color: {color}; font-weight: bold;">{health_label}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{s.notes or ""}</td></tr>')
                parts.append('</table>')
            else:
                parts.append('<p style="color: #6c757d; margin-left: 20px;"><em>No status parameters recorded.</em></p>')

            # 4. Major Activities / Deliverables Reached
            parts.append('<h4 style="font-weight: 700; color: #0d6efd; margin-top: 15px; margin-bottom: 8px; border-bottom: 2px solid #0d6efd; padding-bottom: 4px;">4. Major Activities / Deliverables Reached</h4>')
            if rec.deliverable_line_ids:
                parts.append('<table style="width: 100%; border-collapse: collapse; margin-bottom: 12px; font-size: 13px;">')
                parts.append('<tr style="background-color: #e9ecef;"><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Deliverable</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Start Date</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Deadline</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Progress</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Status</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Remark</th></tr>')
                for d in rec.deliverable_line_ids:
                    d_title = d.deliverable_id.name if d.deliverable_id else (d.name or "-")
                    d_start = d.date_start.strftime("%d/%m/%Y") if d.date_start else "N/A"
                    d_end = d.date_deadline.strftime("%d/%m/%Y") if d.date_deadline else "N/A"
                    parts.append(f'<tr><td style="border: 1px solid #dee2e6; padding: 6px 10px; font-weight: bold;">{d_title}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{d_start}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{d_end}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{d.progress_rate:.0f}%</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{dict(d._fields["state"].selection).get(d.state, d.state or "")}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{d.notes or ""}</td></tr>')
                parts.append('</table>')
            else:
                parts.append('<p style="color: #6c757d; margin-left: 20px;"><em>No deliverables listed for this period.</em></p>')

            # 5. Task / Activities Completed
            parts.append('<h4 style="font-weight: 700; color: #0d6efd; margin-top: 15px; margin-bottom: 8px; border-bottom: 2px solid #0d6efd; padding-bottom: 4px;">5. Task / Activities Completed</h4>')
            if rec.task_line_ids:
                parts.append('<table style="width: 100%; border-collapse: collapse; margin-bottom: 12px; font-size: 13px;">')
                parts.append('<tr style="background-color: #e9ecef;"><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Task</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Assignee</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Start Date</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Deadline</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Progress</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Status</th></tr>')
                for t in rec.task_line_ids:
                    t_title = t.task_id.name if t.task_id else (t.name or "-")
                    t_start = t.date_start.strftime("%d/%m/%Y") if t.date_start else "N/A"
                    t_end = t.date_deadline.strftime("%d/%m/%Y") if t.date_deadline else "N/A"
                    parts.append(f'<tr><td style="border: 1px solid #dee2e6; padding: 6px 10px; font-weight: bold;">{t_title}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{t.user_id.name if t.user_id else "-"}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{t_start}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{t_end}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{t.progress_rate:.0f}%</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{dict(t._fields["state"].selection).get(t.state, t.state or "")}</td></tr>')
                parts.append('</table>')
            else:
                parts.append('<p style="color: #6c757d; margin-left: 20px;"><em>No completed tasks recorded.</em></p>')

            # 6. Milestones
            parts.append('<h4 style="font-weight: 700; color: #0d6efd; margin-top: 15px; margin-bottom: 8px; border-bottom: 2px solid #0d6efd; padding-bottom: 4px;">6. Milestones</h4>')
            if rec.milestone_line_ids:
                parts.append('<ul style="margin: 4px 0 12px 20px; padding: 0; list-style-type: none;">')
                for m in rec.milestone_line_ids:
                    start_str = m.date_start.strftime('%m/%d/%Y') if m.date_start else "N/A"
                    due_str = m.date_deadline.strftime('%m/%d/%Y') if m.date_deadline else "N/A"
                    reached_str = m.date_reached.strftime('%m/%d/%Y') if m.date_reached else (fields.Date.today().strftime('%m/%d/%Y') if m.is_reached else "Pending")
                    status_colors = {
                        'in_time': '#198754',
                        'on_time': '#198754',
                        'in_schedule': '#0d6efd',
                        'planned': '#6c757d',
                        'delayed': '#dc3545',
                    }
                    color = status_colors.get(m.delay_status, '#0d6efd')
                    if m.is_reached:
                        parts.append(f'<li style="margin-bottom: 6px; font-size: 13.5px;">&#9633; <strong>{m.name}</strong> (start {start_str}, due {due_str} - reached on <span style="color: {color}; font-weight: bold;">{reached_str}</span>)</li>')
                    else:
                        parts.append(f'<li style="margin-bottom: 6px; font-size: 13.5px;">&#9633; {m.name} (start {start_str}, due {due_str} - <span style="color: {color}; font-weight: bold;">{m.progress_rate:.0f}%</span>)</li>')
                parts.append('</ul>')
            else:
                parts.append('<p style="color: #6c757d; margin-left: 20px;"><em>No milestones logged.</em></p>')

            # 7. Governance: Identified Risks (Placed before Remark)
            if rec.risk_line_ids:
                parts.append('<h4 style="font-weight: 700; color: #dc3545; margin-top: 15px; margin-bottom: 8px; border-bottom: 2px solid #dc3545; padding-bottom: 4px;">7. Identified Risks</h4>')
                parts.append('<table style="width: 100%; border-collapse: collapse; margin-bottom: 12px; font-size: 13px;">')
                parts.append('<tr style="background-color: #f8d7da;"><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Risk Description</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Category</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Severity</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Status</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Mitigation Strategy</th></tr>')
                for r in rec.risk_line_ids:
                    cat_name = dict(r._fields["category"].selection).get(r.category, r.category or "-")
                    sev_name = dict(r._fields["severity"].selection).get(r.severity, r.severity or "")
                    stat_name = dict(r._fields["status"].selection).get(r.status, r.status or "")
                    parts.append(f'<tr><td style="border: 1px solid #dee2e6; padding: 6px 10px; font-weight: bold;">{r.name}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{cat_name}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{sev_name}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{stat_name}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{r.mitigation or "-"}</td></tr>')
                parts.append('</table>')
            else:
                parts.append('<h4 style="font-weight: 700; color: #dc3545; margin-top: 15px; margin-bottom: 8px; border-bottom: 2px solid #dc3545; padding-bottom: 4px;">7. Identified Risks</h4>')
                parts.append('<p style="color: #6c757d; margin-left: 20px;"><em>No major risks logged for this period.</em></p>')

            # 8. Governance: Challenges (Placed before Remark)
            if rec.challenge_line_ids:
                parts.append('<h4 style="font-weight: 700; color: #fd7e14; margin-top: 15px; margin-bottom: 8px; border-bottom: 2px solid #fd7e14; padding-bottom: 4px;">8. Challenges</h4>')
                parts.append('<table style="width: 100%; border-collapse: collapse; margin-bottom: 12px; font-size: 13px;">')
                parts.append('<tr style="background-color: #ffe8cc;"><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Challenge Description</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Category</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Impact</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Action Plan</th></tr>')
                for c in rec.challenge_line_ids:
                    cat_name = dict(c._fields["category"].selection).get(c.category, c.category or "-")
                    parts.append(f'<tr><td style="border: 1px solid #dee2e6; padding: 6px 10px; font-weight: bold;">{c.name}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{cat_name}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{c.impact or "-"}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{c.action_plan or "-"}</td></tr>')
                parts.append('</table>')
            else:
                parts.append('<h4 style="font-weight: 700; color: #fd7e14; margin-top: 15px; margin-bottom: 8px; border-bottom: 2px solid #fd7e14; padding-bottom: 4px;">8. Challenges</h4>')
                parts.append('<p style="color: #6c757d; margin-left: 20px;"><em>No operational challenges reported for this period.</em></p>')

            # 9. Governance: Issues (Placed before Remark)
            if rec.issue_line_ids:
                parts.append('<h4 style="font-weight: 700; color: #d63384; margin-top: 15px; margin-bottom: 8px; border-bottom: 2px solid #d63384; padding-bottom: 4px;">9. Issues &amp; Decisions Needed</h4>')
                parts.append('<table style="width: 100%; border-collapse: collapse; margin-bottom: 12px; font-size: 13px;">')
                parts.append('<tr style="background-color: #f8d7da;"><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Issue Description</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Severity</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Owner</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Decision Needed</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Status</th></tr>')
                for i in rec.issue_line_ids:
                    sev_name = dict(i._fields["severity"].selection).get(i.severity, i.severity or "")
                    stat_name = dict(i._fields["status"].selection).get(i.status, i.status or "")
                    parts.append(f'<tr><td style="border: 1px solid #dee2e6; padding: 6px 10px; font-weight: bold;">{i.name}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{sev_name}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{i.owner_id.name if i.owner_id else "-"}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{i.decision_needed or "-"}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{stat_name}</td></tr>')
                parts.append('</table>')
            else:
                parts.append('<h4 style="font-weight: 700; color: #d63384; margin-top: 15px; margin-bottom: 8px; border-bottom: 2px solid #d63384; padding-bottom: 4px;">9. Issues &amp; Decisions Needed</h4>')
                parts.append('<p style="color: #6c757d; margin-left: 20px;"><em>No critical issues requiring executive escalation.</em></p>')

            # 10. Remark (Final concluding wrap-up)
            parts.append('<h4 style="font-weight: 700; color: #0d6efd; margin-top: 15px; margin-bottom: 8px; border-bottom: 2px solid #0d6efd; padding-bottom: 4px;">10. Remark</h4>')
            if rec.remark:
                parts.append(f'<div style="background-color: #f8f9fa; border-left: 4px solid #198754; padding: 8px 12px; margin-bottom: 12px; white-space: pre-wrap;">{Markup.escape(rec.remark)}</div>')
            else:
                parts.append('<p style="color: #6c757d; margin-left: 20px;"><em>Project progress remark.</em></p>')

            parts.append('</div>')
            rec.consolidated_preview_html = Markup("".join(parts))

    @api.onchange('project_id')
    def _onchange_project_id(self):
        if not self.project_id:
            return
        p = self.project_id
        if not self.name or 'Progress update as on' in self.name:
            self.name = self._build_report_title(p, self.report_date)

        if not self.date_from:
            self.date_from = fields.Date.today().replace(day=1)
        if not self.date_to:
            self.date_to = fields.Date.today()

        self.manager_id = p.manager_id
        self.project_status = p.status
        if not self.health_state or not self._origin.id:
            self.health_state = p.health_state or 'planning'
        if not self.progress_rate or not self._origin.id:
            self.progress_rate = p.progress_rate or 0.0
        self.project_date_start = p.date_start
        self.project_date_end = p.date_end

        m_total = len(p.milestone_ids)
        m_reached = len(p.milestone_ids.filtered(lambda m: m.progress_rate >= 100.0 or m.state == 'completed'))
        self.milestones_summary = f"{m_reached} / {m_total} reached"

        d_total = len(p.deliverable_ids)
        d_reached = len(p.deliverable_ids.filtered(lambda d: d.progress_rate >= 100.0 or d.state == 'completed'))
        self.deliverables_summary = f"{d_reached} / {d_total} reached"

        t_total = len(p.task_ids)
        t_reached = len(p.task_ids.filtered(lambda t: t.progress_rate >= 100.0 or t.state in ('done', 'completed')))
        self.tasks_summary = f"{t_reached} / {t_total} reached"

        self._populate_lines_from_project(p, clear_existing=not bool(self._origin.id))

    def action_refresh_from_project(self):
        self.ensure_one()
        if not self.project_id:
            return
        p = self.project_id
        self.manager_id = p.manager_id
        self.project_status = p.status
        self.health_state = p.health_state
        self.progress_rate = p.progress_rate
        self.project_date_start = p.date_start
        self.project_date_end = p.date_end

        m_total = len(p.milestone_ids)
        m_reached = len(p.milestone_ids.filtered(lambda m: m.progress_rate >= 100.0 or m.state == 'completed'))
        self.milestones_summary = f"{m_reached} / {m_total} reached"

        d_total = len(p.deliverable_ids)
        d_reached = len(p.deliverable_ids.filtered(lambda d: d.progress_rate >= 100.0 or d.state == 'completed'))
        self.deliverables_summary = f"{d_reached} / {d_total} reached"

        t_total = len(p.task_ids)
        t_reached = len(p.task_ids.filtered(lambda t: t.progress_rate >= 100.0 or t.state in ('done', 'completed')))
        self.tasks_summary = f"{t_reached} / {t_total} reached"

        self._populate_lines_from_project(p, clear_existing=True)

    def _populate_lines_from_project(self, p, clear_existing=False):
        currency_symbol = p.currency_id.symbol if p.currency_id else "Br"
        budget_str = f"{currency_symbol} {p.estimated_cost:,.2f}" if p.estimated_cost else "Not Specified"
        start_str = p.date_start.strftime('%d/%m/%Y') if p.date_start else "N/A"
        end_str = p.date_end.strftime('%d/%m/%Y') if p.date_end else "N/A"
        schedule_str = f"{start_str} to {end_str}"
        risk_count = len(p.risk_ids)
        open_risks = len(p.risk_ids.filtered(lambda r: getattr(r, 'status', '') != 'closed'))
        risk_str = f"{open_risks} active / {risk_count} total risks" if risk_count else "No major risks logged"
        scope_str = dict(p._fields['status'].selection).get(p.status, p.status or 'Planning')
        health_dict = dict(p._fields['health_state'].selection) if 'health_state' in p._fields else {}
        health_str = health_dict.get(p.health_state, p.health_state or 'On Track')
        initiative_str = p.initiative_id.name if p.initiative_id else 'N/A'
        sponsor_str = ', '.join(s.code or s.name for s in p.sponsor_ids) if getattr(p, 'sponsor_ids', False) else 'N/A'
        process_owner_str = ', '.join(po.code or po.name for po in p.process_owner_ids) if getattr(p, 'process_owner_ids', False) else 'N/A'
        lead_office_str = (
            ', '.join(lo.name for lo in p.lead_office_ids)
            if getattr(p, 'lead_office_ids', False)
            else (p.lead_office_id.name if getattr(p, 'lead_office_id', False) else 'N/A')
        )
        rep_from = self.date_from.strftime('%d/%m/%Y') if self.date_from else 'N/A'
        rep_to = self.date_to.strftime('%d/%m/%Y') if self.date_to else 'N/A'
        reporting_period_str = f"{rep_from} to {rep_to}"
        report_date_str = self.report_date.strftime('%d/%m/%Y') if self.report_date else fields.Date.today().strftime('%d/%m/%Y')

        # 1. Project Information Lines (1 column, ordered without line-number prefixes)
        info_cmds = [(5, 0, 0)] if clear_existing else []
        if not self.info_line_ids or clear_existing:
            info_cmds.extend([
                (0, 0, {'name': f"Project Name: {p.name or 'N/A'}"}),
                (0, 0, {'name': f"Initiative: {initiative_str}"}),
                (0, 0, {'name': f"Project Sponsor: {sponsor_str}"}),
                (0, 0, {'name': f"Process Owner: {process_owner_str}"}),
                (0, 0, {'name': f"Lead Office: {lead_office_str}"}),
                (0, 0, {'name': f"Project Timeline: {schedule_str}"}),
                (0, 0, {'name': f"Reporting Period: {reporting_period_str}"}),
                (0, 0, {'name': f"Report Date: {report_date_str}"}),
            ])
            self.info_line_ids = info_cmds

        # 2. Executive Summary
        if not self.executive_summary or clear_existing:
            self.executive_summary = (
                f"How's the project going? Project execution is currently {health_str.upper()} with an overall progress "
                f"rate of {p.progress_rate:.1f}%. Major work packages are proceeding in accordance with the established schedule."
            )

        # 3. Overall Project Status Lines
        status_cmds = [(5, 0, 0)] if clear_existing else []
        if not self.status_line_ids or clear_existing:
            status_cmds.extend([
                (0, 0, {'name': 'Budget', 'value': budget_str, 'health': 'on_track', 'notes': 'Baselined cost tracking within approved limit'}),
                (0, 0, {'name': 'Scope', 'value': scope_str, 'health': 'on_track', 'notes': 'Scope baseline locked, change requests monitored'}),
                (0, 0, {'name': 'schedule', 'value': schedule_str, 'health': 'on_track' if p.health_state != 'off_track' else 'off_track', 'notes': 'Milestones tracking on agreed dates'}),
                (0, 0, {'name': 'Risk', 'value': risk_str, 'health': 'at_risk' if open_risks > 2 else 'on_track', 'notes': 'Periodic risk assessment completed'}),
                (0, 0, {'name': 'Overall progress', 'value': f"{p.progress_rate:.1f}%", 'health': 'on_track' if p.progress_rate > 50 else 'at_risk', 'notes': 'Weighted completion rate rollup'}),
            ])
            self.status_line_ids = status_cmds

        ref_date = self.report_date or fields.Date.today()

        # 4. Major Activities / Deliverables Reached Lines (Completed OR Deadline <= report_date)
        deliv_cmds = [(5, 0, 0)] if clear_existing else []
        if not self.deliverable_line_ids or clear_existing:
            target_delivs = p.deliverable_ids.filtered(
                lambda d: (d.progress_rate >= 100.0 or d.state == 'completed')
                or (d.date_deadline and d.date_deadline <= ref_date)
            ).sorted(key=lambda d: (d.date_deadline or date.max, d.id))
            valid_deliv_states = {'draft', 'in_progress', 'at_risk', 'completed', 'cancelled'}
            for d in target_delivs:
                is_done = d.progress_rate >= 100.0 or d.state == 'completed'
                d_state = d.state if d.state in valid_deliv_states else ('completed' if is_done else 'in_progress')
                d_note = (
                    'Delivered and accepted' if is_done
                    else ('Overdue' if d.date_deadline and d.date_deadline < ref_date else 'Due within reporting period')
                )
                deliv_cmds.append((0, 0, {
                    'milestone_id': d.milestone_id.id if d.milestone_id else False,
                    'deliverable_id': d.id,
                    'name': d.name,
                    'date_start': d.date_start,
                    'date_deadline': d.date_deadline,
                    'progress_rate': d.progress_rate,
                    'state': d_state,
                    'notes': d_note,
                }))
            if deliv_cmds:
                self.deliverable_line_ids = deliv_cmds
            elif clear_existing:
                self.deliverable_line_ids = [(5, 0, 0)]

        # 5. Task / Activities Completed Lines (Completed OR Deadline <= report_date)
        task_cmds = [(5, 0, 0)] if clear_existing else []
        if not self.task_line_ids or clear_existing:
            target_tasks = p.task_ids.filtered(
                lambda t: (t.state in ('done', 'completed') or t.progress_rate >= 100.0)
                or (t.date_deadline and t.date_deadline <= ref_date)
            ).sorted(key=lambda t: (t.date_deadline or date.max, t.id))
            valid_task_states = {'pending', 'in_progress', 'blocked', 'done', 'canceled'}
            for t in target_tasks:
                is_done = t.state in ('done', 'completed') or t.progress_rate >= 100.0
                t_state = t.state if t.state in valid_task_states else ('done' if is_done else 'in_progress')
                t_note = (
                    'Completed within schedule' if is_done
                    else ('Overdue' if t.date_deadline and t.date_deadline < ref_date else 'Due within reporting period')
                )
                task_cmds.append((0, 0, {
                    'milestone_id': t.milestone_id.id if t.milestone_id else False,
                    'deliverable_id': t.deliverable_id.id if t.deliverable_id else False,
                    'task_id': t.id,
                    'name': t.name,
                    'user_id': t.user_ids[0].id if t.user_ids else False,
                    'date_start': t.date_start,
                    'date_deadline': t.date_deadline,
                    'progress_rate': t.progress_rate,
                    'state': t_state,
                    'notes': t_note,
                }))
            if task_cmds:
                self.task_line_ids = task_cmds
            elif clear_existing:
                self.task_line_ids = [(5, 0, 0)]

        # 6. Milestones Lines (Reached OR Deadline <= report_date)
        milestone_cmds = [(5, 0, 0)] if clear_existing else []
        if not self.milestone_line_ids or clear_existing:
            milestone_line_model = self.env['pm.project.update.milestone.line']
            note_map = {
                'in_time': "Completed before deadline",
                'on_time': "Completed on deadline",
                'in_schedule': "In schedule",
                'planned': "Planned for future start",
                'delayed': "Delayed / deadline passed",
            }
            target_milestones = p.milestone_ids.filtered(
                lambda m: (m.progress_rate >= 100.0 or m.state == 'completed')
                or (m.date_deadline and m.date_deadline <= ref_date)
            ).sorted(key=lambda m: (m.date_deadline or date.max, m.id))
            for m in target_milestones:
                is_reached = (m.progress_rate >= 100.0 or m.state == 'completed')
                reached_date = m.date_deadline if is_reached and m.date_deadline else (ref_date if is_reached else False)
                delay_status = milestone_line_model._compute_milestone_delay_status(
                    m.date_start, m.date_deadline, reached_date, is_reached, ref_date
                )

                milestone_cmds.append((0, 0, {
                    'milestone_id': m.id,
                    'name': m.name,
                    'date_start': m.date_start,
                    'date_deadline': m.date_deadline,
                    'date_reached': reached_date,
                    'is_reached': is_reached,
                    'delay_status': delay_status,
                    'progress_rate': m.progress_rate,
                    'status_note': note_map.get(delay_status, "In schedule"),
                }))
            if milestone_cmds:
                self.milestone_line_ids = milestone_cmds
            elif clear_existing:
                self.milestone_line_ids = [(5, 0, 0)]

        # 7. Remark
        if not self.remark or clear_existing:
            self.remark = "Project progress remark: Execution is proceeding satisfactorily. No major blockers requiring executive escalation at this time."

        # Governance: Risks (with proper category mapping & score conversion)
        risk_cmds = [(5, 0, 0)] if clear_existing else []
        if not self.risk_line_ids or clear_existing:
            for r in p.risk_ids.filtered(lambda r: getattr(r, 'status', '') != 'closed'):
                cat_code = r.category if getattr(r, 'category', False) in ('technical', 'resource', 'schedule', 'budget', 'external', 'compliance') else 'operational'
                sev_score = getattr(r, 'severity', 1) or 1
                if sev_score >= 15:
                    sev_choice = 'critical'
                elif sev_score >= 9:
                    sev_choice = 'high'
                elif sev_score >= 4:
                    sev_choice = 'medium'
                else:
                    sev_choice = 'low'
                risk_cmds.append((0, 0, {
                    'risk_id': r.id,
                    'name': r.name,
                    'category': cat_code,
                    'severity': sev_choice,
                    'status': r.status or 'open',
                    'mitigation': r.mitigation or 'Ongoing monitoring and control',
                }))
            if risk_cmds:
                self.risk_line_ids = risk_cmds

        # Governance: Challenges (auto-populate blocked tasks as challenges)
        challenge_cmds = [(5, 0, 0)] if clear_existing else []
        if not self.challenge_line_ids or clear_existing:
            blocked_tasks = p.task_ids.filtered(lambda t: t.is_blocked and not t.is_closed)
            for bt in blocked_tasks:
                challenge_cmds.append((0, 0, {
                    'name': f"Operational block on '{bt.name}'",
                    'category': 'dependency',
                    'impact': f"Task progress halted ({int(bt.progress_rate)}%) due to blocking constraints.",
                    'action_plan': 'Expedite blocking dependency resolution and review resource availability.',
                }))
            if challenge_cmds:
                self.challenge_line_ids = challenge_cmds

        # Governance: Issues (auto-populate blocked tasks requiring management decisions)
        issue_cmds = [(5, 0, 0)] if clear_existing else []
        if not self.issue_line_ids or clear_existing:
            blocked_tasks = p.task_ids.filtered(lambda t: t.is_blocked and not t.is_closed)
            for bt in blocked_tasks:
                is_overdue = bt.date_deadline and bt.date_deadline < fields.Date.today()
                issue_cmds.append((0, 0, {
                    'name': f"Blocked Task: {bt.name}",
                    'severity': 'critical' if is_overdue else 'high',
                    'owner_id': bt.user_ids[0].id if bt.user_ids else (p.manager_id.id if p.manager_id else False),
                    'decision_needed': 'Steering committee / PMO decision needed to remove blockers.',
                    'status': 'open',
                }))
            if issue_cmds:
                self.issue_line_ids = issue_cmds

    def action_submit(self):
        for rec in self:
            rec.state = 'submitted'
            if rec.project_id:
                # Freeze snapshot KPIs - preserve user-entered values if provided
                if rec.progress_rate is False or rec.progress_rate is None:
                    rec.progress_rate = rec.project_id.progress_rate
                if not rec.health_state:
                    rec.health_state = rec.project_id.health_state
                if not rec.project_status:
                    rec.project_status = rec.project_id.status
                m_total = len(rec.project_id.milestone_ids)
                m_reached = len(rec.project_id.milestone_ids.filtered(lambda m: m.progress_rate >= 100.0 or m.state == 'completed'))
                rec.milestones_summary = f"{m_reached} / {m_total} reached"
                d_total = len(rec.project_id.deliverable_ids)
                d_reached = len(rec.project_id.deliverable_ids.filtered(lambda d: d.progress_rate >= 100.0 or d.state == 'completed'))
                rec.deliverables_summary = f"{d_reached} / {d_total} reached"
                t_total = len(rec.project_id.task_ids)
                t_reached = len(rec.project_id.task_ids.filtered(lambda t: t.progress_rate >= 100.0 or t.state in ('done', 'completed')))
                rec.tasks_summary = f"{t_reached} / {t_total} reached"
                if rec.health_state:
                    rec.project_id.write({
                        'health_state': rec.health_state,
                        'is_health_manual': True
                    })
            rec.message_post(body=_("Progress report submitted to stakeholders."))

    def action_review(self):
        for rec in self:
            rec.state = 'reviewed'
            rec.message_post(body=_("Progress report marked as reviewed by management."))

    def action_set_draft(self):
        for rec in self:
            rec.state = 'draft'

    def action_open_project(self):
        self.ensure_one()
        if not self.project_id:
            return False
        return {
            'type': 'ir.actions.act_window',
            'name': self.project_id.name or _('Project Details'),
            'res_model': 'pm.project',
            'res_id': self.project_id.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def unlink(self):
        """Soft delete: archive progress update instead of permanent deletion."""
        return self.write({'active': False})


# -------------------------------------------------------------------------
# Sub-Models for the 7 Sections & Governance Tabs
# -------------------------------------------------------------------------

class PmProjectUpdateInfoLine(models.Model):
    _name = 'pm.project.update.info.line'
    _description = 'Project Update Information Line'
    _order = 'id asc'

    update_id = fields.Many2one('pm.project.progress.update', string='Update Report', required=True, ondelete='cascade')
    name = fields.Char(string='Information Line', required=True)


class PmProjectUpdateStatusLine(models.Model):
    _name = 'pm.project.update.status.line'
    _description = 'Overall Project Status Parameter Line'
    _order = 'id asc'

    update_id = fields.Many2one('pm.project.progress.update', string='Update Report', required=True, ondelete='cascade')
    name = fields.Char(string='Parameter', required=True)
    value = fields.Char(string='Status / Value', required=True)
    health = fields.Selection([
        ('on_track', 'On Track'),
        ('at_risk', 'At Risk'),
        ('off_track', 'Off Track'),
        ('on_hold', 'On Hold'),
        ('on_budget', 'On Budget'),
        ('out_of_budget', 'Out of Budget'),
        ('in_scope', 'In Scope'),
        ('out_of_scope', 'Out of Scope'),
        ('progressing', 'Progressing'),
    ], string='Health', default='on_track')
    notes = fields.Char(string='Notes / Assessment')


class PmProjectUpdateDeliverableLine(models.Model):
    _name = 'pm.project.update.deliverable.line'
    _description = 'Deliverables & Major Activities Line'
    _order = 'id asc'

    update_id = fields.Many2one('pm.project.progress.update', string='Update Report', required=True, ondelete='cascade')
    milestone_id = fields.Many2one('pm.milestone', string='Milestone', ondelete='set null')
    deliverable_id = fields.Many2one('pm.deliverable', string='Deliverable', ondelete='set null')
    name = fields.Char(string='Deliverable / Major Activity Title', default='Deliverable')
    date_start = fields.Date(string='Start Date')
    date_deadline = fields.Date(string='Target Deadline')
    progress_rate = fields.Float(string='Progress (%)', default=0.0)
    state = fields.Selection([
        ('draft', 'Planned'),
        ('in_progress', 'In Progress'),
        ('at_risk', 'At Risk'),
        ('completed', 'Completed'),
        ('cancelled', 'Cancelled')
    ], string='Status', default='completed')
    notes = fields.Char(string='Remark')

    @api.onchange('milestone_id')
    def _onchange_milestone_id(self):
        if self.milestone_id and self.deliverable_id and self.deliverable_id.milestone_id != self.milestone_id:
            self.deliverable_id = False

    @api.onchange('deliverable_id')
    def _onchange_deliverable_id(self):
        if self.deliverable_id:
            d = self.deliverable_id
            if d.milestone_id:
                self.milestone_id = d.milestone_id
            self.name = d.name
            self.date_start = d.date_start
            self.date_deadline = d.date_deadline
            self.progress_rate = d.progress_rate
            self.state = d.state if d.state in dict(self._fields['state'].selection) else 'completed'

    def action_view_evidence(self):
        self.ensure_one()
        tc_domain = [('deliverable_id', '=', self.deliverable_id.id)] if self.deliverable_id else [('project_id', '=', self.update_id.project_id.id if self.update_id and self.update_id.project_id else False)]
        if self.env['pm.test.case'].search_count(tc_domain):
            return {
                'name': _('Test Cases & QA Evidence: %s') % (self.name or ''),
                'type': 'ir.actions.act_window',
                'res_model': 'pm.test.case',
                'view_mode': 'list,form',
                'domain': tc_domain,
                'context': {
                    'default_project_id': self.update_id.project_id.id if self.update_id and self.update_id.project_id else False,
                    'default_deliverable_id': self.deliverable_id.id if self.deliverable_id else False,
                },
                'target': 'current',
            }
        return {
            'name': _('Evidence & Documents: %s') % (self.name or ''),
            'type': 'ir.actions.act_window',
            'res_model': 'pm.project.document',
            'view_mode': 'list,form',
            'domain': ['|', ('deliverable_id', '=', self.deliverable_id.id if self.deliverable_id else False),
                            ('project_id', '=', self.update_id.project_id.id if self.update_id and self.update_id.project_id else False)],
            'context': {
                'default_project_id': self.update_id.project_id.id if self.update_id and self.update_id.project_id else False,
                'default_deliverable_id': self.deliverable_id.id if self.deliverable_id else False,
            },
            'target': 'current',
        }

    def action_view_test_cases(self):
        self.ensure_one()
        tc_domain = [('deliverable_id', '=', self.deliverable_id.id)] if self.deliverable_id else [('project_id', '=', self.update_id.project_id.id if self.update_id and self.update_id.project_id else False)]
        return {
            'name': _('Test Cases & Results: %s') % (self.name or ''),
            'type': 'ir.actions.act_window',
            'res_model': 'pm.test.case',
            'view_mode': 'list,form',
            'domain': tc_domain,
            'context': {
                'default_project_id': self.update_id.project_id.id if self.update_id and self.update_id.project_id else False,
                'default_deliverable_id': self.deliverable_id.id if self.deliverable_id else False,
            },
            'target': 'current',
        }



class PmProjectUpdateTaskLine(models.Model):
    _name = 'pm.project.update.task.line'
    _description = 'Completed Task / Activity Line'
    _order = 'id asc'

    update_id = fields.Many2one('pm.project.progress.update', string='Update Report', required=True, ondelete='cascade')
    milestone_id = fields.Many2one('pm.milestone', string='Milestone', ondelete='set null')
    deliverable_id = fields.Many2one('pm.deliverable', string='Deliverable', ondelete='set null')
    task_id = fields.Many2one('pm.task', string='Task', ondelete='set null')
    name = fields.Char(string='Task Name', default='Task')
    user_id = fields.Many2one('res.users', string='Assignee')
    date_start = fields.Date(string='Start Date')
    date_deadline = fields.Date(string='Deadline')
    progress_rate = fields.Float(string='Progress (%)', default=100.0)
    state = fields.Selection([
        ('pending', 'Pending'),
        ('in_progress', 'In Progress'),
        ('blocked', 'Blocked'),
        ('done', 'Done'),
        ('canceled', 'Canceled')
    ], string='State', default='done')
    notes = fields.Char(string='Notes')

    @api.onchange('milestone_id')
    def _onchange_milestone_id(self):
        if self.milestone_id:
            if self.deliverable_id and self.deliverable_id.milestone_id != self.milestone_id:
                self.deliverable_id = False
            if self.task_id and self.task_id.milestone_id != self.milestone_id:
                self.task_id = False

    @api.onchange('deliverable_id')
    def _onchange_deliverable_id(self):
        if self.deliverable_id:
            if self.deliverable_id.milestone_id:
                self.milestone_id = self.deliverable_id.milestone_id
            if self.task_id and self.task_id.deliverable_id != self.deliverable_id:
                self.task_id = False

    @api.onchange('task_id')
    def _onchange_task_id(self):
        if self.task_id:
            t = self.task_id
            if t.milestone_id:
                self.milestone_id = t.milestone_id
            if t.deliverable_id:
                self.deliverable_id = t.deliverable_id
            self.name = t.name
            self.user_id = t.user_ids[0].id if t.user_ids else False
            self.date_start = t.date_start
            self.date_deadline = t.date_deadline
            self.progress_rate = t.progress_rate
            self.state = t.state if t.state in dict(self._fields['state'].selection) else 'done'


class PmProjectUpdateMilestoneLine(models.Model):
    _name = 'pm.project.update.milestone.line'
    _description = 'Milestone Line with Delay Tracking'
    _order = 'id asc'

    update_id = fields.Many2one('pm.project.progress.update', string='Update Report', required=True, ondelete='cascade')
    milestone_id = fields.Many2one('pm.milestone', string='Milestone', ondelete='set null')
    name = fields.Char(string='Milestone Phase', required=True)
    date_start = fields.Date(string='Start Date')
    date_deadline = fields.Date(string='Due Date')
    date_reached = fields.Date(string='Reached On')
    is_reached = fields.Boolean(string='Reached', default=False)
    delay_status = fields.Selection([
        ('in_time', 'In Time 🟢'),
        ('on_time', 'On Time 🟢'),
        ('in_schedule', 'In Schedule 🔵'),
        ('planned', 'Planned ⏳'),
        ('delayed', 'Delayed 🔴'),
    ], string='Schedule Status', default='in_schedule')
    progress_rate = fields.Float(string='Progress (%)', default=0.0)
    status_note = fields.Char(string='Notes / Remark')

    @api.model
    def _compute_milestone_delay_status(self, date_start, date_deadline, date_reached, is_reached, ref_date=None):
        ref = ref_date or fields.Date.today()
        if is_reached:
            if date_deadline and date_reached:
                if date_reached < date_deadline:
                    return 'in_time'
                if date_reached > date_deadline:
                    return 'delayed'
                return 'on_time'
            return 'on_time'
        if date_deadline and date_deadline < ref:
            return 'delayed'
        if date_start and date_start > ref:
            return 'planned'
        return 'in_schedule'

    @api.onchange('milestone_id')
    def _onchange_milestone_id(self):
        if self.milestone_id:
            m = self.milestone_id
            ref = (self.update_id.report_date if self.update_id else False) or fields.Date.today()
            self.name = m.name
            self.date_start = m.date_start
            self.date_deadline = m.date_deadline
            self.progress_rate = m.progress_rate
            is_reached = (m.progress_rate >= 100.0 or m.state == 'completed')
            self.is_reached = is_reached
            self.date_reached = m.date_deadline if is_reached and m.date_deadline else (ref if is_reached else False)
            self.delay_status = self._compute_milestone_delay_status(
                self.date_start, self.date_deadline, self.date_reached, self.is_reached, ref
            )

    @api.onchange('date_start', 'date_deadline', 'date_reached', 'is_reached')
    def _onchange_delay_calculation(self):
        for rec in self:
            ref = (rec.update_id.report_date if rec.update_id else False) or fields.Date.today()
            rec.delay_status = rec._compute_milestone_delay_status(
                rec.date_start, rec.date_deadline, rec.date_reached, rec.is_reached, ref
            )

    def action_view_evidence(self):
        self.ensure_one()
        tc_domain = [('milestone_id', '=', self.milestone_id.id)] if self.milestone_id else [('project_id', '=', self.update_id.project_id.id if self.update_id and self.update_id.project_id else False)]
        if self.env['pm.test.case'].search_count(tc_domain):
            return {
                'name': _('Test Cases & QA Evidence: %s') % (self.name or ''),
                'type': 'ir.actions.act_window',
                'res_model': 'pm.test.case',
                'view_mode': 'list,form',
                'domain': tc_domain,
                'context': {
                    'default_project_id': self.update_id.project_id.id if self.update_id and self.update_id.project_id else False,
                    'default_milestone_id': self.milestone_id.id if self.milestone_id else False,
                },
                'target': 'current',
            }
        return {
            'name': _('Evidence & Documents: %s') % (self.name or ''),
            'type': 'ir.actions.act_window',
            'res_model': 'pm.project.document',
            'view_mode': 'list,form',
            'domain': ['|', ('milestone_id', '=', self.milestone_id.id if self.milestone_id else False),
                            ('project_id', '=', self.update_id.project_id.id if self.update_id and self.update_id.project_id else False)],
            'context': {
                'default_project_id': self.update_id.project_id.id if self.update_id and self.update_id.project_id else False,
                'default_milestone_id': self.milestone_id.id if self.milestone_id else False,
            },
            'target': 'current',
        }

    def action_view_test_cases(self):
        self.ensure_one()
        tc_domain = [('milestone_id', '=', self.milestone_id.id)] if self.milestone_id else [('project_id', '=', self.update_id.project_id.id if self.update_id and self.update_id.project_id else False)]
        return {
            'name': _('Test Cases & Results: %s') % (self.name or ''),
            'type': 'ir.actions.act_window',
            'res_model': 'pm.test.case',
            'view_mode': 'list,form',
            'domain': tc_domain,
            'context': {
                'default_project_id': self.update_id.project_id.id if self.update_id and self.update_id.project_id else False,
                'default_milestone_id': self.milestone_id.id if self.milestone_id else False,
            },
            'target': 'current',
        }



class PmProjectUpdateRiskLine(models.Model):
    _name = 'pm.project.update.risk.line'
    _description = 'Project Update Identified Risk Line'
    _order = 'id asc'

    update_id = fields.Many2one('pm.project.progress.update', string='Update Report', required=True, ondelete='cascade')
    risk_id = fields.Many2one('pm.project.risk', string='Project Risk', ondelete='set null')
    name = fields.Char(string='Risk Description', required=True)
    category = fields.Selection([
        ('technical', 'Technical / Architecture'),
        ('resource', 'Resource / Staffing'),
        ('schedule', 'Schedule / Timeline'),
        ('budget', 'Budget / Cost'),
        ('external', 'External / Vendor'),
        ('compliance', 'Regulatory & Compliance'),
        ('operational', 'Operational & Process'),
    ], string='Category', default='operational')
    severity = fields.Selection([
        ('low', 'Low'),
        ('medium', 'Medium'),
        ('high', 'High'),
        ('critical', 'Critical')
    ], string='Severity', default='medium')
    status = fields.Selection([
        ('open', 'Open'),
        ('mitigating', 'Mitigating'),
        ('watchlist', 'Watchlist'),
        ('closed', 'Closed')
    ], string='Status', default='open')
    mitigation = fields.Char(string='Mitigation Strategy')

    @api.onchange('risk_id')
    def _onchange_risk_id(self):
        if self.risk_id:
            r = self.risk_id
            self.name = r.name
            if r.category and r.category in dict(self._fields['category'].selection):
                self.category = r.category
            else:
                self.category = 'operational'
            sev_score = getattr(r, 'severity', 1) or 1
            if sev_score >= 15:
                self.severity = 'critical'
            elif sev_score >= 9:
                self.severity = 'high'
            elif sev_score >= 4:
                self.severity = 'medium'
            else:
                self.severity = 'low'
            self.status = r.status if r.status in dict(self._fields['status'].selection) else 'open'
            self.mitigation = r.mitigation or 'Ongoing monitoring and control'


class PmProjectUpdateChallengeLine(models.Model):
    _name = 'pm.project.update.challenge.line'
    _description = 'Project Update Challenge Line'
    _order = 'id asc'

    update_id = fields.Many2one('pm.project.progress.update', string='Update Report', required=True, ondelete='cascade')
    name = fields.Char(string='Challenge Description', required=True)
    category = fields.Selection([
        ('operational', 'Operational & Process'),
        ('technical', 'Technical & Infrastructure'),
        ('resource', 'Resource & Skill Shortage'),
        ('dependency', 'Dependency & External Blocker'),
        ('schedule', 'Schedule & Timeline Pressure'),
        ('procurement', 'Procurement & Logistics'),
        ('governance', 'Governance & Stakeholder'),
    ], string='Category', default='operational')
    impact = fields.Char(string='Impact on Project')
    action_plan = fields.Char(string='Action Plan / Resolution')


class PmProjectUpdateIssueLine(models.Model):
    _name = 'pm.project.update.issue.line'
    _description = 'Project Update Issue Line'
    _order = 'id asc'

    update_id = fields.Many2one('pm.project.progress.update', string='Update Report', required=True, ondelete='cascade')
    name = fields.Char(string='Issue Description', required=True)
    severity = fields.Selection([
        ('low', 'Low'),
        ('medium', 'Medium'),
        ('high', 'High'),
        ('critical', 'Critical')
    ], string='Severity', default='medium')
    owner_id = fields.Many2one('res.users', string='Owner')
    decision_needed = fields.Char(string='Decision / Action Needed')
    status = fields.Selection([
        ('open', 'Open'),
        ('in_progress', 'In Progress'),
        ('resolved', 'Resolved')
    ], string='Status', default='open')
