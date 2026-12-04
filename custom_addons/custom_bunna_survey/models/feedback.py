from datetime import timedelta
import json

from odoo import _, api, fields, models
from odoo.exceptions import UserError

MANAGER_GROUP = 'custom_bunna_survey.group_bunna_feedback_manager'
HANDLER_GROUP = 'custom_bunna_survey.group_bunna_feedback_handler'


class BunnaFeedbackCategory(models.Model):
    _name = 'bunna.feedback.category'
    _description = "Anonymous Feedback Category"
    _order = 'sequence, name'

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    description = fields.Text(translate=True)
    sla_days = fields.Integer(string="Resolution Target (days)", default=7)
    handler_user_ids = fields.Many2many('res.users', string="Handlers")


class BunnaFeedbackStatusLog(models.Model):
    """Tracks HR status transitions on anonymous feedback without storing submitter data."""

    _name = 'bunna.feedback.status.log'
    _description = "Anonymous Feedback Status Log"
    _order = 'changed_at desc, id desc'

    feedback_id = fields.Many2one('bunna.feedback', required=True, ondelete='cascade', index=True)
    from_state = fields.Char(readonly=True)
    to_state = fields.Char(readonly=True)
    changed_by = fields.Many2one('res.users', string="Changed By", readonly=True, default=lambda self: self.env.user)
    changed_at = fields.Datetime(string="Changed On", readonly=True, default=fields.Datetime.now)
    note = fields.Char()

    def write(self, vals):
        raise UserError(_("Feedback status logs are immutable and cannot be modified."))

    def unlink(self):
        if not self.env.context.get('bunna_retention_purge'):
            raise UserError(_("Feedback status logs are immutable and cannot be deleted."))
        return super().unlink()


