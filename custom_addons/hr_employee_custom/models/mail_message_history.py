# -*- coding: utf-8 -*-
import logging
from datetime import timedelta

from odoo import api, fields, models, tools, _
from odoo.exceptions import UserError, ValidationError
from odoo.tools import html2plaintext

_logger = logging.getLogger(__name__)


class MailArchiveExecutionLog(models.Model):
    """Audit log recording every scheduled or manual Mail Message Archiving run."""
    _name = 'mail.archive.execution.log'
    _table = 'mail_archive_execution_log'
    _description = 'Mail Archiving Execution Log'
    _order = 'execution_date desc, id desc'

    name = fields.Char(string='Execution Reference', required=True, readonly=True, index=True)
    execution_date = fields.Datetime(string='Execution Started', required=True, default=fields.Datetime.now, readonly=True, index=True)
    finished_date = fields.Datetime(string='Execution Finished', readonly=True)
    trigger_mode = fields.Selection(
        [('cron', 'Scheduled Cron'), ('manual', 'Manual Run')],
        string='Trigger Mode',
        default='cron',
        required=True,
        readonly=True,
    )
    retention_days = fields.Integer(string='Retention (Days)', readonly=True)
    batch_size = fields.Integer(string='Batch Size', readonly=True)
    eligible_count = fields.Integer(string='Eligible Messages Found', readonly=True)
    archived_messages_count = fields.Integer(string='Archived Messages', readonly=True)
    archived_notifications_count = fields.Integer(string='Archived Notifications', readonly=True)
    preserved_attachments_count = fields.Integer(string='Preserved Attachment Links', readonly=True)
    failed_records_count = fields.Integer(string='Failed / Retried Later', readonly=True)
    state = fields.Selection(
        [
            ('running', 'Running'),
            ('done', 'Completed'),
            ('partial', 'Completed with Errors'),
            ('failed', 'Failed'),
        ],
        string='Status',
        default='running',
        required=True,
        readonly=True,
        index=True,
    )
    error_details = fields.Text(string='Errors / Diagnostic Notes', readonly=True)
    message_history_ids = fields.One2many(
        'mail.message.history',
        'archive_log_id',
        string='Archived Messages',
        readonly=True,
    )

    def write(self, vals):
        ctx = self.env.context
        if ctx.get('_mail_archive_internal') or ctx.get('install_mode') or ctx.get('module_loading'):
            return super().write(vals)
        raise UserError(_("Mail Archive Execution Logs are system-generated and read-only."))

    def unlink(self):
        ctx = self.env.context
        if ctx.get('install_mode') or ctx.get('uninstall_mode') or ctx.get('module_loading') or self.env.su:
            return super().unlink()
        raise UserError(_("Mail Archive Execution Logs cannot be deleted."))


