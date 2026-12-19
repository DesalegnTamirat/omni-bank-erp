# -*- coding: utf-8 -*-
import base64
from datetime import timedelta
import logging
from markupsafe import Markup, escape
from odoo import api, Command, fields, models, _, SUPERUSER_ID
from odoo.tools import SQL
from odoo.tools.misc import file_open

_logger = logging.getLogger(__name__)


class SuccessionNotifyMixin(models.AbstractModel):
    _name = 'succession.notify.mixin'
    _description = 'Succession Management Notification Helper Mixin'

    @api.model
    def _get_group_users(self, *xmlids):
        """Return active internal users belonging to any of the given group XML IDs."""
        users = self.env['res.users'].sudo()
        for xmlid in xmlids:
            grp = self.env.ref(xmlid, raise_if_not_found=False)
            if grp:
                grp_users = grp.all_user_ids if hasattr(grp, 'all_user_ids') else grp.user_ids
                users |= grp_users
        return users.filtered(lambda u: u.active and not u.share and u.partner_id)

    def _get_record_web_url(self):
        self.ensure_one()
        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '').rstrip('/')
        return f"{base_url}/odoo/{self._name}/{self.id}"

    @api.model
    def _get_system_sender_partner(self):
        """Return a dedicated 'Succession Management' partner for automated/cron notifications."""
        Param = self.env['ir.config_parameter'].sudo()
        Partner = self.env['res.partner'].sudo().with_context(active_test=False)
        param_key = 'bunna_succession.system_sender_partner_id'
        pid_str = Param.get_param(param_key)
        partner = False
        if pid_str and pid_str.isdigit():
            partner = Partner.browse(int(pid_str)).exists()
        if not partner:
            partner = Partner.search([('name', '=', 'Succession Management')], limit=1)
        if not partner:
            vals = {
                'name': 'Succession Management',
                'is_company': True,
                'type': 'contact',
                'active': True,
            }
            try:
                with file_open('bunna_succession_management/static/description/icon.png', 'rb') as f:
                    vals['image_1920'] = base64.b64encode(f.read())
            except Exception:
                pass
            partner = Partner.create(vals)
        elif not partner.active:
            partner.active = True
        Param.set_param(param_key, str(partner.id))
        return partner

    @api.model
    def _build_record_button_html(self, model, res_id, record_url, summary, body_text, button_label, body_html=None):
        """Build sanitized HTML containing the message body and an Odoo SPA Open button."""
        inner_html = body_html if body_html is not None else Markup(
            f"<strong>{escape(summary)}</strong><br/><span>{escape(body_text)}</span>"
        )
        return Markup(
            f"<div>{inner_html}</div>"
            f"<div style='margin-top: 8px;'>"
            f"<a href='{escape(record_url)}' "
            f"data-oe-model='{escape(model)}' "
            f"data-oe-id='{int(res_id)}' "
            f"class='btn btn-sm btn-primary text-white text-decoration-none'>"
            f"{escape(button_label)}"
            f"</a></div>"
        )

    @api.model
    def _get_or_create_succession_chat(self, sender_partner, recipient_partner):
        """Find or create a 1-on-1 Discuss chat channel between sender_partner and recipient_partner."""
        if not recipient_partner:
            return self.env['discuss.channel'].sudo()
        if not sender_partner or sender_partner.id == recipient_partner.id:
            sender_partner = self._get_system_sender_partner()
        if sender_partner.id == recipient_partner.id:
            return self.env['discuss.channel'].sudo()

        Channel = self.env['discuss.channel'].sudo()
        ChannelMember = self.env['discuss.channel.member'].sudo()
        Channel.flush_model()
        ChannelMember.flush_model()

        partners = sender_partner | recipient_partner
        self.env.cr.execute(
            SQL(
                """
                SELECT M.channel_id
                FROM discuss_channel C, discuss_channel_member M
                WHERE M.channel_id = C.id
                    AND M.partner_id IN %(partner_ids)s
                    AND C.channel_type LIKE 'chat'
                    AND NOT EXISTS (
                        SELECT 1
                        FROM discuss_channel_member M2
                        WHERE M2.channel_id = C.id
                            AND M2.partner_id NOT IN %(partner_ids)s
                    )
                GROUP BY M.channel_id
                HAVING ARRAY_AGG(DISTINCT M.partner_id ORDER BY M.partner_id) = %(sorted_partner_ids)s
                LIMIT 1
                """,
                partner_ids=tuple(partners.ids),
                sorted_partner_ids=sorted(partners.ids),
            )
        )
        row = self.env.cr.dictfetchone()
        now = fields.Datetime.now()
        last_interest_dt = now - timedelta(seconds=1)
        if row and row.get('channel_id'):
            channel = Channel.browse(row['channel_id'])
            rec_member = channel.channel_member_ids.filtered(lambda m: m.partner_id.id == recipient_partner.id)
            if rec_member:
                rec_member.write({'last_interest_dt': last_interest_dt, 'unpin_dt': False})
            channel._broadcast(recipient_partner.ids)
            return channel

        channel = Channel.with_context(install_mode=True).create({
            'channel_member_ids': [
                Command.create({
                    'partner_id': sender_partner.id,
                    'last_interest_dt': last_interest_dt,
                    'unpin_dt': now,
                }),
                Command.create({
                    'partner_id': recipient_partner.id,
                    'last_interest_dt': last_interest_dt,
                    'unpin_dt': False,
                }),
            ],
            'channel_type': 'chat',
            'last_interest_dt': last_interest_dt,
            'name': sender_partner.name,
        })
        channel._broadcast(recipient_partner.ids)
        return channel

    @api.model
    def open_notification_chat_for_record(self, model, res_id, message_id=False):
        """Ensure the record's alert message exists in a Succession Discuss DM and return its channel ID."""
        allowed_models = {
            'succession.critical.position': _('Open Critical Position'),
            'succession.candidate': _('Open Candidate'),
            'succession.development.plan': _('Open Development Plan'),
        }
        if model not in allowed_models or not res_id:
            return False
        rec = self.env[model].browse(int(res_id)).exists()
        if not rec:
            return False
        rec.check_access('read')

        user_partner = self.env.user.partner_id
        if not user_partner:
            return False

        sys_partner = self._get_system_sender_partner()
        root_pid = self.env.ref('base.partner_root').id
        msg = False
        if message_id:
            msg = self.env['mail.message'].sudo().browse(int(message_id)).exists()
        if not msg:
            msg = self.env['mail.message'].sudo().search([
                ('model', '=', model),
                ('res_id', '=', rec.id),
                ('message_type', 'in', ['notification', 'comment']),
                ('subject', '!=', False),
            ], order='id desc', limit=1)
        if not msg:
            msg = self.env['mail.message'].sudo().search([
                ('model', '=', model),
                ('res_id', '=', rec.id),
                ('message_type', 'in', ['notification', 'comment']),
            ], order='id desc', limit=1)

        sender_partner = sys_partner
        if msg and msg.author_id and msg.author_id.id not in (root_pid, user_partner.id):
            sender_partner = msg.author_id

        channel = self._get_or_create_succession_chat(sender_partner, user_partner)
        if not channel:
            return False

        summary = (msg.subject if msg and msg.subject else rec.display_name) or _('Succession Notification')
        record_url = rec.sudo()._get_record_web_url() if hasattr(rec, '_get_record_web_url') else f"/odoo/{model}/{rec.id}"
        btn_label = allowed_models[model]
        marker = f'data-oe-id="{rec.id}"'
        model_marker = f'data-oe-model="{model}"'

        already_in_chat = False
        for existing in channel.sudo().message_ids[:15]:
            b = existing.body or ''
            if model_marker in b and marker in b and escape(summary) in b:
                already_in_chat = True
                break

        if not already_in_chat:
            if msg and msg.body:
                body_str = str(msg.body)
                if model_marker in body_str and marker in body_str:
                    post_html = Markup(body_str)
                else:
                    post_html = self._build_record_button_html(
                        model, rec.id, record_url, summary, '', btn_label, body_html=Markup(body_str)
                    )
            else:
                post_html = self._build_record_button_html(
                    model, rec.id, record_url, summary, rec.display_name, btn_label
                )
            channel.with_user(SUPERUSER_ID).with_context(mail_notify_noemail=True).message_post(
                body=post_html,
                author_id=sender_partner.id,
                message_type='comment',
                subtype_xmlid='mail.mt_comment',
            )
            channel._broadcast(user_partner.ids)
        return channel.id

    def _send_succession_notification(
        self,
        users,
        summary,
        body_text,
        body_html=None,
        button_label=None,
        date_deadline=None,
        schedule_todo=True,
        send_discuss=True,
        send_inbox=False,
        send_toast=False,
        toast_type='info',
        sender_mode='auto',
    ):
        """
        Dispatch Succession notifications reliably across Odoo UI channels without requiring SMTP:
        1) Clock To-Do Activity (`mail.activity`)
        2) Discuss Inbox (`mail.message` + `mail.notification` of type `inbox` + bus push)
        3) Discuss Direct Message from Succession Management / Acting User (`discuss.channel`)
        4) Live toast popup (`bus.bus` `simple_notification`)
        """
        unique_users = self.env['res.users'].sudo()
        for user in (users or self.env['res.users'].sudo()):
            if user and user.active and not user.share and user.partner_id:
                unique_users |= user
        if not unique_users:
            return

        Activity = self.env['mail.activity'].sudo()
        model_id = self.env['ir.model'].sudo()._get_id(self._name)
        deadline = date_deadline or fields.Date.today()
        btn_text = button_label or _('Open Record')

        # Always capture the real logged-in user's partner for the author, so the correct
        # avatar appears in the Notifications panel. Fall back to the system partner only
        # when there is genuinely no real user (cron jobs, SUPERUSER-only contexts).
        real_user_partner = None
        if self.env.uid and self.env.uid != SUPERUSER_ID and self.env.user.partner_id:
            real_user_partner = self.env.user.partner_id
        if sender_mode == 'system' or not real_user_partner:
            author_partner = self._get_system_sender_partner()
        else:
            author_partner = real_user_partner

        for rec in self.sudo():
            record_url = rec._get_record_web_url()
            full_html = self._build_record_button_html(
                rec._name, rec.id, record_url, summary, body_text, btn_text, body_html=body_html
            )

            # 1. Discuss Inbox notification (chatter message + inbox mail.notification + bus)
            if send_inbox and not send_discuss:
                try:
                    recipient_partner_ids = [u.partner_id.id for u in unique_users if u.partner_id]
                    # Use author_partner (real user) so the inbox entry shows the correct avatar,
                    # but execute the write itself as SUPERUSER to bypass record-level access rules.
                    msg = rec.with_user(SUPERUSER_ID).with_context(
                        mail_notify_noemail=True,
                        mail_notify_force_send=False,
                        mail_post_autofollow=False,
                        mail_create_nosubscribe=True,
                    ).message_post(
                        body=full_html,
                        subject=summary,
                        author_id=author_partner.id,
                        partner_ids=recipient_partner_ids,
                        message_type='notification',
                        subtype_xmlid='mail.mt_note',
                    )
                    recipients_data = [
                        {"id": u.partner_id.id, "uid": u.id, "notif": "inbox"}
                        for u in unique_users if u.partner_id
                    ]
                    if msg and recipients_data:
                        rec._notify_thread_by_inbox(msg, recipients_data)
                except Exception as exc:
                    _logger.warning("Inbox notification failed on %s(%s): %s", rec._name, rec.id, exc)

            # 2. Per-user To-Do Activity, OdooBot Discuss DM, and Live Toast
            for user in unique_users:
                if schedule_todo:
                    try:
                        existing = Activity.search([
                            ('res_model_id', '=', model_id),
                            ('res_id', '=', rec.id),
                            ('user_id', '=', user.id),
                            ('summary', '=', summary),
                        ], limit=1)
                        if not existing:
                            rec.with_context(mail_notify_noemail=True, mail_notify_force_send=False).activity_schedule(
                                'mail.mail_activity_data_todo',
                                user_id=user.id,
                                summary=summary,
                                note=body_text,
                                date_deadline=deadline,
                            )
                    except Exception as exc:
                        _logger.warning("Activity schedule failed for user %s on %s(%s): %s", user.id, rec._name, rec.id, exc)

                if send_discuss and user.id != self.env.user.id:
                    try:
                        chat_sender = author_partner
                        if not chat_sender or chat_sender.id == user.partner_id.id:
                            chat_sender = self._get_system_sender_partner()
                        channel = self._get_or_create_succession_chat(chat_sender, user.partner_id)
                        if channel:
                            channel.with_user(SUPERUSER_ID).with_context(mail_notify_noemail=True).message_post(
                                body=full_html,
                                author_id=chat_sender.id,
                                message_type='comment',
                                subtype_xmlid='mail.mt_comment',
                            )
                    except Exception as exc:
                        _logger.warning("Discuss DM failed for user %s on %s(%s): %s", user.id, rec._name, rec.id, exc)

                if send_toast and user.id != self.env.user.id:
                    try:
                        self.env['bus.bus'].sudo()._sendone(user.partner_id, 'simple_notification', {
                            'title': summary,
                            'message': body_text,
                            'type': toast_type,
                            'sticky': False,
                        })
                    except Exception as exc:
                        _logger.debug("Bus toast failed for user %s: %s", user.id, exc)
