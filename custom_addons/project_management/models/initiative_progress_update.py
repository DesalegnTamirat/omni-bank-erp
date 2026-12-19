# -*- coding: utf-8 -*-
from datetime import date
from markupsafe import Markup
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class PmInitiativeProgressUpdate(models.Model):
    _name = 'pm.initiative.progress.update'
    _description = 'Initiative Periodic Progress Update'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'report_date desc, id desc'

    name = fields.Char(string='Report Title', required=True, tracking=True)
    initiative_id = fields.Many2one(
        'pm.initiative', string='Initiative', required=True, ondelete='cascade', tracking=True
    )
    report_type = fields.Selection([
        ('weekly', 'Weekly Update'),
        ('bi_weekly', 'Bi-Weekly Update'),
        ('monthly', 'Monthly Update'),
        ('quarterly', 'Quarterly Update'),
        ('annual', 'Annual Update'),
    ], string='Report Frequency', default='weekly', required=True, tracking=True)
    report_date = fields.Date(
        string='Report Date', default=fields.Date.context_today, required=True, tracking=True
    )
    date_from = fields.Date(string='Period Start', tracking=True)
    date_to = fields.Date(string='Period End', tracking=True)

    @api.model
    def _get_work_unit_selection(self):
        return self.env['pm.project.risk']._get_work_unit_selection()

    initiative_owner = fields.Selection(
        selection='_get_work_unit_selection',
        string='Initiative Owner',
        compute='_compute_initiative_owner',
        store=True,
        readonly=False,
        tracking=True,
    )
    health_state = fields.Selection([
        ('on_track', 'On Track'),
        ('at_risk', 'At Risk'),
        ('off_track', 'Off Track'),
        ('on_hold', 'On Hold'),
        ('done', 'Done'),
    ], string='Health Status', store=True, readonly=False, tracking=True)
    progress_rate = fields.Float(string='Current Progress (%)', store=True, readonly=False, tracking=True)
    projects_summary = fields.Char(string='Projects (Reached/Total)', store=True)
    initiative_date_start = fields.Date(string='Initiative Start', store=True)
    initiative_date_end = fields.Date(string='Initiative End', store=True)
    active = fields.Boolean(string='Active', default=True)

    # Sections
    info_line_ids = fields.One2many(
        'pm.initiative.update.info.line', 'update_id', string='Initiative Information Lines'
    )
    description = fields.Html(string='Description')
    in_scope = fields.Html(string='In Scope')
    out_of_scope = fields.Html(string='Out of Scope')
    key_deliverables_note = fields.Html(string='Key Deliverables')
    executive_summary = fields.Text(
        string='Executive Summary',
        help='High-level narrative of initiative trajectory, key accomplishments, and current status.',
    )
    status_line_ids = fields.One2many(
        'pm.initiative.update.status.line', 'update_id', string='Overall Initiative Status Lines'
    )
    project_line_ids = fields.One2many(
        'pm.initiative.update.project.line', 'update_id', string='Projects Reached'
    )
    kpi_line_ids = fields.One2many(
        'pm.initiative.update.kpi.line', 'update_id', string='Performance & Measurement'
    )
    benefit_line_ids = fields.One2many(
        'pm.initiative.update.benefit.line', 'update_id', string='Expected Benefits'
    )
    remark = fields.Text(
        string='Remark',
        help='Overall initiative progress remarks, key decisions needed, or executive follow-up.',
    )

    # Governance Tabs
    risk_line_ids = fields.One2many(
        'pm.initiative.update.risk.line', 'update_id', string='Identified Risks'
    )
    challenge_line_ids = fields.One2many(
        'pm.initiative.update.challenge.line', 'update_id', string='Challenges'
    )
    issue_line_ids = fields.One2many(
        'pm.initiative.update.issue.line', 'update_id', string='Issues'
    )

    consolidated_preview_html = fields.Html(
        string='Consolidated One-Page Preview',
        compute='_compute_consolidated_preview_html',
        help='Dynamically rendered executive one-page briefing incorporating all initiative sections and governance.',
    )

    state = fields.Selection([
        ('draft', 'Draft'),
        ('submitted', 'Submitted / Shared'),
        ('reviewed', 'Reviewed by Stakeholders'),
    ], string='Status', default='draft', tracking=True)

    @api.constrains('project_line_ids', 'risk_line_ids')
    def _check_duplicate_lines(self):
        checks = [
            ('project_line_ids', 'project_id', _('Project')),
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
                                _("Duplicate %s '%s' cannot be added twice to the same Initiative Progress Update.")
                                % (label, target.display_name)
                            )
                        seen.add(target.id)

    @api.depends('initiative_id')
    def _compute_initiative_owner(self):
        for rec in self:
            if rec.initiative_id and not rec.initiative_owner:
                rec.initiative_owner = rec.initiative_id.initiative_owner

    def _build_report_title(self, initiative, report_date=None):
        dt = fields.Date.to_date(report_date) if report_date else fields.Date.today()
        prefix = (initiative.name or '').strip() if initiative else ''
        date_str = dt.strftime('%d-%m-%Y')
        return f"{prefix} Progress update as on {date_str}".strip()

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        initiative_id = res.get('initiative_id') or self.env.context.get('default_initiative_id')
        if initiative_id:
            init = self.env['pm.initiative'].browse(initiative_id)
            if init.exists():
                if 'health_state' in fields_list and 'health_state' not in res:
                    res['health_state'] = init.health_state or 'on_track'
                if 'progress_rate' in fields_list and 'progress_rate' not in res:
                    res['progress_rate'] = init.progress_rate or 0.0
                if 'initiative_owner' in fields_list and 'initiative_owner' not in res:
                    res['initiative_owner'] = init.initiative_owner or False
                if 'initiative_date_start' in fields_list and 'initiative_date_start' not in res:
                    res['initiative_date_start'] = init.date_start
                if 'initiative_date_end' in fields_list and 'initiative_date_end' not in res:
                    res['initiative_date_end'] = init.date_end
                if 'projects_summary' in fields_list and 'projects_summary' not in res:
                    p_total = len(init.project_ids)
                    p_reached = len(init.project_ids.filtered(lambda p: p.progress_rate >= 100.0 or p.status == 'completed'))
                    res['projects_summary'] = f"{p_reached} / {p_total} reached"
        return res

    @api.onchange('initiative_id', 'report_date')
    def _onchange_initiative_id_title(self):
        for rec in self:
            if rec.initiative_id:
                if not rec.name or 'Progress update as on' in rec.name:
                    rec.name = rec._build_report_title(rec.initiative_id, rec.report_date)

    @api.onchange('report_date')
    def _onchange_report_date_lines(self):
        if self.initiative_id and not self._origin.id:
            self._populate_lines_from_initiative(self.initiative_id, clear_existing=True)

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('initiative_id'):
                init = self.env['pm.initiative'].browse(vals['initiative_id'])
                if not vals.get('name'):
                    vals['name'] = self._build_report_title(init, vals.get('report_date'))
                if not vals.get('date_from'):
                    vals['date_from'] = fields.Date.today().replace(day=1)
                if not vals.get('date_to'):
                    vals['date_to'] = fields.Date.today()
                if 'initiative_owner' not in vals:
                    vals['initiative_owner'] = init.initiative_owner or False
                if 'health_state' not in vals or not vals.get('health_state'):
                    vals['health_state'] = init.health_state or 'on_track'
                if 'progress_rate' not in vals or vals.get('progress_rate') is None:
                    vals['progress_rate'] = init.progress_rate or 0.0
                if 'initiative_date_start' not in vals:
                    vals['initiative_date_start'] = init.date_start
                if 'initiative_date_end' not in vals:
                    vals['initiative_date_end'] = init.date_end
                if 'projects_summary' not in vals:
                    p_total = len(init.project_ids)
                    p_reached = len(init.project_ids.filtered(lambda p: p.progress_rate >= 100.0 or p.status == 'completed'))
                    vals['projects_summary'] = f"{p_reached} / {p_total} reached"

        records = super().create(vals_list)
        for rec in records:
            if not rec.info_line_ids and rec.initiative_id:
                rec._populate_lines_from_initiative(rec.initiative_id)
        return records

    @api.onchange('initiative_id')
    def _onchange_initiative_id(self):
        if not self.initiative_id:
            return
        init = self.initiative_id
        if not self.name or 'Progress update as on' in self.name:
            self.name = self._build_report_title(init, self.report_date)

        if not self.date_from:
            self.date_from = fields.Date.today().replace(day=1)
        if not self.date_to:
            self.date_to = fields.Date.today()

        self.initiative_owner = init.initiative_owner
        if not self.health_state or not self._origin.id:
            self.health_state = init.health_state or 'on_track'
        if not self.progress_rate or not self._origin.id:
            self.progress_rate = init.progress_rate or 0.0
        self.initiative_date_start = init.date_start
        self.initiative_date_end = init.date_end

        p_total = len(init.project_ids)
        p_reached = len(init.project_ids.filtered(lambda p: p.progress_rate >= 100.0 or p.status == 'completed'))
        self.projects_summary = f"{p_reached} / {p_total} reached"

        self._populate_lines_from_initiative(init, clear_existing=not bool(self._origin.id))

    def action_refresh_from_initiative(self):
        self.ensure_one()
        if not self.initiative_id:
            return
        init = self.initiative_id
        self.initiative_owner = init.initiative_owner
        self.health_state = init.health_state
        self.progress_rate = init.progress_rate
        self.initiative_date_start = init.date_start
        self.initiative_date_end = init.date_end

        p_total = len(init.project_ids)
        p_reached = len(init.project_ids.filtered(lambda p: p.progress_rate >= 100.0 or p.status == 'completed'))
        self.projects_summary = f"{p_reached} / {p_total} reached"

        self._populate_lines_from_initiative(init, clear_existing=True)

    def _populate_lines_from_initiative(self, init, clear_existing=False):
        ref_date = self.report_date or fields.Date.today()
        start_str = init.date_start.strftime('%d/%m/%Y') if init.date_start else 'N/A'
        end_str = init.date_end.strftime('%d/%m/%Y') if init.date_end else 'N/A'
        timeline_str = f"{start_str} to {end_str}"

        rep_from = self.date_from.strftime('%d/%m/%Y') if self.date_from else 'N/A'
        rep_to = self.date_to.strftime('%d/%m/%Y') if self.date_to else 'N/A'
        reporting_period_str = f"{rep_from} to {rep_to}"
        report_date_str = self.report_date.strftime('%d/%m/%Y') if self.report_date else fields.Date.today().strftime('%d/%m/%Y')

        owner_dict = dict(self._get_work_unit_selection())
        owner_str = owner_dict.get(init.initiative_owner, 'Unassigned') if init.initiative_owner else 'Unassigned'
        issue_str = init.strategic_issue_id.name if init.strategic_issue_id else 'N/A'
        obj_str = ', '.join(init.strategic_objective_ids.mapped('name')) if init.strategic_objective_ids else 'N/A'
        src_str = ', '.join(init.strategic_source_ids.mapped('name')) if init.strategic_source_ids else 'N/A'
        health_dict = dict(init._fields['health_state'].selection)
        health_str = health_dict.get(init.health_state, init.health_state or 'On Track')
        state_dict = dict(init._fields['state'].selection)
        state_str = state_dict.get(init.state, init.state or 'Draft')

        # 1. Initiative Information Lines
        info_cmds = [(5, 0, 0)] if clear_existing else []
        if not self.info_line_ids or clear_existing:
            info_cmds.extend([
                (0, 0, {'name': f"Initiative Name: {init.name or 'N/A'}"}),
                (0, 0, {'name': f"Strategic Issue: {issue_str}"}),
                (0, 0, {'name': f"Strategic Objectives: {obj_str}"}),
                (0, 0, {'name': f"Strategic Sources: {src_str}"}),
                (0, 0, {'name': f"Initiative Owner: {owner_str}"}),
                (0, 0, {'name': f"Initiative Timeline: {timeline_str}"}),
                (0, 0, {'name': f"Reporting Period: {reporting_period_str}"}),
                (0, 0, {'name': f"Report Date: {report_date_str}"}),
            ])
            self.info_line_ids = info_cmds

        # 1b. Initiative Charter Snapshot (Description, In Scope, Out of Scope, Key Deliverables)
        if not self.description or clear_existing:
            self.description = init.description or False
        if not self.in_scope or clear_existing:
            self.in_scope = init.in_scope or False
        if not self.out_of_scope or clear_existing:
            self.out_of_scope = init.out_of_scope or False
        if not self.key_deliverables_note or clear_existing:
            self.key_deliverables_note = init.key_deliverables_note or False

        # 2. Executive Summary
        if not self.executive_summary or clear_existing:
            self.executive_summary = (
                f"Initiative execution is currently {health_str.upper()} with an overall progress rate of "
                f"{init.progress_rate:.1f}% across {len(init.project_ids)} aligned project(s)."
            )

        # 3. Overall Initiative Status Lines
        all_projects = init.project_ids
        all_risks = all_projects.mapped('risk_ids')
        open_risks = len(all_risks.filtered(lambda r: r.status != 'closed'))
        risk_str = f"{open_risks} active / {len(all_risks)} total risks" if all_risks else "No major risks logged"
        p_reached = len(all_projects.filtered(lambda p: p.progress_rate >= 100.0 or p.status == 'completed'))

        status_cmds = [(5, 0, 0)] if clear_existing else []
        if not self.status_line_ids or clear_existing:
            status_cmds.extend([
                (0, 0, {'name': 'Scope', 'value': state_str, 'health': 'in_scope', 'notes': 'Initiative scope and strategic alignment active'}),
                (0, 0, {'name': 'Schedule / Timeline', 'value': timeline_str, 'health': 'on_track' if init.health_state != 'off_track' else 'off_track', 'notes': 'Aligned project schedules monitored'}),
                (0, 0, {'name': 'Projects Execution', 'value': f"{p_reached} / {len(all_projects)} reached", 'health': 'progressing', 'notes': 'Weighted project execution rollup'}),
                (0, 0, {'name': 'Risk', 'value': risk_str, 'health': 'at_risk' if open_risks > 2 else 'on_track', 'notes': 'Cross-project risk register review'}),
                (0, 0, {'name': 'Overall progress', 'value': f"{init.progress_rate:.1f}%", 'health': 'on_track' if init.progress_rate > 50 else 'at_risk', 'notes': 'Weighted project contribution rollup'}),
            ])
            self.status_line_ids = status_cmds

        # 4. Projects Reached / Tracked (Completed OR date_end <= report_date)
        proj_cmds = [(5, 0, 0)] if clear_existing else []
        if not self.project_line_ids or clear_existing:
            proj_line_model = self.env['pm.initiative.update.project.line']
            note_map = {
                'in_time': 'Completed before deadline',
                'on_time': 'Completed on deadline',
                'in_schedule': 'In schedule',
                'planned': 'Planned for future start',
                'delayed': 'Delayed / deadline passed',
            }
            target_projects = all_projects.filtered(
                lambda p: (p.progress_rate >= 100.0 or p.status == 'completed')
                or (p.date_end and p.date_end <= ref_date)
            ).sorted(key=lambda p: (p.date_end or date.max, p.id))
            for p in target_projects:
                is_reached = (p.progress_rate >= 100.0 or p.status == 'completed')
                reached_date = p.date_end if is_reached and p.date_end else (ref_date if is_reached else False)
                delay_status = proj_line_model._compute_project_delay_status(
                    p.date_start, p.date_end, reached_date, is_reached, ref_date
                )
                proj_cmds.append((0, 0, {
                    'project_id': p.id,
                    'name': p.name,
                    'manager_id': p.manager_id.id if p.manager_id else False,
                    'initiative_weight': p.initiative_weight,
                    'date_start': p.date_start,
                    'date_end': p.date_end,
                    'date_reached': reached_date,
                    'is_reached': is_reached,
                    'delay_status': delay_status,
                    'progress_rate': p.progress_rate,
                    'status_note': note_map.get(delay_status, 'In schedule'),
                }))
            if proj_cmds:
                self.project_line_ids = proj_cmds
            elif clear_existing:
                self.project_line_ids = [(5, 0, 0)]

        # 5. Performance & Measurement (KPIs)
        kpi_cmds = [(5, 0, 0)] if clear_existing else []
        if not self.kpi_line_ids or clear_existing:
            for k in init.kpi_ids:
                kpi_cmds.append((0, 0, {
                    'name': k.name,
                    'target': k.target,
                    'actual_value': '',
                    'status': 'on_track',
                    'remark': k.remark or '',
                }))
            if kpi_cmds:
                self.kpi_line_ids = kpi_cmds
            elif clear_existing:
                self.kpi_line_ids = [(5, 0, 0)]

        # 6. Expected Benefits
        ben_cmds = [(5, 0, 0)] if clear_existing else []
        if not self.benefit_line_ids or clear_existing:
            for b in init.benefit_ids:
                ben_cmds.append((0, 0, {
                    'name': b.name,
                    'benefit_type': b.benefit_type,
                    'baseline': b.baseline,
                    'target': b.target,
                    'realization_date': b.realization_date,
                    'status': 'pending',
                    'remark': b.remark or '',
                }))
            if ben_cmds:
                self.benefit_line_ids = ben_cmds
            elif clear_existing:
                self.benefit_line_ids = [(5, 0, 0)]

        # 7. Remark
        if not self.remark or clear_existing:
            self.remark = "Initiative progress remark: Execution across aligned projects is progressing satisfactorily."

        # Governance: Risks across aligned projects
        risk_cmds = [(5, 0, 0)] if clear_existing else []
        if not self.risk_line_ids or clear_existing:
            for r in all_risks.filtered(lambda r: r.status != 'closed'):
                cat_code = r.category if r.category in ('technical', 'resource', 'schedule', 'budget', 'external', 'compliance') else 'operational'
                sev_score = r.severity or 1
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
            elif clear_existing:
                self.risk_line_ids = [(5, 0, 0)]

        # Governance: Challenges (blocked tasks across aligned projects)
        all_blocked = all_projects.mapped('task_ids').filtered(lambda t: t.is_blocked and not t.is_closed)
        challenge_cmds = [(5, 0, 0)] if clear_existing else []
        if not self.challenge_line_ids or clear_existing:
            for bt in all_blocked:
                challenge_cmds.append((0, 0, {
                    'name': f"[{bt.project_id.short_name or bt.project_id.name}] {bt.name}",
                    'category': 'dependency',
                    'impact': f"Task progress halted ({int(bt.progress_rate)}%) due to blocking constraints.",
                    'action_plan': 'Expedite blocking dependency resolution and review resource availability.',
                }))
            if challenge_cmds:
                self.challenge_line_ids = challenge_cmds
            elif clear_existing:
                self.challenge_line_ids = [(5, 0, 0)]

        # Governance: Issues (blocked tasks requiring executive escalation)
        issue_cmds = [(5, 0, 0)] if clear_existing else []
        if not self.issue_line_ids or clear_existing:
            for bt in all_blocked:
                is_overdue = bt.date_deadline and bt.date_deadline < ref_date
                issue_cmds.append((0, 0, {
                    'name': f"[{bt.project_id.short_name or bt.project_id.name}] Blocked Task: {bt.name}",
                    'severity': 'critical' if is_overdue else 'high',
                    'owner_id': bt.user_ids[0].id if bt.user_ids else (bt.project_id.manager_id.id if bt.project_id.manager_id else False),
                    'decision_needed': 'Steering committee / PMO decision needed to remove blockers.',
                    'status': 'open',
                }))
            if issue_cmds:
                self.issue_line_ids = issue_cmds
            elif clear_existing:
                self.issue_line_ids = [(5, 0, 0)]

    @api.depends(
        'info_line_ids', 'description', 'in_scope', 'out_of_scope', 'key_deliverables_note',
        'executive_summary', 'status_line_ids', 'project_line_ids',
        'kpi_line_ids', 'benefit_line_ids', 'remark', 'risk_line_ids', 'challenge_line_ids', 'issue_line_ids'
    )
    def _compute_consolidated_preview_html(self):
        for rec in self:
            parts = ['<div style="font-family: inherit; font-size: 13.5px; line-height: 1.6; color: #212529; padding: 10px 15px;">']

            # 1. Initiative Information
            parts.append('<h4 style="font-weight: 700; color: #0d6efd; margin-top: 10px; margin-bottom: 8px; border-bottom: 2px solid #0d6efd; padding-bottom: 4px;">1. Initiative Information</h4>')
            if rec.info_line_ids:
                parts.append('<ul style="margin: 4px 0 12px 20px; padding: 0;">')
                for line in rec.info_line_ids:
                    parts.append(f'<li style="margin-bottom: 3px;">{Markup.escape(line.name)}</li>')
                parts.append('</ul>')
            else:
                parts.append('<p style="color: #6c757d; margin-left: 20px;"><em>No initiative information lines specified.</em></p>')

            # 2. Description
            parts.append('<h4 style="font-weight: 700; color: #0d6efd; margin-top: 15px; margin-bottom: 8px; border-bottom: 2px solid #0d6efd; padding-bottom: 4px;">2. Description</h4>')
            if rec.description:
                parts.append(f'<div style="background-color: #f8f9fa; border-left: 4px solid #6c757d; padding: 8px 12px; margin-bottom: 12px;">{rec.description}</div>')
            else:
                parts.append('<p style="color: #6c757d; margin-left: 20px;"><em>No description entered.</em></p>')

            # 3. Scope & Key Deliverables
            parts.append('<h4 style="font-weight: 700; color: #0d6efd; margin-top: 15px; margin-bottom: 8px; border-bottom: 2px solid #0d6efd; padding-bottom: 4px;">3. Scope &amp; Key Deliverables</h4>')
            parts.append('<div style="margin-bottom: 12px;">')
            parts.append('<p style="margin: 4px 0;"><strong>In Scope:</strong></p>')
            parts.append(f'<div style="background-color: #f8f9fa; border-left: 4px solid #198754; padding: 6px 12px; margin-bottom: 8px;">{rec.in_scope or "<em>Not specified.</em>"}</div>')
            parts.append('<p style="margin: 4px 0;"><strong>Out of Scope:</strong></p>')
            parts.append(f'<div style="background-color: #f8f9fa; border-left: 4px solid #dc3545; padding: 6px 12px; margin-bottom: 8px;">{rec.out_of_scope or "<em>Not specified.</em>"}</div>')
            parts.append('<p style="margin: 4px 0;"><strong>Key Deliverables:</strong></p>')
            parts.append(f'<div style="background-color: #f8f9fa; border-left: 4px solid #0d6efd; padding: 6px 12px; margin-bottom: 8px;">{rec.key_deliverables_note or "<em>Not specified.</em>"}</div>')
            parts.append('</div>')

            # 4. Executive Summary
            parts.append('<h4 style="font-weight: 700; color: #0d6efd; margin-top: 15px; margin-bottom: 8px; border-bottom: 2px solid #0d6efd; padding-bottom: 4px;">4. Executive Summary</h4>')
            if rec.executive_summary:
                parts.append(f'<div style="background-color: #f8f9fa; border-left: 4px solid #0d6efd; padding: 8px 12px; margin-bottom: 12px; white-space: pre-wrap;">{Markup.escape(rec.executive_summary)}</div>')
            else:
                parts.append('<p style="color: #6c757d; margin-left: 20px;"><em>No executive summary entered.</em></p>')

            # 3. Overall Initiative Status
            parts.append('<h4 style="font-weight: 700; color: #0d6efd; margin-top: 15px; margin-bottom: 8px; border-bottom: 2px solid #0d6efd; padding-bottom: 4px;">3. Overall Initiative Status</h4>')
            if rec.status_line_ids:
                parts.append('<table style="width: 100%; border-collapse: collapse; margin-bottom: 12px; font-size: 13px;">')
                parts.append('<tr style="background-color: #e9ecef;"><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Parameter</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Status / Value</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Health</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Notes</th></tr>')
                for s in rec.status_line_ids:
                    if s.health in ('on_track', 'on_budget', 'in_scope'):
                        color = '#198754'
                    elif s.health == 'at_risk':
                        color = '#ffc107'
                    elif s.health in ('off_track', 'out_of_budget', 'out_of_scope'):
                        color = '#dc3545'
                    elif s.health == 'progressing':
                        color = '#0d6efd'
                    else:
                        color = '#6c757d'
                    health_label = dict(s._fields['health'].selection).get(s.health, s.health or '')
                    parts.append(f'<tr><td style="border: 1px solid #dee2e6; padding: 6px 10px; font-weight: bold;">{Markup.escape(s.name)}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{Markup.escape(s.value or "")}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px; color: {color}; font-weight: bold;">{Markup.escape(health_label)}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{Markup.escape(s.notes or "")}</td></tr>')
                parts.append('</table>')
            else:
                parts.append('<p style="color: #6c757d; margin-left: 20px;"><em>No status parameters recorded.</em></p>')

            # 4. Projects Reached
            parts.append('<h4 style="font-weight: 700; color: #0d6efd; margin-top: 15px; margin-bottom: 8px; border-bottom: 2px solid #0d6efd; padding-bottom: 4px;">4. Projects Reached</h4>')
            if rec.project_line_ids:
                parts.append('<table style="width: 100%; border-collapse: collapse; margin-bottom: 12px; font-size: 13px;">')
                parts.append('<tr style="background-color: #e9ecef;"><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Project</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Weight (%)</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Start Date</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Due Date</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Progress</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Schedule Status</th></tr>')
                status_colors = {
                    'in_time': '#198754',
                    'on_time': '#198754',
                    'in_schedule': '#0d6efd',
                    'planned': '#6c757d',
                    'delayed': '#dc3545',
                }
                for pl in rec.project_line_ids:
                    p_title = pl.project_id.name if pl.project_id else (pl.name or '-')
                    p_start = pl.date_start.strftime('%d/%m/%Y') if pl.date_start else 'N/A'
                    p_end = pl.date_end.strftime('%d/%m/%Y') if pl.date_end else 'N/A'
                    d_label = dict(pl._fields['delay_status'].selection).get(pl.delay_status, pl.delay_status or '')
                    d_color = status_colors.get(pl.delay_status, '#0d6efd')
                    parts.append(f'<tr><td style="border: 1px solid #dee2e6; padding: 6px 10px; font-weight: bold;">{Markup.escape(p_title)}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{pl.initiative_weight:.1f}%</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{p_start}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{p_end}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{pl.progress_rate:.0f}%</td><td style="border: 1px solid #dee2e6; padding: 6px 10px; color: {d_color}; font-weight: bold;">{Markup.escape(d_label)}</td></tr>')
                parts.append('</table>')
            else:
                parts.append('<p style="color: #6c757d; margin-left: 20px;"><em>No projects due or completed for this period.</em></p>')

            # 5. Performance & Measurement (KPIs)
            parts.append('<h4 style="font-weight: 700; color: #0d6efd; margin-top: 15px; margin-bottom: 8px; border-bottom: 2px solid #0d6efd; padding-bottom: 4px;">5. Performance &amp; Measurement (KPIs)</h4>')
            if rec.kpi_line_ids:
                parts.append('<table style="width: 100%; border-collapse: collapse; margin-bottom: 12px; font-size: 13px;">')
                parts.append('<tr style="background-color: #e9ecef;"><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">KPI</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Target</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Actual</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Status</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Remark</th></tr>')
                for k in rec.kpi_line_ids:
                    k_stat = dict(k._fields['status'].selection).get(k.status, k.status or '')
                    parts.append(f'<tr><td style="border: 1px solid #dee2e6; padding: 6px 10px; font-weight: bold;">{Markup.escape(k.name)}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{Markup.escape(k.target or "-")}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{Markup.escape(k.actual_value or "-")}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{Markup.escape(k_stat)}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{Markup.escape(k.remark or "-")}</td></tr>')
                parts.append('</table>')
            else:
                parts.append('<p style="color: #6c757d; margin-left: 20px;"><em>No KPIs recorded.</em></p>')

            # 6. Expected Benefits
            parts.append('<h4 style="font-weight: 700; color: #0d6efd; margin-top: 15px; margin-bottom: 8px; border-bottom: 2px solid #0d6efd; padding-bottom: 4px;">6. Expected Benefits</h4>')
            if rec.benefit_line_ids:
                parts.append('<table style="width: 100%; border-collapse: collapse; margin-bottom: 12px; font-size: 13px;">')
                parts.append('<tr style="background-color: #e9ecef;"><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Expected Benefit</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Type</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Baseline</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Target</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Realization Date</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Status</th></tr>')
                for b in rec.benefit_line_ids:
                    b_type = dict(b._fields['benefit_type'].selection).get(b.benefit_type, b.benefit_type or '')
                    b_stat = dict(b._fields['status'].selection).get(b.status, b.status or '')
                    b_date = b.realization_date.strftime('%d/%m/%Y') if b.realization_date else 'N/A'
                    parts.append(f'<tr><td style="border: 1px solid #dee2e6; padding: 6px 10px; font-weight: bold;">{Markup.escape(b.name)}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{Markup.escape(b_type)}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{Markup.escape(b.baseline or "-")}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{Markup.escape(b.target or "-")}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{b_date}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{Markup.escape(b_stat)}</td></tr>')
                parts.append('</table>')
            else:
                parts.append('<p style="color: #6c757d; margin-left: 20px;"><em>No expected benefits recorded.</em></p>')

            # 7. Identified Risks
            parts.append('<h4 style="font-weight: 700; color: #dc3545; margin-top: 15px; margin-bottom: 8px; border-bottom: 2px solid #dc3545; padding-bottom: 4px;">7. Identified Risks</h4>')
            if rec.risk_line_ids:
                parts.append('<table style="width: 100%; border-collapse: collapse; margin-bottom: 12px; font-size: 13px;">')
                parts.append('<tr style="background-color: #f8d7da;"><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Risk Description</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Category</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Severity</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Status</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Mitigation Strategy</th></tr>')
                for r in rec.risk_line_ids:
                    cat_name = dict(r._fields['category'].selection).get(r.category, r.category or '-')
                    sev_name = dict(r._fields['severity'].selection).get(r.severity, r.severity or '')
                    stat_name = dict(r._fields['status'].selection).get(r.status, r.status or '')
                    parts.append(f'<tr><td style="border: 1px solid #dee2e6; padding: 6px 10px; font-weight: bold;">{Markup.escape(r.name)}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{Markup.escape(cat_name)}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{Markup.escape(sev_name)}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{Markup.escape(stat_name)}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{Markup.escape(r.mitigation or "-")}</td></tr>')
                parts.append('</table>')
            else:
                parts.append('<p style="color: #6c757d; margin-left: 20px;"><em>No major risks logged for this period.</em></p>')

            # 8. Challenges
            parts.append('<h4 style="font-weight: 700; color: #fd7e14; margin-top: 15px; margin-bottom: 8px; border-bottom: 2px solid #fd7e14; padding-bottom: 4px;">8. Challenges</h4>')
            if rec.challenge_line_ids:
                parts.append('<table style="width: 100%; border-collapse: collapse; margin-bottom: 12px; font-size: 13px;">')
                parts.append('<tr style="background-color: #ffe8cc;"><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Challenge Description</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Category</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Impact</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Action Plan</th></tr>')
                for c in rec.challenge_line_ids:
                    cat_name = dict(c._fields['category'].selection).get(c.category, c.category or '-')
                    parts.append(f'<tr><td style="border: 1px solid #dee2e6; padding: 6px 10px; font-weight: bold;">{Markup.escape(c.name)}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{Markup.escape(cat_name)}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{Markup.escape(c.impact or "-")}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{Markup.escape(c.action_plan or "-")}</td></tr>')
                parts.append('</table>')
            else:
                parts.append('<p style="color: #6c757d; margin-left: 20px;"><em>No operational challenges reported for this period.</em></p>')

            # 9. Issues
            parts.append('<h4 style="font-weight: 700; color: #d63384; margin-top: 15px; margin-bottom: 8px; border-bottom: 2px solid #d63384; padding-bottom: 4px;">9. Issues &amp; Decisions Needed</h4>')
            if rec.issue_line_ids:
                parts.append('<table style="width: 100%; border-collapse: collapse; margin-bottom: 12px; font-size: 13px;">')
                parts.append('<tr style="background-color: #f8d7da;"><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Issue Description</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Severity</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Owner</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Decision Needed</th><th style="border: 1px solid #dee2e6; padding: 6px 10px; text-align: left;">Status</th></tr>')
                for i in rec.issue_line_ids:
                    sev_name = dict(i._fields['severity'].selection).get(i.severity, i.severity or '')
                    stat_name = dict(i._fields['status'].selection).get(i.status, i.status or '')
                    parts.append(f'<tr><td style="border: 1px solid #dee2e6; padding: 6px 10px; font-weight: bold;">{Markup.escape(i.name)}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{Markup.escape(sev_name)}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{Markup.escape(i.owner_id.name if i.owner_id else "-")}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{Markup.escape(i.decision_needed or "-")}</td><td style="border: 1px solid #dee2e6; padding: 6px 10px;">{Markup.escape(stat_name)}</td></tr>')
                parts.append('</table>')
            else:
                parts.append('<p style="color: #6c757d; margin-left: 20px;"><em>No critical issues requiring executive escalation.</em></p>')

            # 10. Remark
            parts.append('<h4 style="font-weight: 700; color: #0d6efd; margin-top: 15px; margin-bottom: 8px; border-bottom: 2px solid #0d6efd; padding-bottom: 4px;">10. Remark</h4>')
            if rec.remark:
                parts.append(f'<div style="background-color: #f8f9fa; border-left: 4px solid #198754; padding: 8px 12px; margin-bottom: 12px; white-space: pre-wrap;">{Markup.escape(rec.remark)}</div>')
            else:
                parts.append('<p style="color: #6c757d; margin-left: 20px;"><em>Initiative progress remark.</em></p>')

            parts.append('</div>')
            rec.consolidated_preview_html = Markup(''.join(parts))

    def action_submit(self):
        for rec in self:
            rec.state = 'submitted'
            if rec.initiative_id:
                if rec.progress_rate is False or rec.progress_rate is None:
                    rec.progress_rate = rec.initiative_id.progress_rate
                if not rec.health_state:
                    rec.health_state = rec.initiative_id.health_state
                p_total = len(rec.initiative_id.project_ids)
                p_reached = len(rec.initiative_id.project_ids.filtered(lambda p: p.progress_rate >= 100.0 or p.status == 'completed'))
                rec.projects_summary = f"{p_reached} / {p_total} reached"
                if rec.health_state:
                    rec.initiative_id.write({'health_state': rec.health_state})
            rec.message_post(body=_("Initiative progress report submitted to stakeholders."))

    def action_review(self):
        for rec in self:
            rec.state = 'reviewed'
            rec.message_post(body=_("Initiative progress report marked as reviewed by management."))

    def action_set_draft(self):
        for rec in self:
            rec.state = 'draft'

    def action_open_initiative(self):
        self.ensure_one()
        if not self.initiative_id:
            return False
        return {
            'type': 'ir.actions.act_window',
            'name': self.initiative_id.name or _('Initiative Details'),
            'res_model': 'pm.initiative',
            'res_id': self.initiative_id.id,
            'view_mode': 'form',
            'target': 'current',
        }

    def unlink(self):
        """Soft delete: archive initiative progress update instead of permanent deletion."""
        return self.write({'active': False})