class MailMessageHistory(models.Model):
    """Dedicated read-only archive table preserving historical mail.message records."""
    _name = 'mail.message.history'
    _table = 'mail_message_history'
    _description = 'Mail Message History'
    _order = 'original_create_date desc, id desc'
    _rec_name = 'display_title'

    original_message_id = fields.Integer(
        string='Original Message ID',
        required=True,
        readonly=True,
        index=True,
    )
    original_parent_id = fields.Integer(
        string='Original Parent Message ID',
        readonly=True,
        index=True,
    )
    archived_date = fields.Datetime(
        string='Archived Date',
        required=True,
        default=fields.Datetime.now,
        readonly=True,
        index=True,
    )
    archive_log_id = fields.Many2one(
        'mail.archive.execution.log',
        string='Archive Execution',
        ondelete='set null',
        readonly=True,
        index=True,
    )

    # Original audit timestamps / users
    original_create_uid = fields.Many2one('res.users', string='Created By (User)', ondelete='set null', readonly=True)
    original_create_date = fields.Datetime(string='Creation Date', readonly=True, index=True)
    original_write_uid = fields.Many2one('res.users', string='Last Updated By', ondelete='set null', readonly=True)
    original_write_date = fields.Datetime(string='Last Updated Date', readonly=True)

    # Message content and classification
    display_title = fields.Char(string='Summary', compute='_compute_display_title', store=False)
    subject = fields.Char(string='Subject', readonly=True, index=True)
    date = fields.Datetime(string='Message Date', readonly=True, index=True)
    body = fields.Html(string='Message Content', sanitize_style=False, readonly=True)
    preview = fields.Char(string='Preview', compute='_compute_preview', store=False)
    message_type = fields.Selection(
        [
            ('email', 'Incoming Email'),
            ('comment', 'Comment'),
            ('email_outgoing', 'Outgoing Email'),
            ('notification', 'System Notification'),
            ('auto_comment', 'Automated Targeted Notification'),
            ('out_of_office', 'Out-of-office Message'),
            ('user_notification', 'User Specific Notification'),
        ],
        string='Message Type',
        readonly=True,
        index=True,
    )
    subtype_id = fields.Many2one('mail.message.subtype', string='Subtype', ondelete='set null', readonly=True, index=True)
    subtype_name = fields.Char(string='Subtype Snapshot', readonly=True)
    mail_activity_type_id = fields.Many2one('mail.activity.type', string='Activity Type', ondelete='set null', readonly=True)
    is_internal = fields.Boolean(string='Employee Only', readonly=True)

    # Origin & recipients
    author_id = fields.Many2one('res.partner', string='Author / Sender', ondelete='set null', readonly=True, index=True)
    author_name = fields.Char(string='Sender Snapshot', readonly=True)
    email_from = fields.Char(string='From Email', readonly=True, index=True)
    author_guest_id = fields.Many2one('mail.guest', string='Guest Author', ondelete='set null', readonly=True)
    partner_ids = fields.Many2many(
        'res.partner',
        'mail_message_history_res_partner_rel',
        'history_message_id',
        'partner_id',
        string='Recipients',
        readonly=True,
    )
    recipient_summary = fields.Char(string='Recipients Summary', readonly=True, index=True)
    incoming_email_to = fields.Text(string='Incoming Emails To', readonly=True)
    incoming_email_cc = fields.Char(string='Incoming Emails Cc', readonly=True)
    outgoing_email_to = fields.Char(string='Outgoing Emails To', readonly=True)
    message_id = fields.Char(string='Message-ID Header', readonly=True)
    reply_to = fields.Char(string='Reply-To', readonly=True)
    pinned_at = fields.Datetime(string='Pinned At', readonly=True)

    # Related document metadata
    model = fields.Char(string='Related Model', readonly=True, index=True)
    res_id = fields.Integer(string='Related Record ID', readonly=True, index=True)
    record_name = fields.Char(string='Related Document', readonly=True, index=True)
    record_company_id = fields.Many2one('res.company', string='Company', ondelete='set null', readonly=True)
    record_alias_domain_id = fields.Many2one('mail.alias.domain', string='Alias Domain', ondelete='set null', readonly=True)

    # Tracking, attachments & notifications
    tracking_summary = fields.Text(string='Field Tracking Snapshot', readonly=True)
    attachment_ids = fields.Many2many(
        'ir.attachment',
        'mail_message_history_attachment_rel',
        'history_message_id',
        'attachment_id',
        string='Attachments',
        readonly=True,
    )
    attachment_count = fields.Integer(string='Attachments', compute='_compute_counts', store=False)
    notification_ids = fields.One2many(
        'mail.notification.history',
        'history_message_id',
        string='Archived Notifications',
        readonly=True,
    )
    notification_count = fields.Integer(string='Notifications', compute='_compute_counts', store=False)
    has_failure = fields.Boolean(string='Has Delivery Failure', compute='_compute_has_failure', store=True, index=True)

    _uniq_original_message_id = models.Constraint(
        'UNIQUE(original_message_id)',
        'Each active mail.message record can only be archived once.',
    )

    def init(self):
        cr = self.env.cr
        cr.execute("""
            CREATE INDEX IF NOT EXISTS idx_mmh_model_res_id
                ON mail_message_history (model, res_id);
            CREATE INDEX IF NOT EXISTS idx_mmh_orig_create_date
                ON mail_message_history (original_create_date DESC, id DESC);
            CREATE INDEX IF NOT EXISTS idx_mmh_author_create_date
                ON mail_message_history (author_id, original_create_date DESC);
            CREATE INDEX IF NOT EXISTS idx_mmh_type_create_date
                ON mail_message_history (message_type, original_create_date DESC);
        """)

    @api.depends('subject', 'record_name', 'model', 'original_message_id')
    def _compute_display_title(self):
        for rec in self:
            title = rec.subject or rec.record_name or rec.model or _('Message')
            rec.display_title = f"{title} (#{rec.original_message_id})"

    @api.depends('body', 'subject', 'tracking_summary')
    def _compute_preview(self):
        for rec in self:
            txt = ''
            if rec.body:
                txt = html2plaintext(rec.body or '').strip()
            if not txt and rec.tracking_summary:
                txt = rec.tracking_summary.strip()
            if not txt:
                txt = rec.subject or ''
            txt = ' '.join(txt.split())
            rec.preview = (txt[:140] + '...') if len(txt) > 140 else txt

    @api.depends('attachment_ids', 'notification_ids')
    def _compute_counts(self):
        for rec in self:
            rec.attachment_count = len(rec.attachment_ids)
            rec.notification_count = len(rec.notification_ids)

    @api.depends('notification_ids.notification_status')
    def _compute_has_failure(self):
        for rec in self:
            rec.has_failure = any(
                n.notification_status in ('bounce', 'exception', 'canceled')
                for n in rec.notification_ids
            )

    def write(self, vals):
        ctx = self.env.context
        if ctx.get('_mail_archive_internal') or ctx.get('install_mode') or ctx.get('module_loading'):
            return super().write(vals)
        raise UserError(_("Archived Mail Message History records are strictly read-only."))

    def unlink(self):
        ctx = self.env.context
        if ctx.get('install_mode') or ctx.get('uninstall_mode') or ctx.get('module_loading'):
            return super().unlink()
        raise UserError(_("Archived Mail Message History records cannot be deleted to preserve audit integrity."))

    def action_open_document(self):
        """Open the related business record if both model and record still exist."""
        self.ensure_one()
        if not self.model or not self.res_id or self.model not in self.env:
            raise UserError(_("No active related document is available for this archived message."))
        doc = self.env[self.model].sudo().browse(self.res_id).exists()
        if not doc:
            raise UserError(
                _("The related record (%s #%s) no longer exists in the database.")
                % (self.model, self.res_id)
            )
        return {
            'type': 'ir.actions.act_window',
            'res_model': self.model,
            'res_id': self.res_id,
            'view_mode': 'form',
            'target': 'current',
        }

    # ------------------------------------------------------------------
    # SCHEDULED ARCHIVING ENGINE
    # ------------------------------------------------------------------

    @api.model
    def _fetch_eligible_message_ids(
        self,
        cutoff_dt=False,
        limit=1000,
        exclude_discuss=False,
        only_read_notifs=False,
        protect_pending=False,
        protect_pinned=False,
        skip_ids=None,
    ):
        """Select a bounded batch of active mail.message IDs matching the active policy."""
        cr = self.env.cr
        params = []
        where_clauses = [
            """NOT EXISTS (
                SELECT 1 FROM mail_message_history mmh
                WHERE mmh.original_message_id = m.id
            )"""
        ]

        if cutoff_dt:
            where_clauses.append("COALESCE(m.create_date, m.date) < %s")
            params.append(cutoff_dt)
            where_clauses.append("""
                NOT EXISTS (
                    SELECT 1 FROM mail_message c
                    WHERE c.parent_id = m.id
                      AND COALESCE(c.create_date, c.date) >= %s
                )
            """)
            params.append(cutoff_dt)

        if protect_pinned:
            where_clauses.append("m.pinned_at IS NULL")

        if protect_pending:
            where_clauses.append("""
                NOT EXISTS (
                    SELECT 1 FROM mail_mail mm
                    WHERE mm.mail_message_id = m.id
                      AND mm.state = 'outgoing'
                )
            """)
            cr.execute("SELECT to_regclass('public.mail_message_schedule')")
            if cr.fetchone()[0]:
                where_clauses.append("""
                    NOT EXISTS (
                        SELECT 1 FROM mail_message_schedule mms
                        WHERE mms.mail_message_id = m.id
                    )
                """)

        if only_read_notifs:
            where_clauses.append("""
                NOT EXISTS (
                    SELECT 1 FROM mail_notification mn
                    WHERE mn.mail_message_id = m.id
                      AND (mn.notification_status IN ('ready', 'process') OR mn.is_read IS NOT TRUE)
                )
            """)
        elif protect_pending:
            where_clauses.append("""
                NOT EXISTS (
                    SELECT 1 FROM mail_notification mn
                    WHERE mn.mail_message_id = m.id
                      AND mn.notification_status IN ('ready', 'process')
                )
            """)

        if exclude_discuss:
            where_clauses.append("COALESCE(m.model, '') != 'discuss.channel'")
            cr.execute("SELECT to_regclass('public.discuss_channel_member')")
            if cr.fetchone()[0]:
                where_clauses.append("""
                    NOT EXISTS (
                        SELECT 1 FROM discuss_channel_member dcm
                        WHERE dcm.fetched_message_id = m.id OR dcm.seen_message_id = m.id
                    )
                """)
            cr.execute("SELECT to_regclass('public.discuss_channel')")
            if cr.fetchone()[0]:
                where_clauses.append("""
                    NOT EXISTS (
                        SELECT 1 FROM discuss_channel dc
                        WHERE dc.from_message_id = m.id
                    )
                """)
            cr.execute("SELECT to_regclass('public.discuss_call_history')")
            if cr.fetchone()[0]:
                where_clauses.append("""
                    NOT EXISTS (
                        SELECT 1 FROM discuss_call_history dch
                        WHERE dch.start_call_message_id = m.id
                    )
                """)

        if skip_ids:
            where_clauses.append("NOT (m.id = ANY(%s))")
            params.append(list(skip_ids))

        params.append(int(limit))

        sql = f"""
            SELECT m.id
            FROM mail_message m
            WHERE {' AND '.join(where_clauses)}
            ORDER BY m.id ASC
            LIMIT %s
        """
        cr.execute(sql, tuple(params))
        return [row[0] for row in cr.fetchall()]

    @api.model
    def _resolve_record_names(self, msg_ids):
        """Resolve human-readable document names before deleting active mail.message records."""
        cr = self.env.cr
        cr.execute(
            "SELECT id, model, res_id FROM mail_message WHERE id = ANY(%s) AND model IS NOT NULL AND res_id IS NOT NULL",
            (list(msg_ids),),
        )
        rows = cr.fetchall()
        by_model = {}
        for mid, model_name, res_id in rows:
            if model_name and res_id and model_name in self.env:
                by_model.setdefault(model_name, []).append((mid, res_id))

        names_by_msg = {}
        for model_name, pairs in by_model.items():
            res_ids = list({rid for _mid, rid in pairs})
            name_map = {}
            try:
                Model = self.env[model_name].sudo().with_context(active_test=False)
                recs = Model.browse(res_ids).exists()
                for rec in recs:
                    try:
                        name_map[rec.id] = rec.display_name or f"{model_name} #{rec.id}"
                    except Exception:
                        name_map[rec.id] = f"{model_name} #{rec.id}"
            except Exception:
                pass
            for mid, rid in pairs:
                names_by_msg[mid] = name_map.get(rid, f"{model_name} #{rid}")
        return names_by_msg

    @api.model
    def _build_tracking_summaries(self, msg_ids):
        """Snapshot mail_tracking_value diffs into plain text prior to message deletion."""
        cr = self.env.cr
        cr.execute("SELECT to_regclass('public.mail_tracking_value')")
        if not cr.fetchone()[0]:
            return {}
        cr.execute("""
            SELECT
                tv.mail_message_id,
                COALESCE(f.field_description->>'en_US', f.name, tv.field_id::text, 'Field') AS field_label,
                COALESCE(
                    NULLIF(tv.old_value_char, ''),
                    NULLIF(tv.old_value_text, ''),
                    tv.old_value_datetime::text,
                    tv.old_value_float::text,
                    tv.old_value_integer::text,
                    'Empty'
                ) AS old_val,
                COALESCE(
                    NULLIF(tv.new_value_char, ''),
                    NULLIF(tv.new_value_text, ''),
                    tv.new_value_datetime::text,
                    tv.new_value_float::text,
                    tv.new_value_integer::text,
                    'Empty'
                ) AS new_val
            FROM mail_tracking_value tv
            LEFT JOIN ir_model_fields f ON f.id = tv.field_id
            WHERE tv.mail_message_id = ANY(%s)
            ORDER BY tv.mail_message_id, tv.id
        """, (list(msg_ids),))
        grouped = {}
        for mid, label, old_v, new_v in cr.fetchall():
            grouped.setdefault(mid, []).append(f"{label}: {old_v} -> {new_v}")
        return {mid: "\n".join(lines) for mid, lines in grouped.items()}

    @api.model
    def _build_recipient_summaries(self, msg_ids):
        """Build comma-separated recipient summaries from partner rels and notifications."""
        cr = self.env.cr
        cr.execute("""
            SELECT rel.mail_message_id, string_agg(DISTINCT COALESCE(p.name, p.email, p.id::text), ', ')
            FROM mail_message_res_partner_rel rel
            JOIN res_partner p ON p.id = rel.res_partner_id
            WHERE rel.mail_message_id = ANY(%s)
            GROUP BY rel.mail_message_id
        """, (list(msg_ids),))
        res = {mid: summary for mid, summary in cr.fetchall() if summary}

        cr.execute("""
            SELECT mn.mail_message_id, string_agg(DISTINCT COALESCE(p.name, mn.mail_email_address, p.id::text), ', ')
            FROM mail_notification mn
            LEFT JOIN res_partner p ON p.id = mn.res_partner_id
            WHERE mn.mail_message_id = ANY(%s)
              AND (p.id IS NOT NULL OR COALESCE(mn.mail_email_address, '') != '')
            GROUP BY mn.mail_message_id
        """, (list(msg_ids),))
        for mid, n_summary in cr.fetchall():
            if not n_summary:
                continue
            if mid in res:
                existing = {x.strip() for x in res[mid].split(',')}
                extra = [x.strip() for x in n_summary.split(',') if x.strip() and x.strip() not in existing]
                if extra:
                    res[mid] = res[mid] + ', ' + ', '.join(extra)
            else:
                res[mid] = n_summary
        return res

    @api.model
    def _archive_batch_ids(self, msg_ids, log_id=False):
        """
        Archive a batch of active mail.message IDs atomically inside a savepoint:
        copy messages -> copy partner links -> copy & repoint attachments ->
        copy notifications -> verify 100% completeness -> delete active rows.
        Returns (archived_msgs, archived_notifs, preserved_attach_links).
        """
        if not msg_ids:
            return 0, 0, 0

        cr = self.env.cr
        now_dt = fields.Datetime.now()
        msg_ids = list(dict.fromkeys(msg_ids))

        record_names = self._resolve_record_names(msg_ids)
        tracking_map = self._build_tracking_summaries(msg_ids)
        recipient_map = self._build_recipient_summaries(msg_ids)

        with cr.savepoint():
            # 1. Copy eligible mail_message rows into mail_message_history
            cr.execute("""
                INSERT INTO mail_message_history (
                    original_message_id,
                    original_parent_id,
                    archived_date,
                    archive_log_id,
                    original_create_uid,
                    original_create_date,
                    original_write_uid,
                    original_write_date,
                    subject,
                    date,
                    body,
                    message_type,
                    subtype_id,
                    subtype_name,
                    mail_activity_type_id,
                    is_internal,
                    author_id,
                    author_name,
                    email_from,
                    author_guest_id,
                    recipient_summary,
                    incoming_email_to,
                    incoming_email_cc,
                    outgoing_email_to,
                    message_id,
                    reply_to,
                    pinned_at,
                    model,
                    res_id,
                    record_name,
                    record_company_id,
                    record_alias_domain_id,
                    tracking_summary,
                    has_failure,
                    create_uid,
                    create_date,
                    write_uid,
                    write_date
                )
                SELECT
                    m.id,
                    m.parent_id,
                    %s,
                    %s,
                    m.create_uid,
                    m.create_date,
                    m.write_uid,
                    m.write_date,
                    m.subject,
                    m.date,
                    m.body,
                    m.message_type,
                    m.subtype_id,
                    COALESCE(st.name->>'en_US', st.name::text),
                    m.mail_activity_type_id,
                    m.is_internal,
                    m.author_id,
                    COALESCE(ap.name, m.email_from),
                    m.email_from,
                    m.author_guest_id,
                    NULL,
                    m.incoming_email_to,
                    m.incoming_email_cc,
                    m.outgoing_email_to,
                    m.message_id,
                    m.reply_to,
                    m.pinned_at,
                    m.model,
                    m.res_id,
                    NULL,
                    m.record_company_id,
                    m.record_alias_domain_id,
                    NULL,
                    EXISTS (
                        SELECT 1 FROM mail_notification fn
                        WHERE fn.mail_message_id = m.id
                          AND fn.notification_status IN ('bounce', 'exception', 'canceled')
                    ),
                    COALESCE(m.create_uid, 1),
                    COALESCE(m.create_date, %s),
                    COALESCE(m.write_uid, 1),
                    COALESCE(m.write_date, %s)
                FROM mail_message m
                LEFT JOIN mail_message_subtype st ON st.id = m.subtype_id
                LEFT JOIN res_partner ap ON ap.id = m.author_id
                WHERE m.id = ANY(%s)
                  AND NOT EXISTS (
                      SELECT 1 FROM mail_message_history mmh
                      WHERE mmh.original_message_id = m.id
                  )
                ON CONFLICT (original_message_id) DO NOTHING
                RETURNING id, original_message_id
            """, (now_dt, log_id or None, now_dt, now_dt, msg_ids))
            inserted_pairs = cr.fetchall()
            hist_id_by_orig = {orig_id: hist_id for hist_id, orig_id in inserted_pairs}

            # Fetch any already-inserted history IDs in case of partial conflict fallback
            cr.execute(
                "SELECT id, original_message_id FROM mail_message_history WHERE original_message_id = ANY(%s)",
                (msg_ids,),
            )
            for hist_id, orig_id in cr.fetchall():
                hist_id_by_orig.setdefault(orig_id, hist_id)

            # Populate record_name, tracking_summary, recipient_summary cleanly via bulk update
            if hist_id_by_orig:
                meta_rows = []
                for orig_id, hist_id in hist_id_by_orig.items():
                    rname = record_names.get(orig_id)
                    tsum = tracking_map.get(orig_id)
                    rcpt = recipient_map.get(orig_id)
                    if rname or tsum or rcpt:
                        meta_rows.append((hist_id, rname, tsum, rcpt))
                if meta_rows:
                    cr.executemany("""
                        UPDATE mail_message_history
                        SET record_name = COALESCE(%s, record_name),
                            tracking_summary = COALESCE(%s, tracking_summary),
                            recipient_summary = COALESCE(%s, recipient_summary)
                        WHERE id = %s
                    """, [(r, t, rc, hid) for hid, r, t, rc in meta_rows])

            # 2. Preserve recipient M2M links
            cr.execute("""
                INSERT INTO mail_message_history_res_partner_rel (history_message_id, partner_id)
                SELECT h.id, rel.res_partner_id
                FROM mail_message_res_partner_rel rel
                JOIN mail_message_history h ON h.original_message_id = rel.mail_message_id
                WHERE rel.mail_message_id = ANY(%s)
                ON CONFLICT DO NOTHING
            """, (msg_ids,))

            # 3. Preserve attachment M2M links AND re-point standalone mail.message attachments so unlink/delete never loses files
            cr.execute("""
                INSERT INTO mail_message_history_attachment_rel (history_message_id, attachment_id)
                SELECT h.id, rel.attachment_id
                FROM message_attachment_rel rel
                JOIN mail_message_history h ON h.original_message_id = rel.message_id
                WHERE rel.message_id = ANY(%s)
                ON CONFLICT DO NOTHING
            """, (msg_ids,))
            attach_links_count = cr.rowcount or 0

            cr.execute("""
                UPDATE ir_attachment att
                SET res_model = 'mail.message.history',
                    res_id = h.id
                FROM mail_message_history h
                WHERE att.res_model = 'mail.message'
                  AND att.res_id = h.original_message_id
                  AND h.original_message_id = ANY(%s)
            """, (msg_ids,))

            # 4. Copy related mail_notification rows preserving original message-to-notification link
            cr.execute("""
                INSERT INTO mail_notification_history (
                    original_notification_id,
                    original_mail_message_id,
                    history_message_id,
                    original_mail_mail_id,
                    author_id,
                    res_partner_id,
                    recipient_name,
                    mail_email_address,
                    notification_type,
                    notification_status,
                    is_read,
                    read_date,
                    failure_type,
                    failure_reason,
                    sms_id_int,
                    sms_number,
                    letter_id,
                    archived_date,
                    create_uid,
                    create_date,
                    write_uid,
                    write_date
                )
                SELECT
                    n.id,
                    n.mail_message_id,
                    h.id,
                    n.mail_mail_id,
                    n.author_id,
                    n.res_partner_id,
                    COALESCE(rp.name, n.mail_email_address),
                    n.mail_email_address,
                    n.notification_type,
                    n.notification_status,
                    n.is_read,
                    n.read_date,
                    n.failure_type,
                    n.failure_reason,
                    n.sms_id_int,
                    n.sms_number,
                    n.letter_id,
                    %s,
                    1,
                    %s,
                    1,
                    %s
                FROM mail_notification n
                JOIN mail_message_history h ON h.original_message_id = n.mail_message_id
                LEFT JOIN res_partner rp ON rp.id = n.res_partner_id
                WHERE n.mail_message_id = ANY(%s)
                  AND NOT EXISTS (
                      SELECT 1 FROM mail_notification_history mnh
                      WHERE mnh.original_notification_id = n.id
                  )
                ON CONFLICT (original_notification_id) DO NOTHING
            """, (now_dt, now_dt, now_dt, msg_ids))
            archived_notifs = cr.rowcount or 0

            # 5. Strict Verification Gate before deleting active records
            cr.execute("""
                SELECT m_id FROM unnest(%s::int[]) AS m_id
                WHERE NOT EXISTS (
                    SELECT 1 FROM mail_message_history h WHERE h.original_message_id = m_id
                )
            """, (msg_ids,))
            missing_msgs = [r[0] for r in cr.fetchall()]
            if missing_msgs:
                raise ValidationError(_("Verification failed: archived messages missing for IDs %s") % missing_msgs[:10])

            cr.execute("""
                SELECT n.id FROM mail_notification n
                WHERE n.mail_message_id = ANY(%s)
                  AND NOT EXISTS (
                      SELECT 1 FROM mail_notification_history nh WHERE nh.original_notification_id = n.id
                  )
            """, (msg_ids,))
            missing_notifs = [r[0] for r in cr.fetchall()]
            if missing_notifs:
                raise ValidationError(_("Verification failed: archived notifications missing for IDs %s") % missing_notifs[:10])

            cr.execute("""
                SELECT rel.message_id, rel.attachment_id
                FROM message_attachment_rel rel
                JOIN mail_message_history h ON h.original_message_id = rel.message_id
                WHERE rel.message_id = ANY(%s)
                  AND NOT EXISTS (
                      SELECT 1 FROM mail_message_history_attachment_rel hrel
                      WHERE hrel.history_message_id = h.id AND hrel.attachment_id = rel.attachment_id
                  )
            """, (msg_ids,))
            missing_att = cr.fetchall()
            if missing_att:
                raise ValidationError(_("Verification failed: attachment links missing for %s") % missing_att[:10])

            cr.execute("""
                SELECT id FROM ir_attachment
                WHERE res_model = 'mail.message' AND res_id = ANY(%s)
            """, (msg_ids,))
            unmoved_att = [r[0] for r in cr.fetchall()]
            if unmoved_att:
                raise ValidationError(_("Verification failed: mail.message attachments not re-pointed %s") % unmoved_att[:10])

            # 6. Verified safe deletion of active mail.message rows
            # PostgreSQL ON DELETE CASCADE removes mail_notification, mail_tracking_value,
            # mail_message_res_partner_rel, message_attachment_rel, etc., without triggering
            # MailMessage.unlink()'s destructive ir.attachment cascade.
            cr.execute("DELETE FROM mail_message WHERE id = ANY(%s)", (msg_ids,))
            deleted_msgs = cr.rowcount or 0

        return deleted_msgs, archived_notifs, attach_links_count

    @api.model
    def _run_scheduled_archiving(self, trigger_mode='cron', retention_days=None, batch_size=None, max_batches=None):
        """Main entry point called by ir.cron or manual trigger from Policy Control Center."""
        cfg = self.env['bunna.notification.manager'].sudo().get_config()
        if trigger_mode == 'cron' and not cfg.archiving_enabled:
            return False

        ret_days = max(0, int(retention_days if retention_days is not None else (cfg.archive_retention_days or 0)))
        b_size = max(10, min(5000, int(batch_size if batch_size is not None else (cfg.archive_batch_size or 1000))))
        m_batches = max(0, int(max_batches if max_batches is not None else (cfg.archive_max_batches_per_run or 0)))
        exclude_discuss = bool(cfg.archive_exclude_discuss_channels)
        only_read = bool(cfg.archive_only_read_notifications)
        protect_pending = bool(cfg.archive_protect_pending_emails)
        protect_pinned = bool(cfg.archive_protect_pinned)

        now_dt = fields.Datetime.now()
        cutoff_dt = (now_dt - timedelta(days=ret_days)) if ret_days > 0 else False
        can_commit = (
            not tools.config.get('test_enable')
            and not self.env.context.get('no_archive_commit')
        )

        LogModel = self.env['mail.archive.execution.log'].sudo().with_context(_mail_archive_internal=True)
        log_rec = LogModel.create({
            'name': f"ARCH/{now_dt.strftime('%Y-%m-%d %H:%M:%S')}",
            'execution_date': now_dt,
            'trigger_mode': trigger_mode,
            'retention_days': ret_days,
            'batch_size': b_size,
            'state': 'running',
        })
        if can_commit:
            self.env.cr.commit()

        total_eligible = 0
        total_msgs = 0
        total_notifs = 0
        total_atts = 0
        failed_count = 0
        errors = []
        failed_ids = set()

        try:
            batch_idx = 0
            while m_batches == 0 or batch_idx < m_batches:
                batch_idx += 1
                batch_ids = self._fetch_eligible_message_ids(
                    cutoff_dt=cutoff_dt,
                    limit=b_size,
                    exclude_discuss=exclude_discuss,
                    only_read_notifs=only_read,
                    protect_pending=protect_pending,
                    protect_pinned=protect_pinned,
                    skip_ids=failed_ids or None,
                )
                if not batch_ids:
                    break
                total_eligible += len(batch_ids)
                try:
                    m_cnt, n_cnt, a_cnt = self._archive_batch_ids(batch_ids, log_id=log_rec.id)
                    total_msgs += m_cnt
                    total_notifs += n_cnt
                    total_atts += a_cnt
                except Exception as batch_err:
                    _logger.warning("Mail archive batch failed (%s IDs), falling back to per-record isolation: %s", len(batch_ids), batch_err)
                    for single_id in batch_ids:
                        try:
                            m_cnt, n_cnt, a_cnt = self._archive_batch_ids([single_id], log_id=log_rec.id)
                            total_msgs += m_cnt
                            total_notifs += n_cnt
                            total_atts += a_cnt
                        except Exception as single_err:
                            failed_count += 1
                            failed_ids.add(single_id)
                            err_line = f"Message ID {single_id}: {single_err}"
                            errors.append(err_line)
                            _logger.exception("Mail archive failed for message ID %s", single_id)

                if can_commit:
                    self.env.cr.commit()
                    self.env.invalidate_all()

            final_state = 'partial' if failed_count else 'done'
            log_rec.write({
                'finished_date': fields.Datetime.now(),
                'eligible_count': total_eligible,
                'archived_messages_count': total_msgs,
                'archived_notifications_count': total_notifs,
                'preserved_attachments_count': total_atts,
                'failed_records_count': failed_count,
                'state': final_state,
                'error_details': "\n".join(errors[:100]) if errors else False,
            })
        except Exception as fatal_err:
            errors.append(str(fatal_err))
            _logger.exception("Scheduled mail archiving failed fatally")
            log_rec.write({
                'finished_date': fields.Datetime.now(),
                'eligible_count': total_eligible,
                'archived_messages_count': total_msgs,
                'archived_notifications_count': total_notifs,
                'preserved_attachments_count': total_atts,
                'failed_records_count': failed_count,
                'state': 'failed',
                'error_details': "\n".join(errors[:100]),
            })

        self.env.registry.clear_cache()
        if can_commit:
            self.env.cr.commit()
        return log_rec