class BunnaFeedback(models.Model):
    _name = 'bunna.feedback'
    _description = "Anonymous Feedback"
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'submitted_at desc, id desc'

    name = fields.Char(string="Reference", readonly=True, copy=False, default='New')
    category_id = fields.Many2one('bunna.feedback.category', required=True, tracking=True)
    department_id = fields.Many2one('hr.department', string="Department Concerned")
    subject = fields.Char(required=True)
    encrypted_payload = fields.Text(string="Encrypted Content", readonly=True, copy=False)
    description = fields.Text(
        compute='_compute_sensitive_fields', inverse='_inverse_sensitive_fields',
        string="Description")
    priority = fields.Selection(
        [('0', 'Low'), ('1', 'Normal'), ('2', 'High'), ('3', 'Urgent')],
        default='1', tracking=True)
    state = fields.Selection([
        ('submitted', 'Submitted'),
        ('review', 'Under Review'),
        ('reviewed', 'Reviewed'),
        ('actioned', 'Actioned'),
        ('closed', 'Closed'),
    ], default='submitted', required=True, tracking=True, index=True, copy=False)
    handler_id = fields.Many2one('res.users', string="Handler", tracking=True)
    initiated_by_id = fields.Many2one('res.users', string="Initiated By", readonly=True, copy=False)
    reviewed_by_id = fields.Many2one('res.users', string="Reviewed By", readonly=True, copy=False)
    closed_by_id = fields.Many2one('res.users', string="Closed By", readonly=True, copy=False)
    submitted_at = fields.Datetime(
        string="Submitted At (Rounded)", readonly=True, copy=False,
        help="Timestamp rounded to hour or day to prevent timing correlation.")
    due_date = fields.Date(string="Target Date")
    is_overdue = fields.Boolean(compute='_compute_is_overdue', search='_search_is_overdue')
    overdue_notified = fields.Boolean(copy=False)
    resolved_date = fields.Datetime(readonly=True, copy=False)
    internal_response = fields.Text(
        compute='_compute_sensitive_fields', inverse='_inverse_sensitive_fields',
        string="Internal Response")
    action_taken = fields.Text(
        compute='_compute_sensitive_fields', inverse='_inverse_sensitive_fields',
        string="Action Taken")
    resolution_note = fields.Text(
        compute='_compute_sensitive_fields', inverse='_inverse_sensitive_fields',
        string="Resolution Notes")
    sentiment_label = fields.Selection([
        ('positive', 'Positive'),
        ('neutral', 'Neutral'),
        ('negative', 'Negative'),
    ], string="Sentiment", index=True)
    sentiment_score = fields.Float(string="Sentiment Score")
    status_log_ids = fields.One2many('bunna.feedback.status.log', 'feedback_id', string="Status History")
    attachment_count = fields.Integer(compute='_compute_attachment_count', string="Files")

    # ------------------------------------------------------------------
    # Encryption at rest for sensitive feedback text
    # ------------------------------------------------------------------
    _SENSITIVE_FIELDS = ('description', 'internal_response', 'action_taken', 'resolution_note')

    def _read_sensitive_dict(self):
        self.ensure_one()
        if not self.encrypted_payload:
            return {}
        raw = self.env['bunna.encryption.service'].decrypt_text(self.encrypted_payload)
        if not raw:
            return {}
        try:
            data = json.loads(raw)
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}

    @api.depends('encrypted_payload')
    def _compute_sensitive_fields(self):
        for rec in self:
            data = rec._read_sensitive_dict()
            for fname in self._SENSITIVE_FIELDS:
                rec[fname] = data.get(fname, '') or ''

    def _inverse_sensitive_fields(self):
        Enc = self.env['bunna.encryption.service']
        for rec in self:
            data = rec._read_sensitive_dict()
            for fname in self._SENSITIVE_FIELDS:
                data[fname] = rec[fname] or ''
            rec.sudo().with_context(bunna_skip_audit_write=True).write({
                'encrypted_payload': Enc.encrypt_text(json.dumps(data, ensure_ascii=False)),
            })

    # ------------------------------------------------------------------
    @api.depends('due_date', 'state')
    def _compute_is_overdue(self):
        today = fields.Date.context_today(self)
        for rec in self:
            rec.is_overdue = bool(
                rec.due_date and rec.due_date < today
                and rec.state in ('submitted', 'review', 'reviewed'))

    def _search_is_overdue(self, operator, value):
        today = fields.Date.context_today(self)
        domain = [('due_date', '<', today), ('state', 'in', ('submitted', 'review', 'reviewed'))]
        if operator in ('in', 'not in'):
            vals = set(value)
            positive = (operator == 'in' and True in vals) or (operator == 'not in' and False in vals)
        else:
            positive = (operator == '=' and bool(value)) or (operator == '!=' and not value)
        if positive:
            return domain
        return ['|', ('due_date', '=', False), '|', ('due_date', '>=', today),
                ('state', 'not in', ('submitted', 'review', 'reviewed'))]

    def _compute_attachment_count(self):
        data = self.env['ir.attachment'].sudo()._read_group(
            [('res_model', '=', self._name), ('res_id', 'in', self.ids)],
            ['res_id'], ['__count'])
        counts = dict(data)
        for rec in self:
            rec.attachment_count = counts.get(rec.id, 0)

    # ------------------------------------------------------------------
    @api.model
    def _rounded_timestamp(self):
        """Round submission timestamp to hour or day per config parameter."""
        now = fields.Datetime.now()
        precision = self.env['ir.config_parameter'].sudo().get_param(
            'custom_bunna_survey.feedback_timestamp_precision', 'hour')
        if precision == 'day':
            return now.replace(hour=0, minute=0, second=0, microsecond=0)
        return now.replace(minute=0, second=0, microsecond=0)

    @api.model_create_multi
    def create(self, vals_list):
        sentiment_svc = self.env['bunna.sentiment.service']
        Enc = self.env['bunna.encryption.service']
        for vals in vals_list:
            if not vals.get('description') and not vals.get('encrypted_payload'):
                raise UserError(_("Feedback description is required."))
            vals['name'] = self.env['ir.sequence'].sudo().next_by_code('bunna.feedback') or 'New'
            if not vals.get('submitted_at'):
                vals['submitted_at'] = self._rounded_timestamp()
            if not vals.get('due_date') and vals.get('category_id'):
                category = self.env['bunna.feedback.category'].sudo().browse(vals['category_id'])
                if category.sla_days:
                    vals['due_date'] = fields.Date.add(fields.Date.context_today(self), days=category.sla_days)
            if not self.env.user._is_public():
                vals.setdefault('initiated_by_id', self.env.user.id)
            text = f"{vals.get('subject', '')} {vals.get('description', '')}".strip()
            if text:
                res = sentiment_svc.analyze_text(text)
                vals.setdefault('sentiment_label', res['label'])
                vals.setdefault('sentiment_score', res['score'])
            if not vals.get('encrypted_payload'):
                payload = {f: vals.get(f, '') or '' for f in self._SENSITIVE_FIELDS}
                vals['encrypted_payload'] = Enc.encrypt_text(json.dumps(payload, ensure_ascii=False))
        records = super().create(vals_list)
        records._bunna_notify_handlers()
        self.env['bunna.survey.audit.log'].log_event(
            None, 'create', _("Anonymous feedback submitted."),
            new_values=json.dumps({'count': len(records)}, default=str),
            feedback=records[:1] if len(records) == 1 else None,
        )
        return records

    def read(self, fields=None, load='_classic_read'):
        res = super().read(fields=fields, load=load)
        if not self.env.su and self and not self.env.context.get('_bunna_skip_access_log'):
            self.with_context(_bunna_skip_access_log=True).env['bunna.access.log'].log_access(
                'bunna.feedback', self, 'read', _("Viewed anonymous feedback."))
        return res

    _AUDIT_TRACKED_FIELDS = ('state', 'priority', 'handler_id', 'category_id')

    def write(self, vals):
        tracked = [f for f in self._AUDIT_TRACKED_FIELDS if f in vals]
        before = {}
        if tracked and not self.env.context.get('bunna_skip_audit_write'):
            for rec in self:
                before[rec.id] = {f: rec[f].id if hasattr(rec[f], 'id') else rec[f] for f in tracked}
        res = super().write(vals)
        if tracked and not self.env.context.get('bunna_skip_audit_write'):
            Audit = self.env['bunna.survey.audit.log']
            for rec in self:
                prev_map = before.get(rec.id, {})
                new_map = {f: rec[f].id if hasattr(rec[f], 'id') else rec[f] for f in tracked}
                changed = {k: prev_map[k] for k in tracked if prev_map.get(k) != new_map.get(k)}
                if changed:
                    Audit.log_event(
                        None, 'update',
                        _("Updated feedback %s", rec.name),
                        previous_values=json.dumps(changed, default=str),
                        new_values=json.dumps({k: new_map[k] for k in changed}, default=str),
                        feedback=rec,
                    )
        return res

    def _bunna_get_handlers(self):
        self.ensure_one()
        handlers = self.category_id.handler_user_ids
        if not handlers:
            users = self.env['res.users'].sudo().search([('share', '=', False)])
            handlers = users.filtered(lambda u: u.has_group(MANAGER_GROUP))
        return handlers

    def _bunna_notify_handlers(self):
        Bus = self.env['bus.bus'].sudo()
        for rec in self:
            for user in rec._bunna_get_handlers():
                rec.sudo().activity_schedule(
                    'mail.mail_activity_data_todo', user_id=user.id,
                    date_deadline=rec.due_date or fields.Date.context_today(rec),
                    summary=_("New anonymous feedback: %s", rec.name))
                if user.partner_id:
                    Bus._sendone(user.partner_id, 'simple_notification', {
                        'title': _("New Anonymous Feedback"),
                        'message': _("%s (%s) requires review.", rec.name, rec.category_id.name),
                        'type': 'info',
                        'sticky': False,
                    })

    # ------------------------------------------------------------------
    # HR Workflow: Submitted -> Under Review -> Reviewed -> Actioned -> Closed
    # ------------------------------------------------------------------
    def _set_state(self, new_state, note=''):
        Log = self.env['bunna.feedback.status.log'].sudo()
        for rec in self:
            old_state = rec.state
            if old_state != new_state:
                Log.create({
                    'feedback_id': rec.id,
                    'from_state': old_state,
                    'to_state': new_state,
                    'changed_by': self.env.user.id,
                    'note': note,
                })
        self.write({'state': new_state})

    def _check_feedback_sod(self):
        """Enforce Segregation of Duties: no user can initiate, review, and close the same feedback."""
        if self.env.su:
            return
        user = self.env.user
        for rec in self:
            if rec.initiated_by_id == user and rec.reviewed_by_id == user:
                raise UserError(_(
                    "Segregation of Duties violation: the user who initiated and reviewed '%s' "
                    "cannot also action or close it.", rec.name
                ))

    def action_review(self):
        for rec in self:
            if not rec.handler_id:
                rec.handler_id = self.env.user
        self._set_state('review')

    def action_reviewed(self):
        for rec in self:
            rec.with_context(bunna_skip_audit_write=True).write({'reviewed_by_id': self.env.user.id})
        self._set_state('reviewed')

    def action_actioned(self):
        self._check_feedback_sod()
        for rec in self:
            if not (rec.action_taken or rec.resolution_note):
                raise UserError(_("Please record the action taken or resolution note before marking Actioned."))
        self._set_state('actioned')
        self.with_context(bunna_skip_audit_write=True).write({'resolved_date': fields.Datetime.now()})
        self.activity_feedback(['mail.mail_activity_data_todo'])

    def action_close(self):
        self._check_feedback_sod()
        for rec in self:
            rec.with_context(bunna_skip_audit_write=True).write({
                'closed_by_id': self.env.user.id,
                'resolved_date': rec.resolved_date or fields.Datetime.now(),
            })
        self._set_state('closed')
        self.activity_feedback(['mail.mail_activity_data_todo'])

    def action_view_attachments(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window', 'name': _("Attachments"),
            'res_model': 'ir.attachment', 'view_mode': 'list,form',
            'domain': [('res_model', '=', self._name), ('res_id', '=', self.id)],
            'context': {'create': False},
        }

    # ------------------------------------------------------------------
    # Cron
    # ------------------------------------------------------------------
    @api.model
    def _cron_bunna_overdue_alerts(self):
        today = fields.Date.context_today(self)
        overdue = self.search([
            ('state', 'in', ('submitted', 'review', 'reviewed')),
            ('due_date', '<', today), ('overdue_notified', '=', False),
        ])
        for rec in overdue:
            for user in (rec.handler_id or rec._bunna_get_handlers()):
                rec.sudo().activity_schedule(
                    'mail.mail_activity_data_todo', user_id=user.id,
                    date_deadline=rec.due_date,
                    summary=_("Overdue anonymous feedback: %s", rec.name))
            rec.overdue_notified = True