class PmInitiativeUpdateInfoLine(models.Model):
    _name = 'pm.initiative.update.info.line'
    _description = 'Initiative Update Information Line'
    _order = 'id asc'

    update_id = fields.Many2one('pm.initiative.progress.update', string='Update Report', required=True, ondelete='cascade')
    name = fields.Char(string='Information Line', required=True)


class PmInitiativeUpdateStatusLine(models.Model):
    _name = 'pm.initiative.update.status.line'
    _description = 'Overall Initiative Status Parameter Line'
    _order = 'id asc'

    update_id = fields.Many2one('pm.initiative.progress.update', string='Update Report', required=True, ondelete='cascade')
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


class PmInitiativeUpdateProjectLine(models.Model):
    _name = 'pm.initiative.update.project.line'
    _description = 'Initiative Update Project Line'
    _order = 'id asc'

    update_id = fields.Many2one('pm.initiative.progress.update', string='Update Report', required=True, ondelete='cascade')
    project_id = fields.Many2one('pm.project', string='Project', ondelete='set null')
    name = fields.Char(string='Project Title', default='Project')
    manager_id = fields.Many2one('res.users', string='Project Manager')
    initiative_weight = fields.Float(string='Weight (%)', default=0.0)
    date_start = fields.Date(string='Start Date')
    date_end = fields.Date(string='Due Date')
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
    def _compute_project_delay_status(self, date_start, date_end, date_reached, is_reached, ref_date=None):
        ref = ref_date or fields.Date.today()
        if is_reached:
            if date_end and date_reached:
                if date_reached < date_end:
                    return 'in_time'
                if date_reached > date_end:
                    return 'delayed'
                return 'on_time'
            return 'on_time'
        if date_end and date_end < ref:
            return 'delayed'
        if date_start and date_start > ref:
            return 'planned'
        return 'in_schedule'

    @api.onchange('project_id')
    def _onchange_project_id(self):
        if self.project_id:
            p = self.project_id
            ref = (self.update_id.report_date if self.update_id else False) or fields.Date.today()
            self.name = p.name
            self.manager_id = p.manager_id
            self.initiative_weight = p.initiative_weight
            self.date_start = p.date_start
            self.date_end = p.date_end
            self.progress_rate = p.progress_rate
            is_reached = (p.progress_rate >= 100.0 or p.status == 'completed')
            self.is_reached = is_reached
            self.date_reached = p.date_end if is_reached and p.date_end else (ref if is_reached else False)
            self.delay_status = self._compute_project_delay_status(
                self.date_start, self.date_end, self.date_reached, self.is_reached, ref
            )

    @api.onchange('date_start', 'date_end', 'date_reached', 'is_reached')
    def _onchange_delay_calculation(self):
        for rec in self:
            ref = (rec.update_id.report_date if rec.update_id else False) or fields.Date.today()
            rec.delay_status = rec._compute_project_delay_status(
                rec.date_start, rec.date_end, rec.date_reached, rec.is_reached, ref
            )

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


