from odoo import _, api, fields, models
from odoo.exceptions import UserError

TEMPLATES = {
    'assignment': 'custom_bunna_survey.mail_template_survey_assignment',
    'reminder': 'custom_bunna_survey.mail_template_survey_reminder',
    'overdue': 'custom_bunna_survey.mail_template_survey_overdue',
    'closure': 'custom_bunna_survey.mail_template_survey_closure',
}


class SurveyUserInput(models.Model):
    _inherit = 'survey.user_input'

    bunna_assigned = fields.Boolean(string="Assigned", index=True, copy=False)
    bunna_employee_id = fields.Many2one(
        'hr.employee', string="Assigned Employee", copy=False, index=True, ondelete='set null')
    bunna_deadline = fields.Date(string="Assignment Deadline")
    bunna_assigned_by = fields.Many2one('res.users', string="Assigned By", copy=False)
    bunna_assigned_date = fields.Datetime(string="Assigned On", copy=False)
    bunna_reminder_sent = fields.Boolean(copy=False)
    bunna_overdue_sent = fields.Boolean(copy=False)
    bunna_status = fields.Selection(
        [('assigned', 'Assigned'), ('started', 'Started'),
         ('completed', 'Completed'), ('overdue', 'Overdue')],
        string="Assignment Status", compute='_compute_bunna_status')
    bunna_respondent = fields.Char(string="Respondent", compute='_compute_bunna_respondent')
    bunna_is_anonymous = fields.Boolean(compute='_compute_bunna_respondent')
    bunna_department_id = fields.Many2one(
        'hr.department', string="Department", compute='_compute_bunna_department', store=True)
    bunna_completion = fields.Float(string="Completion %", compute='_compute_bunna_completion')
    bunna_answers_summary = fields.Text(string="Answers", compute='_compute_bunna_answers_summary')

    # ------------------------------------------------------------------
    # Computes
    # ------------------------------------------------------------------
    @api.depends('state', 'bunna_deadline')
    def _compute_bunna_status(self):
        today = fields.Date.context_today(self)
        for rec in self:
            if rec.state == 'done':
                rec.bunna_status = 'completed'
            elif rec.bunna_deadline and rec.bunna_deadline < today:
                rec.bunna_status = 'overdue'
            elif rec.state == 'in_progress':
                rec.bunna_status = 'started'
            else:
                rec.bunna_status = 'assigned'

    @api.depends('partner_id', 'email', 'survey_id.bunna_survey_type')
    def _compute_bunna_respondent(self):
        for rec in self:
            anon = rec.survey_id._bunna_is_anonymous()
            rec.bunna_is_anonymous = anon
            if anon:
                rec.bunna_respondent = _("Anonymous")
            else:
                rec.bunna_respondent = rec.partner_id.name or rec.email or _("Guest")

    @api.depends('partner_id', 'bunna_employee_id', 'survey_id.bunna_survey_type')
    def _compute_bunna_department(self):
        for rec in self:
            department = self.env['hr.department']
            if not rec.survey_id._bunna_is_anonymous():
                employee = rec.bunna_employee_id.sudo()
                if not employee and rec.partner_id:
                    employee = rec.partner_id.sudo().user_ids.employee_id[:1]
                department = employee.department_id
            rec.bunna_department_id = department

    @api.depends('user_input_line_ids', 'survey_id.question_ids')
    def _compute_bunna_completion(self):
        for rec in self:
            total = len(rec.survey_id.question_ids.filtered(lambda q: not q.is_page))
            answered = len(rec.user_input_line_ids.question_id)
            rec.bunna_completion = min(100.0, 100.0 * answered / total) if total else 0.0

    @api.depends(
        'user_input_line_ids.skipped',
        'user_input_line_ids.suggested_answer_id',
        'user_input_line_ids.value_char_box',
        'user_input_line_ids.value_text_box',
        'user_input_line_ids.value_numerical_box',
        'user_input_line_ids.value_date',
        'user_input_line_ids.value_datetime',
    )
    def _compute_bunna_answers_summary(self):
        for rec in self:
            parts = []
            for line in rec.user_input_line_ids:
                if line.skipped:
                    continue
                val = (
                    line.suggested_answer_id.value
                    or line.value_text_box
                    or line.value_char_box
                    or (str(line.value_numerical_box) if line.value_numerical_box else '')
                    or (str(line.value_date) if line.value_date else '')
                    or (str(line.value_datetime) if line.value_datetime else '')
                )
                if val:
                    q_title = line.question_id.title or ''
                    parts.append(f"{q_title}: {val}" if q_title else val)
            rec.bunna_answers_summary = ' | '.join(parts)

    # ------------------------------------------------------------------
    # Notifications
    # ------------------------------------------------------------------
    def _bunna_notification_payload(self, kind):
        """Return (title, message, level) for in-app notifications of `kind`."""
        self.ensure_one()
        title_str = self.survey_id.title or _("Survey")
        deadline_str = (
            _(" (Deadline: %s)", self.bunna_deadline)
            if self.bunna_deadline else ""
        )
        if kind == 'assignment':
            return (
                _("New Survey Assigned"),
                _("You have been assigned to answer '%s'%s.", title_str, deadline_str),
                'info',
            )
        if kind == 'reminder':
            return (
                _("Survey Reminder"),
                _("Reminder: '%s' is due soon%s.", title_str, deadline_str),
                'warning',
            )
        if kind == 'overdue':
            return (
                _("Survey Overdue"),
                _("'%s' is overdue%s. Please complete it.", title_str, deadline_str),
                'danger',
            )
        return (
            _("Survey Closed"),
            _("'%s' has been closed and can no longer be answered.", title_str),
            'info',
        )

    def _bunna_notify(self, kind):
        """Send email, in-app inbox message, real-time toast, and to-do activity."""
        template = self.env.ref(TEMPLATES[kind])
        Bus = self.env['bus.bus'].sudo()
        for rec in self:
            if not (rec.partner_id or rec.email):
                continue
            try:
                template.sudo().send_mail(rec.id, force_send=False)
            except Exception:
                pass
            if rec.partner_id and rec.partner_id.user_ids:
                notif_title, notif_msg, notif_level = rec._bunna_notification_payload(kind)
                rec.survey_id.sudo().with_context(mail_notify_force_send=False).message_notify(
                    partner_ids=rec.partner_id.ids,
                    subject=notif_title,
                    body=notif_msg,
                    email_layout_xmlid='mail.mail_notification_light',
                )
                Bus._sendone(rec.partner_id, 'simple_notification', {
                    'title': notif_title,
                    'message': notif_msg,
                    'type': notif_level,
                    'sticky': kind in ('assignment', 'overdue'),
                })
                rec.survey_id._bunna_send_discuss_chat(
                    rec.partner_id, notif_title, notif_msg,
                    url=rec.get_start_url() if kind != 'closure' else False,
                )
            if kind == 'assignment':
                user = rec.partner_id.user_ids[:1] if rec.partner_id else self.env['res.users']
                if user:
                    rec.survey_id.sudo().activity_schedule(
                        'mail.mail_activity_data_todo',
                        date_deadline=rec.bunna_deadline or fields.Date.context_today(rec),
                        summary=_("Answer survey: %s", rec.survey_id.title),
                        user_id=user.id)
        return True

    @api.model
    def _cron_bunna_reminders(self):
        today = fields.Date.context_today(self)
        pending = self.search([
            ('bunna_assigned', '=', True), ('state', '!=', 'done'), ('test_entry', '=', False),
            ('bunna_deadline', '!=', False), ('survey_id.bunna_state', '=', 'open'),
        ])
        for rec in pending:
            days_left = (rec.bunna_deadline - today).days
            if days_left < 0 and not rec.bunna_overdue_sent:
                rec._bunna_notify('overdue')
                rec.bunna_overdue_sent = True
            elif 0 <= days_left <= rec.survey_id.bunna_reminder_days and not rec.bunna_reminder_sent:
                rec._bunna_notify('reminder')
                rec.bunna_reminder_sent = True

        # Also remind employees with pending anonymous participation markers
        Participation = self.env['bunna.survey.participation'].sudo()
        pending_parts = Participation.search([
            ('state', 'in', ('not_started', 'in_progress')),
            ('deadline', '!=', False),
            ('survey_id.bunna_state', '=', 'open'),
            ('employee_id.user_id.partner_id', '!=', False),
        ])
        Bus = self.env['bus.bus'].sudo()
        for part in pending_parts:
            days_left = (part.deadline - today).days
            partner = part.employee_id.user_id.partner_id
            survey = part.survey_id
            if days_left < 0 and not part.overdue_sent:
                title = _("Survey Overdue: %s", survey.title)
                msg = _("The survey '%s' passed its deadline (%s). Please complete it as soon as possible.",
                        survey.title, part.deadline)
                Bus._sendone(partner, 'simple_notification', {
                    'title': title, 'message': msg, 'type': 'danger', 'sticky': True,
                })
                survey._bunna_send_discuss_chat(partner, title, msg, url=f'/survey/start/{survey.access_token}')
                part.overdue_sent = True
            elif 0 <= days_left <= survey.bunna_reminder_days and not part.reminder_sent:
                title = _("Survey Reminder: %s", survey.title)
                msg = _("Reminder: please complete '%s' before %s.", survey.title, part.deadline)
                Bus._sendone(partner, 'simple_notification', {
                    'title': title, 'message': msg, 'type': 'warning', 'sticky': False,
                })
                survey._bunna_send_discuss_chat(partner, title, msg, url=f'/survey/start/{survey.access_token}')
                part.reminder_sent = True

    def _mark_done(self):
        res = super()._mark_done()
        Participation = self.env['bunna.survey.participation'].sudo()
        Bus = self.env['bus.bus'].sudo()
        for rec in self:
            if rec.survey_id._bunna_is_anonymous():
                # Ensure no identity remains on anonymous survey responses
                rec.sudo().write({'partner_id': False, 'email': False, 'nickname': False})
                if not rec.test_entry:
                    # Attribute completion to the right person. A survey creator is often
                    # also an employee who takes the survey when assigned, so prefer the
                    # participation marker that belongs to the logged-in respondent when one
                    # exists, even when several markers are in progress for this survey.
                    # Fall back to a single in-progress/not-started marker, or to the
                    # controller-level user, only when no respondent-specific marker exists.
                    # Never attribute to the superuser/public user.
                    respondent = self.env.user
                    attributed = False
                    if respondent and not respondent._is_public():
                        own_marker = Participation.search([
                            ('survey_id', '=', rec.survey_id.id),
                            '|', ('user_id', '=', respondent.id),
                            ('employee_id.user_id', '=', respondent.id),
                        ], limit=1)
                        if own_marker:
                            own_marker.write({
                                'state': 'completed',
                                'responded_date': fields.Datetime.now(),
                            })
                            attributed = True
                    if not attributed:
                        markers = Participation.search([
                            ('survey_id', '=', rec.survey_id.id),
                            ('state', 'in', ('not_started', 'in_progress')),
                        ])
                        in_prog = markers.filtered(lambda m: m.state == 'in_progress')
                        candidates = in_prog if in_prog else markers
                        if len(candidates) == 1:
                            candidates.write({
                                'state': 'completed',
                                'responded_date': fields.Datetime.now(),
                            })
                            attributed = True
                        elif (not self.env.su and respondent and not respondent._is_public()):
                            Participation.mark_employee_state(rec.survey_id, respondent, 'completed')
                            attributed = True
            elif rec.bunna_assigned:
                user = rec.partner_id.user_ids[:1] if rec.partner_id else self.env['res.users']
                if not user and rec.bunna_employee_id.user_id:
                    user = rec.bunna_employee_id.user_id
                employee = rec.bunna_employee_id or user.employee_id[:1]
                if employee:
                    Participation.mark_employee_record(rec.survey_id, employee, 'completed')
                if user:
                    Participation.mark_employee_state(rec.survey_id, user, 'completed')
                    rec.survey_id.sudo().activity_feedback(
                        ['mail.mail_activity_data_todo'], user_id=user.id)
                    Bus._sendone(user.partner_id, 'simple_notification', {
                        'title': _("Survey Submitted"),
                        'message': _("Thank you for completing '%s'.", rec.survey_id.title),
                        'type': 'success',
                        'sticky': False,
                    })
        return res

    # ------------------------------------------------------------------
    # UI helpers
    # ------------------------------------------------------------------
    def action_bunna_unassign(self):
        for rec in self:
            if rec.state != 'new':
                raise UserError(_("An assignment that was already started cannot be removed."))
        Participation = self.env['bunna.survey.participation'].sudo()
        for rec in self:
            if rec.bunna_employee_id:
                Participation.search([
                    ('survey_id', '=', rec.survey_id.id),
                    ('employee_id', '=', rec.bunna_employee_id.id),
                ]).unlink()
        self.unlink()

    def unlink(self):
        Participation = self.env['bunna.survey.participation'].sudo()
        for rec in self:
            if rec.bunna_assigned and rec.bunna_employee_id:
                survey = rec.survey_id
                emp = rec.bunna_employee_id
                remaining = self.env['survey.user_input'].sudo().search([
                    ('survey_id', '=', survey.id),
                    ('bunna_employee_id', '=', emp.id),
                    ('id', 'not in', self.ids),
                ])
                marker = Participation.search([
                    ('survey_id', '=', survey.id),
                    ('employee_id', '=', emp.id),
                ], limit=1)
                if marker:
                    if any(r.state == 'done' for r in remaining):
                        marker.write({'state': 'completed'})
                    elif any(r.state == 'in_progress' for r in remaining):
                        marker.write({'state': 'in_progress'})
                    else:
                        marker.write({'state': 'not_started'})
        # Anonymous surveys: best-effort keep participation markers in step with
        # deleted responses (a single completed marker is reverted when a done
        # response is removed).
        for rec in self:
            if rec.survey_id._bunna_is_anonymous():
                Participation = self.env['bunna.survey.participation'].sudo()
                if rec.state == 'done':
                    markers = Participation.search([
                        ('survey_id', '=', rec.survey_id.id),
                        ('state', '=', 'completed'),
                    ])
                    if len(markers) == 1:
                        markers.write({'state': 'not_started', 'responded_date': False})
        return super().unlink()

    def action_bunna_open(self):
        self.ensure_one()
        return {'type': 'ir.actions.act_url', 'url': self.get_start_url(), 'target': 'new'}

    @api.model_create_multi
    def create(self, vals_list):
        Survey = self.env['survey.survey'].sudo()
        for vals in vals_list:
            sid = vals.get('survey_id')
            if sid and Survey.browse(sid)._bunna_is_anonymous():
                vals['partner_id'] = False
                vals['email'] = False
                vals['nickname'] = False
        return super().create(vals_list)

    def write(self, vals):
        if any(k in vals for k in ('partner_id', 'email', 'nickname')):
            if any(rec.survey_id._bunna_is_anonymous() for rec in self):
                vals = dict(vals)
                vals['partner_id'] = False
                vals['email'] = False
                vals['nickname'] = False
        return super().write(vals)

    def read(self, fields=None, load='_classic_read'):
        res = super().read(fields=fields, load=load)
        if res:
            anon_ids = {rec.id for rec in self if rec.survey_id._bunna_is_anonymous()}
            if anon_ids:
                for row in res:
                    if row.get('id') in anon_ids:
                        if 'partner_id' in row:
                            row['partner_id'] = False
                        if 'email' in row:
                            row['email'] = False
                        if 'nickname' in row:
                            row['nickname'] = False
        if (not self.env.su and self
                and not self.env.context.get('_bunna_skip_access_log')
                and self.env.user.has_group('survey.group_survey_manager')):
            self.with_context(_bunna_skip_access_log=True).env['bunna.access.log'].log_access(
                'survey.user_input', self, 'read', _("Viewed survey response records."))
        return res


class SurveyUserInputLine(models.Model):
    _inherit = 'survey.user_input.line'

    bunna_sentiment_label = fields.Selection([
        ('positive', 'Positive'),
        ('neutral', 'Neutral'),
        ('negative', 'Negative'),
    ], string="Sentiment", index=True)
    bunna_sentiment_score = fields.Float(string="Sentiment Score")
    bunna_tag_ids = fields.Many2many(
        'bunna.response.tag', 'bunna_survey_line_tag_rel', 'line_id', 'tag_id',
        string="Analysis Tags")

    def _bunna_compute_sentiment(self):
        service = self.env['bunna.sentiment.service']
        for line in self:
            text = line.value_text_box or line.value_char_box
            if text and line.question_id.question_type in ('char_box', 'text_box'):
                res = service.analyze_text(text)
                line.bunna_sentiment_label = res['label']
                line.bunna_sentiment_score = res['score']

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines._bunna_compute_sentiment()
        return lines

    def write(self, vals):
        res = super().write(vals)
        if 'value_text_box' in vals or 'value_char_box' in vals:
            self._bunna_compute_sentiment()
        return res