class MailNotificationHistory(models.Model):
    """Dedicated read-only archive table preserving historical mail.notification records."""
    _name = 'mail.notification.history'
    _table = 'mail_notification_history'
    _description = 'Mail Notification History'
    _order = 'original_notification_id desc'
    _rec_name = 'recipient_name'

    original_notification_id = fields.Integer(
        string='Original Notification ID',
        required=True,
        readonly=True,
        index=True,
    )
    original_mail_message_id = fields.Integer(
        string='Original Message ID',
        required=True,
        readonly=True,
        index=True,
    )
    history_message_id = fields.Many2one(
        'mail.message.history',
        string='Archived Message',
        required=True,
        ondelete='cascade',
        readonly=True,
        index=True,
    )
    original_mail_mail_id = fields.Integer(string='Original Mail ID', readonly=True)

    author_id = fields.Many2one('res.partner', string='Author', ondelete='set null', readonly=True, index=True)
    res_partner_id = fields.Many2one('res.partner', string='Recipient', ondelete='set null', readonly=True, index=True)
    recipient_name = fields.Char(string='Recipient Snapshot', readonly=True)
    mail_email_address = fields.Char(string='Recipient Email', readonly=True, index=True)

    notification_type = fields.Selection(
        [('inbox', 'Inbox'), ('email', 'Email')],
        string='Notification Type',
        readonly=True,
        index=True,
    )
    notification_status = fields.Selection(
        [
            ('ready', 'Ready to Send'),
            ('process', 'Processing'),
            ('pending', 'Sent'),
            ('sent', 'Delivered'),
            ('bounce', 'Bounced'),
            ('exception', 'Exception'),
            ('canceled', 'Cancelled'),
        ],
        string='Status',
        readonly=True,
        index=True,
    )
    is_read = fields.Boolean(string='Is Read', readonly=True, index=True)
    read_date = fields.Datetime(string='Read Date', readonly=True)
    failure_type = fields.Selection(
        [
            ('unknown', 'Unknown error'),
            ('mail_bounce', 'Bounce'),
            ('mail_spam', 'Detected As Spam'),
            ('mail_email_invalid', 'Invalid email address'),
            ('mail_email_missing', 'Missing email address'),
            ('mail_from_invalid', 'Invalid from address'),
            ('mail_from_missing', 'Missing from address'),
            ('mail_smtp', 'Connection failed (outgoing mail server problem)'),
            ('mail_bl', 'Blacklisted Address'),
            ('mail_optout', 'Opted Out'),
            ('mail_dup', 'Duplicated Email'),
        ],
        string='Failure Type',
        readonly=True,
    )
    failure_reason = fields.Text(string='Failure Reason', readonly=True)
    sms_id_int = fields.Integer(string='SMS ID', readonly=True)
    sms_number = fields.Char(string='SMS Number', readonly=True)
    letter_id = fields.Integer(string='Snailmail Letter ID', readonly=True)
    archived_date = fields.Datetime(string='Archived Date', required=True, default=fields.Datetime.now, readonly=True, index=True)

    # Convenience related fields from parent history message
    message_subject = fields.Char(related='history_message_id.subject', string='Message Subject', store=False, readonly=True)
    message_model = fields.Char(related='history_message_id.model', string='Related Model', store=False, readonly=True)
    message_res_id = fields.Integer(related='history_message_id.res_id', string='Related Record ID', store=False, readonly=True)
    message_create_date = fields.Datetime(related='history_message_id.original_create_date', string='Message Created On', store=False, readonly=True)

    _uniq_original_notification_id = models.Constraint(
        'UNIQUE(original_notification_id)',
        'Each active mail.notification record can only be archived once.',
    )

    def init(self):
        cr = self.env.cr
        cr.execute("""
            CREATE INDEX IF NOT EXISTS idx_mnh_hist_msg_partner
                ON mail_notification_history (history_message_id, res_partner_id);
            CREATE INDEX IF NOT EXISTS idx_mnh_partner_status_read
                ON mail_notification_history (res_partner_id, notification_status, is_read);
            CREATE INDEX IF NOT EXISTS idx_mnh_orig_msg_id
                ON mail_notification_history (original_mail_message_id);
        """)

    def write(self, vals):
        ctx = self.env.context
        if ctx.get('_mail_archive_internal') or ctx.get('install_mode') or ctx.get('module_loading'):
            return super().write(vals)
        raise UserError(_("Archived Mail Notification History records are strictly read-only."))

    def unlink(self):
        ctx = self.env.context
        if ctx.get('install_mode') or ctx.get('uninstall_mode') or ctx.get('module_loading'):
            return super().unlink()
        raise UserError(_("Archived Mail Notification History records cannot be deleted to preserve audit integrity."))