class PmInitiativeUpdateKpiLine(models.Model):
    _name = 'pm.initiative.update.kpi.line'
    _description = 'Initiative Update KPI Line'
    _order = 'id asc'

    update_id = fields.Many2one('pm.initiative.progress.update', string='Update Report', required=True, ondelete='cascade')
    name = fields.Char(string='KPI Name', required=True)
    target = fields.Char(string='Target')
    actual_value = fields.Char(string='Actual / Current')
    status = fields.Selection([
        ('on_track', 'On Track'),
        ('at_risk', 'At Risk'),
        ('achieved', 'Achieved'),
        ('off_track', 'Off Track'),
    ], string='Status', default='on_track')
    remark = fields.Char(string='Remark')


class PmInitiativeUpdateBenefitLine(models.Model):
    _name = 'pm.initiative.update.benefit.line'
    _description = 'Initiative Update Expected Benefit Line'
    _order = 'id asc'

    update_id = fields.Many2one('pm.initiative.progress.update', string='Update Report', required=True, ondelete='cascade')
    name = fields.Char(string='Expected Benefit', required=True)
    benefit_type = fields.Selection([
        ('capability', 'Capability'),
        ('financial', 'Financial'),
        ('customer', 'Customer'),
    ], string='Type', default='capability')
    baseline = fields.Char(string='Baseline')
    target = fields.Char(string='Target')
    realization_date = fields.Date(string='Realization Date')
    status = fields.Selection([
        ('pending', 'Pending'),
        ('in_progress', 'In Progress'),
        ('realized', 'Realized'),
        ('delayed', 'Delayed'),
    ], string='Status', default='pending')
    remark = fields.Char(string='Remark')


