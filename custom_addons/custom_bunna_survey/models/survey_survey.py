from datetime import timedelta
import json
import logging
from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

_logger = logging.getLogger(__name__)

MANAGER_GROUP = 'survey.group_survey_manager'
ADMIN_GROUP = 'custom_bunna_survey.group_bunna_survey_admin'


class SurveySurvey(models.Model):
    _inherit = 'survey.survey'

    # ------------------------------------------------------------------
    # Configuration & Type
    # ------------------------------------------------------------------
    bunna_purpose = fields.Text(string="Purpose", tracking=True)
    bunna_survey_type = fields.Selection(
        [('anonymous', 'Anonymous (Identity Never Captured)'),
         ('identified', 'Identified (Employee Recorded)')],
        string="Survey Type", default='identified', required=True, tracking=True)
    bunna_cycle_id = fields.Many2one(
        'bunna.survey.cycle', string="Survey Cycle", tracking=True)
    bunna_response_limit = fields.Selection(
        [('one', 'One Response per Employee'),
         ('multiple', 'Multiple Responses Allowed')],
        string="Response Limitation", default='one', required=True)
    bunna_min_group_size = fields.Integer(
        string="Min Anonymity Group Size", default=5,
        help="Segments with fewer than this many responses are suppressed in anonymous analytics.")

    # ------------------------------------------------------------------
    # Target audience
    # ------------------------------------------------------------------
    bunna_restrict_audience = fields.Boolean(
        string="Restrict to Target Audience", default=False,
        help="Only people in the target audience can answer this survey.")
    bunna_target_all = fields.Boolean(string="All Employees")
    bunna_target_employee_ids = fields.Many2many(
        'hr.employee', 'bunna_survey_employee_rel', 'survey_id', 'employee_id',
        string="Employees")
    bunna_target_department_ids = fields.Many2many(
        'hr.department', 'bunna_survey_department_rel', 'survey_id', 'department_id',
        string="Departments (incl. sub-departments)")
    bunna_target_job_ids = fields.Many2many(
        'hr.job', 'bunna_survey_job_rel', 'survey_id', 'job_id', string="Job Positions")
    bunna_target_company_ids = fields.Many2many(
        'res.company', 'bunna_survey_company_rel', 'survey_id', 'company_id',
        string="Companies / Branches")
    bunna_target_category_ids = fields.Many2many(
        'hr.employee.category', 'bunna_survey_emp_cat_rel', 'survey_id', 'category_id',
        string="Employee Categories")
    bunna_target_work_location_ids = fields.Many2many(
        'hr.work.location', 'bunna_survey_work_loc_rel', 'survey_id', 'location_id',
        string="Work Locations")
    bunna_target_job_grade = fields.Char(
        string="Job Grades (comma-separated)",
        help="Optional job title/grade keywords or codes (e.g. G5, G6, Manager).")
    bunna_target_user_ids = fields.Many2many(
        'res.users', compute='_compute_bunna_target_users', string="Audience Preview")
    bunna_target_count = fields.Integer(compute='_compute_bunna_target_users')
    bunna_hide_identity = fields.Boolean(
        string="Hide Respondent Identity",
        help="Respondent names are replaced by 'Anonymous' in response lists and exports.")

    # ------------------------------------------------------------------
    # Period, lifecycle & closure
    # ------------------------------------------------------------------
    bunna_start_date = fields.Date(string="Start Date", tracking=True)
    bunna_deadline = fields.Date(string="End Date / Deadline", tracking=True)
    bunna_reminder_days = fields.Integer(string="Reminder (days before deadline)", default=2)
    bunna_auto_close = fields.Boolean(string="Close Automatically at Deadline", default=True)
    bunna_late_policy = fields.Selection(
        [('reject', 'Reject Late Responses'),
         ('accept', 'Accept Late Responses')],
        string="Late Response Policy", default='reject', required=True)
    bunna_lifecycle_state = fields.Selection([
        ('draft', 'Draft'),
        ('published', 'Published'),
        ('active', 'Active'),
        ('closed', 'Closed'),
        ('archived', 'Archived'),
    ], string="Lifecycle Status", default='draft', required=True, copy=False, tracking=True, index=True)
    bunna_state = fields.Selection(
        [('open', 'Open'), ('closed', 'Closed')], string="Closure Status",
        default='open', required=True, copy=False, tracking=True, index=True)
    bunna_closed_date = fields.Datetime(string="Closed On", copy=False, readonly=True)
    bunna_closed_by = fields.Many2one('res.users', string="Closed By", copy=False, readonly=True)
    bunna_initiated_by_id = fields.Many2one('res.users', string="Initiated By", copy=False, readonly=True)
    bunna_approved_by_id = fields.Many2one('res.users', string="Approved By", copy=False, readonly=True)
    bunna_reviewed_by_id = fields.Many2one('res.users', string="Reviewed By", copy=False, readonly=True)
    bunna_retention_days = fields.Integer(
        string="Retention Period (Days)", default=0,
        help="Override the global survey retention period in days (0 uses the global policy).")
    bunna_assignment_count = fields.Integer(compute='_compute_bunna_assignment_count')
    bunna_participation_ids = fields.One2many(
        'bunna.survey.participation', 'survey_id', string="Participation Markers")
    bunna_audit_log_ids = fields.One2many(
        'bunna.survey.audit.log', 'survey_id', string="Audit Log")
    bunna_executive_summary = fields.Html(string="Executive Summary")

    # ------------------------------------------------------------------
    # Lifecycle & Type Guards
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('bunna_survey_type') == 'anonymous':
                vals['bunna_hide_identity'] = True
            vals.setdefault('bunna_initiated_by_id', self.env.user.id)
        records = super().create(vals_list)
        self.env['bunna.survey.audit.log'].log_event(
            records, 'create', _("Survey created."),
            new_values=json.dumps({'title': records[0].title if len(records) == 1 else len(records)}, default=str),
        )
        return records

    @api.onchange('bunna_survey_type')
    def _onchange_bunna_survey_type(self):
        if self.bunna_survey_type == 'anonymous':
            self.bunna_hide_identity = True

    @api.onchange('bunna_hide_identity')
    def _onchange_bunna_hide_identity(self):
        if self.bunna_hide_identity:
            self.bunna_survey_type = 'anonymous'

    _AUDIT_TRACKED_FIELDS = (
        'title', 'bunna_survey_type', 'bunna_lifecycle_state', 'bunna_state',
        'bunna_deadline', 'bunna_retention_days', 'active',
    )

    def write(self, vals):
        if vals.get('bunna_hide_identity') and 'bunna_survey_type' not in vals:
            vals = dict(vals)
            for survey in self:
                has_responses = self.env['survey.user_input'].sudo().search_count([
                    ('survey_id', '=', survey.id), ('test_entry', '=', False),
                ])
                if not has_responses:
                    vals['bunna_survey_type'] = 'anonymous'
        if 'bunna_survey_type' in vals:
            for survey in self:
                if survey.bunna_survey_type != vals['bunna_survey_type']:
                    has_responses = self.env['survey.user_input'].sudo().search_count([
                        ('survey_id', '=', survey.id), ('test_entry', '=', False),
                    ])
                    if has_responses:
                        raise ValidationError(
                            _("Survey type (Anonymous / Identified) cannot be changed once responses exist."))
            if vals['bunna_survey_type'] == 'anonymous':
                vals['bunna_hide_identity'] = True
        tracked = [f for f in self._AUDIT_TRACKED_FIELDS if f in vals]
        before = {}
        if tracked and not self.env.context.get('bunna_skip_audit_write'):
            for survey in self:
                before[survey.id] = {f: survey[f] for f in tracked}
        res = super().write(vals)
        if vals.get('bunna_hide_identity') or vals.get('bunna_survey_type') == 'anonymous':
            anon_surveys = self.filtered(lambda s: s._bunna_is_anonymous())
            if anon_surveys:
                self.env['survey.user_input'].sudo().search([
                    ('survey_id', 'in', anon_surveys.ids),
                ]).write({'partner_id': False, 'email': False, 'nickname': False})
        if tracked and not self.env.context.get('bunna_skip_audit_write'):
            Audit = self.env['bunna.survey.audit.log']
            for survey in self:
                prev_map = before.get(survey.id, {})
                new_map = {f: survey[f] for f in tracked}
                changed = {k: prev_map[k] for k in tracked if prev_map.get(k) != new_map.get(k)}
                if changed:
                    Audit.log_event(
                        survey, 'update',
                        _("Updated fields: %s", ', '.join(sorted(changed.keys()))),
                        previous_values=json.dumps(changed, default=str),
                        new_values=json.dumps({k: new_map[k] for k in changed}, default=str),
                    )
        return res

    def _check_bunna_sod(self, role):
        """Enforce Segregation of Duties: no user can initiate, approve, and review the same survey."""
        if self.env.su:
            return
        user = self.env.user
        for survey in self:
            if role == 'review' and survey.bunna_initiated_by_id == user and survey.bunna_approved_by_id == user:
                raise UserError(_(
                    "Segregation of Duties violation: the user who initiated and approved '%s' "
                    "cannot also review or close it.", survey.title
                ))

    def _bunna_is_anonymous(self):
        self.ensure_one()
        return self.bunna_survey_type == 'anonymous' or self.bunna_hide_identity

    # ------------------------------------------------------------------
    # Audience
    # ------------------------------------------------------------------
    def _get_bunna_target_users(self):
        """Return the res.users recordset making up the audience of this survey."""
        self.ensure_one()
        Employee = self.env['hr.employee'].sudo()
        base = [('user_id', '!=', False), ('user_id.active', '=', True)]
        if self.bunna_target_all:
            employees = Employee.search(base)
        else:
            employees = self.bunna_target_employee_ids.sudo()
            if self.bunna_target_department_ids:
                employees |= Employee.search(
                    base + [('department_id', 'child_of', self.bunna_target_department_ids.ids)])
            if self.bunna_target_job_ids:
                employees |= Employee.search(base + [('job_id', 'in', self.bunna_target_job_ids.ids)])
            if self.bunna_target_company_ids:
                employees |= Employee.search(
                    base + [('company_id', 'in', self.bunna_target_company_ids.ids)])
            if self.bunna_target_category_ids:
                employees |= Employee.search(
                    base + [('category_ids', 'in', self.bunna_target_category_ids.ids)])
            if self.bunna_target_work_location_ids:
                employees |= Employee.search(
                    base + [('work_location_id', 'in', self.bunna_target_work_location_ids.ids)])
            if self.bunna_target_job_grade:
                grades = [g.strip().lower() for g in self.bunna_target_job_grade.split(',') if g.strip()]
                if grades:
                    all_emps = Employee.search(base)
                    employees |= all_emps.filtered(
                        lambda e: e.job_title and any(g in e.job_title.lower() for g in grades))
        return employees.filtered(lambda e: e.user_id and e.user_id.active).user_id

    @api.depends('bunna_target_all', 'bunna_target_employee_ids', 'bunna_target_department_ids',
                 'bunna_target_job_ids', 'bunna_target_company_ids', 'bunna_target_category_ids',
                 'bunna_target_work_location_ids', 'bunna_target_job_grade')
    def _compute_bunna_target_users(self):
        for survey in self:
            users = survey._get_bunna_target_users()
            survey.bunna_target_user_ids = users
            survey.bunna_target_count = len(users)

    def _compute_bunna_assignment_count(self):
        data = self.env['survey.user_input'].sudo()._read_group(
            [('survey_id', 'in', self.ids), ('bunna_assigned', '=', True)],
            ['survey_id'], ['__count'])
        counts = {survey.id: count for survey, count in data}
        part_data = self.env['bunna.survey.participation'].sudo()._read_group(
            [('survey_id', 'in', self.ids)], ['survey_id'], ['__count'])
        part_counts = {survey.id: count for survey, count in part_data}
        for survey in self:
            survey.bunna_assignment_count = max(counts.get(survey.id, 0), part_counts.get(survey.id, 0))

    def _bunna_user_in_audience(self, user):
        self.ensure_one()
        if not self.bunna_restrict_audience:
            return True
        return user in self._get_bunna_target_users()

    # ------------------------------------------------------------------
    # Lifecycle transitions
    # ------------------------------------------------------------------
    def action_bunna_publish(self):
        today = fields.Date.context_today(self)
        for survey in self:
            if survey.bunna_lifecycle_state != 'draft':
                continue
            prev_state = survey.bunna_lifecycle_state
            if not survey.bunna_start_date or survey.bunna_start_date <= today:
                survey.with_context(bunna_skip_audit_write=True).write({
                    'bunna_lifecycle_state': 'active',
                    'bunna_state': 'open',
                    'bunna_approved_by_id': self.env.user.id,
                })
                self.env['bunna.survey.audit.log'].log_event(
                    survey, 'activate', _("Published and activated."),
                    previous_values=json.dumps({'bunna_lifecycle_state': prev_state}),
                    new_values=json.dumps({'bunna_lifecycle_state': 'active'}),
                )
                if survey._get_bunna_target_users():
                    survey.action_bunna_assign()
            else:
                survey.with_context(bunna_skip_audit_write=True).write({
                    'bunna_lifecycle_state': 'published',
                    'bunna_state': 'open',
                    'bunna_approved_by_id': self.env.user.id,
                })
                self.env['bunna.survey.audit.log'].log_event(
                    survey, 'publish', _("Scheduled for start date %s.", survey.bunna_start_date),
                    previous_values=json.dumps({'bunna_lifecycle_state': prev_state}),
                    new_values=json.dumps({'bunna_lifecycle_state': 'published'}),
                )
        return True

    def action_bunna_activate(self):
        for survey in self:
            if survey.bunna_lifecycle_state in ('draft', 'published'):
                prev_state = survey.bunna_lifecycle_state
                survey.with_context(bunna_skip_audit_write=True).write({
                    'bunna_lifecycle_state': 'active',
                    'bunna_state': 'open',
                    'bunna_approved_by_id': survey.bunna_approved_by_id.id or self.env.user.id,
                })
                self.env['bunna.survey.audit.log'].log_event(
                    survey, 'activate', _("Survey activated."),
                    previous_values=json.dumps({'bunna_lifecycle_state': prev_state}),
                    new_values=json.dumps({'bunna_lifecycle_state': 'active'}),
                )
                if survey._get_bunna_target_users():
                    survey.action_bunna_assign()
        return True

    def action_bunna_archive(self):
        if not self.env.su and not self.env.user.has_group(MANAGER_GROUP):
            raise AccessError(_("Only survey managers can archive a survey."))
        self._check_bunna_sod('review')
        for survey in self:
            if survey.bunna_state != 'closed':
                survey.action_bunna_close()
            prev_state = survey.bunna_lifecycle_state
            survey.with_context(bunna_skip_audit_write=True).write({
                'bunna_lifecycle_state': 'archived',
                'active': False,
                'bunna_reviewed_by_id': self.env.user.id,
            })
            self.env['bunna.survey.audit.log'].log_event(
                survey, 'archive', _("Survey archived."),
                previous_values=json.dumps({'bunna_lifecycle_state': prev_state}),
                new_values=json.dumps({'bunna_lifecycle_state': 'archived'}),
            )
        return True

    # ------------------------------------------------------------------
    # Assignment
    # ------------------------------------------------------------------
    def _bunna_send_discuss_chat(self, partner, title, message, url=False):
        """Send a real-time Discuss DM chat message to `partner`."""
        if not partner:
            return
        sender_user = self.env.user
        if sender_user._is_public() or sender_user.partner_id == partner:
            sender_user = self.env.ref('base.user_root', raise_if_not_found=False) or sender_user
        try:
            channel = self.env['discuss.channel'].with_user(sender_user).sudo()._get_or_create_chat(
                partners_to=[partner.id]
            )
            link_html = (
                Markup('<p style="margin-top:8px;"><a href="%s" target="_blank">Open Survey</a></p>')
                % escape(url)
            ) if url else Markup('')
            body = Markup('<p><strong>%s</strong></p><p>%s</p>%s') % (
                escape(title), escape(message), link_html,
            )
            channel.with_user(sender_user).sudo().message_post(
                body=body,
                author_id=sender_user.partner_id.id,
                message_type='comment',
                subtype_xmlid='mail.mt_comment',
            )
        except Exception as exc:
            _logger.warning("Failed to send Discuss DM to partner %s: %s", partner.id, exc)

    def _bunna_check_open(self):
        if any(survey.bunna_state == 'closed' for survey in self):
            raise UserError(_("This survey is closed."))

    def action_bunna_assign(self):
        """Assign audience members (idempotent).

        For identified surveys: creates one `survey.user_input` per user + participation marker.
        For anonymous surveys: creates `bunna.survey.participation` markers and notifies users
        with the generic survey link without linking identity to `survey.user_input`.
        """
        UserInput = self.env['survey.user_input']
        Participation = self.env['bunna.survey.participation'].sudo()
        Employee = self.env['hr.employee'].sudo()
        Bus = self.env['bus.bus'].sudo()
        assigned_total = 0

        for survey in self:
            survey._bunna_check_open()
            users = survey._get_bunna_target_users()
            if not users:
                raise UserError(_("The target audience of '%s' is empty.", survey.title))

            if survey.bunna_lifecycle_state in ('draft', 'published'):
                survey.write({'bunna_lifecycle_state': 'active', 'bunna_state': 'open'})

            if survey._bunna_is_anonymous():
                existing_emps = Participation.search([
                    ('survey_id', '=', survey.id),
                ]).employee_id
                emps = Employee.search([('user_id', 'in', users.ids)])
                new_emps = emps - existing_emps
                if new_emps:
                    Participation.create([{
                        'survey_id': survey.id,
                        'employee_id': emp.id,
                        'state': 'not_started',
                    } for emp in new_emps])
                    for emp in new_emps:
                        u = emp.user_id
                        if u and u.partner_id:
                            title = _("New Anonymous Survey Assigned")
                            msg = _("You have been invited to answer '%s'.", survey.title)
                            survey.sudo().with_context(mail_notify_force_send=False).message_notify(
                                partner_ids=u.partner_id.ids,
                                subject=title,
                                body=msg,
                                email_layout_xmlid='mail.mail_notification_light',
                            )
                            Bus._sendone(u.partner_id, 'simple_notification', {
                                'title': title, 'message': msg, 'type': 'info', 'sticky': True,
                            })
                            survey._bunna_send_discuss_chat(
                                u.partner_id, title, msg,
                                url=f'/survey/start/{survey.access_token}',
                            )
                            survey.sudo().activity_schedule(
                                'mail.mail_activity_data_todo',
                                date_deadline=survey.bunna_deadline or fields.Date.context_today(survey),
                                summary=_("Answer survey: %s", survey.title),
                                user_id=u.id,
                            )
                    assigned_total += len(new_emps)
            else:
                already = UserInput.sudo().search([
                    ('survey_id', '=', survey.id), ('bunna_assigned', '=', True),
                ]).partner_id
                vals = []
                for user in users:
                    Participation.mark_employee_state(survey, user, 'not_started')
                    if user.partner_id in already:
                        continue
                    vals.append({
                        'survey_id': survey.id,
                        'partner_id': user.partner_id.id,
                        'email': user.email or user.partner_id.email,
                        'bunna_assigned': True,
                        'bunna_deadline': survey.bunna_deadline,
                        'bunna_assigned_by': self.env.user.id,
                        'bunna_assigned_date': fields.Datetime.now(),
                    })
                if vals:
                    new_inputs = UserInput.sudo().create(vals)
                    new_inputs._bunna_notify('assignment')
                    assigned_total += len(new_inputs)

            self.env['bunna.survey.audit.log'].log_event(
                survey, 'assign', _("%s new audience member(s) assigned.", assigned_total))

        return {
            'type': 'ir.actions.client', 'tag': 'display_notification',
            'params': {
                'title': _("Assignment"), 'type': 'success', 'sticky': False,
                'message': _("%s new assignment(s) created and notified.", assigned_total),
            },
        }

    def action_bunna_view_assignments(self):
        self.ensure_one()
        if self._bunna_is_anonymous():
            return {
                'type': 'ir.actions.act_window', 'name': _("Participation Status (Anonymous)"),
                'res_model': 'bunna.survey.participation', 'view_mode': 'list',
                'domain': [('survey_id', '=', self.id)],
                'context': {'create': False},
            }
        return {
            'type': 'ir.actions.act_window', 'name': _("Assignments"),
            'res_model': 'survey.user_input', 'view_mode': 'list,form',
            'views': [(self.env.ref('custom_bunna_survey.view_bunna_assignment_list').id, 'list'),
                      (False, 'form')],
            'domain': [('survey_id', '=', self.id), ('bunna_assigned', '=', True)],
            'context': {'create': False},
        }

    def action_bunna_open_question_bank(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Add Questions from Bank"),
            'res_model': 'bunna.question.bank.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {'default_survey_id': self.id},
        }

    def action_bunna_generate_summary(self):
        """Auto-generate an editable Executive Summary from survey metrics and sentiment."""
        for survey in self:
            survey._bunna_check_results_access()
            inputs = self.env['survey.user_input'].sudo().search([
                ('survey_id', '=', survey.id), ('test_entry', '=', False),
            ])
            total = len(inputs)
            done = len(inputs.filtered(lambda i: i.state == 'done'))
            rate = round((done / total) * 100, 1) if total else 0.0
            lines = inputs.mapped('user_input_line_ids')
            pos = len(lines.filtered(lambda l: l.bunna_sentiment_label == 'positive'))
            neg = len(lines.filtered(lambda l: l.bunna_sentiment_label == 'negative'))
            neu = len(lines.filtered(lambda l: l.bunna_sentiment_label == 'neutral'))
            survey.bunna_executive_summary = (
                f"<h3>Executive Summary — {survey.title}</h3>"
                f"<p><strong>Purpose:</strong> {survey.bunna_purpose or 'N/A'}</p>"
                f"<ul>"
                f"<li><strong>Survey Type:</strong> {dict(survey._fields['bunna_survey_type'].selection).get(survey.bunna_survey_type)}</li>"
                f"<li><strong>Total Responses:</strong> {total} ({done} completed — {rate}% completion rate)</li>"
                f"<li><strong>Open-Text Sentiment:</strong> {pos} Positive, {neu} Neutral, {neg} Negative</li>"
                f"</ul>"
                f"<p><em>Review and edit key findings and action items above before exporting.</em></p>"
            )
        return True

    # ------------------------------------------------------------------
    # Closure
    # ------------------------------------------------------------------
    def action_bunna_close(self):
        if not self.env.su and not self.env.user.has_group(MANAGER_GROUP):
            raise AccessError(_("Only survey managers can close a survey."))
        self._check_bunna_sod('review')
        for survey in self.filtered(lambda s: s.bunna_state == 'open'):
            pending = self.env['survey.user_input'].sudo().search([
                ('survey_id', '=', survey.id), ('bunna_assigned', '=', True),
                ('state', '!=', 'done')])
            pending._bunna_notify('closure')
            survey.activity_unlink(['mail.mail_activity_data_todo'])
            survey.message_post(body=_("Survey closed by %s. It is archived and its progress "
                                       "and results are no longer visible.", self.env.user.name))
            survey.with_context(bunna_skip_audit_write=True).write({
                'bunna_state': 'closed',
                'bunna_lifecycle_state': 'closed',
                'bunna_closed_date': fields.Datetime.now(),
                'bunna_closed_by': self.env.user.id,
                'bunna_reviewed_by_id': self.env.user.id,
                'active': False,
            })
            self.env['bunna.survey.audit.log'].log_event(
                survey, 'close', _("Survey closed."),
                previous_values=json.dumps({'bunna_state': 'open'}),
                new_values=json.dumps({'bunna_state': 'closed'}),
            )
        return True

    def action_bunna_reopen(self):
        if not self.env.su and not self.env.user.has_group(ADMIN_GROUP):
            raise AccessError(_("Only a Survey Closure Administrator can reopen a closed survey."))
        self._check_bunna_sod('review')
        for survey in self.filtered(lambda s: s.bunna_state == 'closed'):
            survey.with_context(bunna_skip_audit_write=True).write({
                'bunna_state': 'open',
                'bunna_lifecycle_state': 'active',
                'active': True,
                'bunna_closed_date': False,
                'bunna_closed_by': False,
                'bunna_reviewed_by_id': self.env.user.id,
            })
            survey.message_post(body=_("Survey reopened by %s.", self.env.user.name))
            self.env['bunna.survey.audit.log'].log_event(
                survey, 'reopen', _("Survey reopened."),
                previous_values=json.dumps({'bunna_state': 'closed'}),
                new_values=json.dumps({'bunna_state': 'open'}),
            )
        return True

    @api.model
    def _cron_bunna_close_expired(self):
        today = fields.Date.context_today(self)
        # Activate published surveys whose start date has arrived
        to_activate = self.search([
            ('bunna_lifecycle_state', '=', 'published'),
            ('bunna_start_date', '!=', False),
            ('bunna_start_date', '<=', today),
        ])
        if to_activate:
            to_activate.action_bunna_activate()

        # Auto-assign new matching employees for active restricted surveys
        active_surveys = self.search([
            ('bunna_lifecycle_state', '=', 'active'),
            ('bunna_state', '=', 'open'),
            ('bunna_restrict_audience', '=', True),
        ])
        for survey in active_surveys:
            if survey._get_bunna_target_users():
                survey.action_bunna_assign()

        # Close expired surveys
        self.search([
            ('bunna_state', '=', 'open'),
            ('bunna_auto_close', '=', True),
            ('bunna_deadline', '!=', False),
            ('bunna_deadline', '<', today),
        ]).action_bunna_close()

        # Admin alerts for approaching deadlines
        soon = fields.Date.add(today, days=2)
        approaching = self.search([
            ('bunna_state', '=', 'open'),
            ('bunna_deadline', '=', soon),
        ])
        for survey in approaching:
            if survey.user_id:
                survey.sudo().activity_schedule(
                    'mail.mail_activity_data_todo',
                    date_deadline=survey.bunna_deadline,
                    summary=_("Survey '%s' closes in 2 days", survey.title),
                    user_id=survey.user_id.id,
                )

    # Progress / results must not be reachable once the survey is closed.
    def _bunna_check_results_access(self):
        if any(survey.bunna_state == 'closed' for survey in self):
            raise UserError(_("This survey is closed: its progress and results are not available."))

    def action_result_survey(self):
        self._bunna_check_results_access()
        self.env['bunna.survey.audit.log'].log_event(self, 'view_results', _("Viewed survey results."))
        self.env['bunna.access.log'].log_access('survey.survey', self, 'view_results', _("Viewed survey results."))
        return super().action_result_survey()

    def action_survey_user_input(self):
        self._bunna_check_results_access()
        self.env['bunna.survey.audit.log'].log_event(self, 'view_results', _("Viewed survey participants."))
        self.env['bunna.access.log'].log_access('survey.survey', self, 'view_results', _("Viewed survey participants."))
        return super().action_survey_user_input()

    def action_survey_user_input_completed(self):
        self._bunna_check_results_access()
        self.env['bunna.survey.audit.log'].log_event(self, 'view_results', _("Viewed completed responses."))
        self.env['bunna.access.log'].log_access('survey.survey', self, 'view_results', _("Viewed completed responses."))
        return super().action_survey_user_input_completed()

    def action_survey_user_input_certified(self):
        self._bunna_check_results_access()
        self.env['bunna.survey.audit.log'].log_event(self, 'view_results', _("Viewed certified responses."))
        self.env['bunna.access.log'].log_access('survey.survey', self, 'view_results', _("Viewed certified responses."))
        return super().action_survey_user_input_certified()

    def _bunna_get_report_data(self):
        """Return comprehensive summary, chart data, and insights for the executive QWeb PDF report."""
        self.ensure_one()
        if not self.env.su and not (
            self.env.user.has_group(MANAGER_GROUP)
            or self.env.user.has_group('custom_bunna_survey.group_bunna_senior_management')
        ):
            raise AccessError(_("Only authorized survey managers or senior management can generate survey reports."))
        self._bunna_check_results_access()
        self.env['bunna.access.log'].log_access(
            'survey.survey', self, 'report', _("Generated comprehensive survey report."))

        today = fields.Date.context_today(self)
        parts = self.env['bunna.survey.participation'].sudo().search([('survey_id', '=', self.id)])
        inputs = self.env['survey.user_input'].sudo().search([
            ('survey_id', '=', self.id), ('test_entry', '=', False),
        ])
        if parts:
            total_assigned = len(parts)
            completed = sum(1 for p in parts if p.state == 'completed')
            in_progress = sum(1 for p in parts if p.state == 'in_progress')
            not_started = sum(1 for p in parts if p.state == 'not_started')
            overdue = sum(1 for p in parts if p.state != 'completed' and p.deadline and p.deadline < today)
        else:
            assigned_inputs = inputs.filtered('bunna_assigned')
            total_assigned = len(assigned_inputs) or len(inputs)
            completed = sum(1 for i in inputs if i.state == 'done')
            in_progress = sum(1 for i in inputs if i.state == 'in_progress')
            not_started = max(0, total_assigned - completed - in_progress)
            overdue = sum(
                1 for i in assigned_inputs
                if i.state != 'done' and i.bunna_deadline and i.bunna_deadline < today
            )
        response_rate = round((completed / total_assigned) * 100, 1) if total_assigned else 0.0

        # Department completion (from participation markers or identified responses)
        dept_map = {}
        if parts:
            for p in parts:
                dname = p.department_id.name or _("Unassigned Department")
                d = dept_map.setdefault(dname, {'name': dname, 'total': 0, 'completed': 0})
                d['total'] += 1
                if p.state == 'completed':
                    d['completed'] += 1
        elif not self._bunna_is_anonymous():
            for ui in inputs:
                dname = ui.bunna_department_id.name or _("Unassigned Department")
                d = dept_map.setdefault(dname, {'name': dname, 'total': 0, 'completed': 0})
                d['total'] += 1
                if ui.state == 'done':
                    d['completed'] += 1
        departments = []
        for d in sorted(dept_map.values(), key=lambda x: x['total'], reverse=True)[:10]:
            d['rate'] = round((d['completed'] / d['total']) * 100, 1) if d['total'] else 0.0
            departments.append(d)

        # Question summaries & bar chart distributions
        done_inputs = inputs.filtered(lambda i: i.state == 'done')
        lines = done_inputs.mapped('user_input_line_ids')
        questions = []
        for q in self.question_ids.filtered(lambda q: not q.is_page):
            qlines = lines.filtered(lambda l: l.question_id.id == q.id)
            options = []
            if q.suggested_answer_ids:
                total_q = len(qlines) or 1
                for ans in q.suggested_answer_ids:
                    cnt = sum(1 for l in qlines if l.suggested_answer_id.id == ans.id)
                    options.append({
                        'label': ans.value,
                        'count': cnt,
                        'pct': round((cnt / total_q) * 100, 1) if qlines else 0.0,
                    })
            questions.append({
                'title': q.title,
                'type': q.question_type,
                'response_count': len(qlines),
                'options': options,
            })

        # Sentiment summary
        sent_pos = sum(1 for l in lines if l.bunna_sentiment_label == 'positive')
        sent_neu = sum(1 for l in lines if l.bunna_sentiment_label == 'neutral')
        sent_neg = sum(1 for l in lines if l.bunna_sentiment_label == 'negative')
        sent_tot = sent_pos + sent_neu + sent_neg
        sentiment = {
            'total': sent_tot,
            'positive': sent_pos,
            'neutral': sent_neu,
            'negative': sent_neg,
            'pos_pct': round((sent_pos / sent_tot) * 100, 1) if sent_tot else 0.0,
            'neu_pct': round((sent_neu / sent_tot) * 100, 1) if sent_tot else 0.0,
            'neg_pct': round((sent_neg / sent_tot) * 100, 1) if sent_tot else 0.0,
        }

        # Key insights
        insights = []
        if total_assigned:
            insights.append(
                _("Overall response rate is %.1f%% (%s of %s participants completed).",
                  response_rate, completed, total_assigned)
            )
        if overdue:
            insights.append(
                _("%s participant(s) are currently past the survey deadline and require follow-up.", overdue)
            )
        if sent_tot:
            dominant = max(
                [('Positive', sent_pos), ('Neutral', sent_neu), ('Negative', sent_neg)],
                key=lambda x: x[1],
            )
            insights.append(
                _("Dominant text sentiment is %s (%s of %s analyzed responses).",
                  dominant[0], dominant[1], sent_tot)
            )
        for q in questions[:3]:
            if q['options']:
                top_opt = max(q['options'], key=lambda o: o['count'])
                if top_opt['count']:
                    insights.append(
                        _("For '%s', the most selected option is '%s' (%.1f%%).",
                          q['title'], top_opt['label'], top_opt['pct'])
                    )

        return {
            'total_assigned': total_assigned,
            'completed': completed,
            'in_progress': in_progress,
            'not_started': not_started,
            'overdue': overdue,
            'response_rate': response_rate,
            'completed_pct': round((completed / total_assigned) * 100, 1) if total_assigned else 0.0,
            'in_progress_pct': round((in_progress / total_assigned) * 100, 1) if total_assigned else 0.0,
            'not_started_pct': round((not_started / total_assigned) * 100, 1) if total_assigned else 0.0,
            'departments': departments,
            'questions': questions,
            'sentiment': sentiment,
            'insights': insights,
        }

    def action_bunna_executive_report(self):
        self.ensure_one()
        self._bunna_get_report_data()
        return self.env.ref('custom_bunna_survey.action_report_bunna_survey_executive').report_action(self)

    @api.model
    def _cron_enforce_data_retention(self):
        """Enforce configurable data retention policies for surveys, feedback, and audit/access logs."""
        Param = self.env['ir.config_parameter'].sudo()
        now = fields.Datetime.now()
        survey_days = int(Param.get_param('custom_bunna_survey.survey_retention_days', '1095') or 0)
        feedback_days = int(Param.get_param('custom_bunna_survey.feedback_retention_days', '1095') or 0)
        audit_days = int(Param.get_param('custom_bunna_survey.audit_retention_days', '2555') or 0)

        closed_surveys = self.with_context(active_test=False).sudo().search([
            ('bunna_state', '=', 'closed'),
            ('bunna_closed_date', '!=', False),
            ('bunna_lifecycle_state', '!=', 'archived'),
        ])
        for survey in closed_surveys:
            days = survey.bunna_retention_days or survey_days
            if days <= 0:
                continue
            cutoff = fields.Datetime.subtract(now, days=days)
            if survey.bunna_closed_date < cutoff:
                survey.with_context(bunna_skip_audit_write=True).write({
                    'bunna_lifecycle_state': 'archived',
                    'active': False,
                })
                self.env['bunna.survey.audit.log'].log_event(
                    survey, 'retention',
                    _("Archived closed survey after %s-day retention period.", days),
                    reason=_("Automated Data Retention Policy"),
                )

        if feedback_days > 0:
            fb_cutoff = fields.Datetime.subtract(now, days=feedback_days)
            expired_fb = self.env['bunna.feedback'].sudo().search([
                ('state', '=', 'closed'),
                ('resolved_date', '!=', False),
                ('resolved_date', '<', fb_cutoff),
            ])
            if expired_fb:
                expired_fb.unlink()

        if audit_days > 0:
            audit_cutoff = fields.Datetime.subtract(now, days=audit_days)
            old_audits = self.env['bunna.survey.audit.log'].sudo().search([('timestamp', '<', audit_cutoff)])
            if old_audits:
                old_audits.with_context(bunna_retention_purge=True).unlink()
            old_access = self.env['bunna.access.log'].sudo().search([('timestamp', '<', audit_cutoff)])
            if old_access:
                old_access.with_context(bunna_retention_purge=True).unlink()