class PmInitiativeUpdateRiskLine(models.Model):
    _name = 'pm.initiative.update.risk.line'
    _description = 'Initiative Update Risk Line'
    _order = 'id asc'

    update_id = fields.Many2one('pm.initiative.progress.update', string='Update Report', required=True, ondelete='cascade')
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
        ('critical', 'Critical'),
    ], string='Severity', default='medium')
    status = fields.Selection([
        ('open', 'Open'),
        ('mitigating', 'Mitigating'),
        ('watchlist', 'Watchlist'),
        ('closed', 'Closed'),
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
            sev = r.severity or 1
            if sev >= 15:
                self.severity = 'critical'
            elif sev >= 9:
                self.severity = 'high'
            elif sev >= 4:
                self.severity = 'medium'
            else:
                self.severity = 'low'
            self.status = r.status or 'open'
            self.mitigation = r.mitigation


class PmInitiativeUpdateChallengeLine(models.Model):
    _name = 'pm.initiative.update.challenge.line'
    _description = 'Initiative Update Challenge Line'
    _order = 'id asc'

    update_id = fields.Many2one('pm.initiative.progress.update', string='Update Report', required=True, ondelete='cascade')
    name = fields.Char(string='Challenge Description', required=True)
    category = fields.Selection([
        ('resource', 'Resource / Staffing'),
        ('technical', 'Technical / Integration'),
        ('dependency', 'External / Dependency'),
        ('scope', 'Scope / Requirement'),
        ('other', 'Other'),
    ], string='Category', default='other')
    impact = fields.Char(string='Impact on Initiative')
    action_plan = fields.Char(string='Action Plan / Resolution')


class PmInitiativeUpdateIssueLine(models.Model):
    _name = 'pm.initiative.update.issue.line'
    _description = 'Initiative Update Issue Line'
    _order = 'id asc'

    update_id = fields.Many2one('pm.initiative.progress.update', string='Update Report', required=True, ondelete='cascade')
    name = fields.Char(string='Issue Description', required=True)
    severity = fields.Selection([
        ('low', 'Low'),
        ('medium', 'Medium'),
        ('high', 'High'),
        ('critical', 'Critical'),
    ], string='Severity', default='high')
    owner_id = fields.Many2one('res.users', string='Action Owner')
    decision_needed = fields.Char(string='Decision / Action Needed')
    status = fields.Selection([
        ('open', 'Open'),
        ('escalated', 'Escalated to Steering'),
        ('resolved', 'Resolved'),
    ], string='Status', default='open')
