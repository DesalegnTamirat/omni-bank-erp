# -*- coding: utf-8 -*-
import logging
from markupsafe import Markup, escape
from odoo import api, models, SUPERUSER_ID, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)
_RECIPIENT_NAME_TOKEN = "__CAREER_RECIPIENT_NAME__"


class HrCareerNotificationMixin(models.AbstractModel):
    """
    Shared notification helper for Career Path models.
    Delivers structured 1-on-1 Discuss Direct Messages, live bus.bus popup toasts,
    background Activities clock items, and internal chatter audit notes.
    """
    _name = 'hr.career.notification.mixin'
    _description = 'Career Path Notification Mixin'

    def _get_user_display_name(self, target_user):
        """Return the recipient's linked employee name when available, else user name."""
        if not target_user:
            return _('Colleague')
        user_sudo = target_user.sudo()
        emp = user_sudo.employee_id
        if emp and emp.name:
            return emp.name
        return user_sudo.name or _('Colleague')

    def _get_career_record_url(self):
        """Return the Odoo backend URL opening this record's form view."""
        self.ensure_one()
        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '').rstrip('/')
        path = f"/web#id={self.id}&model={self._name}&view_type=form"
        return f"{base_url}{path}" if base_url else path

    def _get_career_employee_user(self):
        """Return the active res.users linked to employee_id (if present)."""
        self.ensure_one()
        rec_sudo = self.sudo()
        emp = rec_sudo.employee_id if 'employee_id' in self._fields else False
        if emp and emp.user_id and emp.user_id.active:
            return emp.user_id
        return self.env['res.users']

    def _get_career_manager_users(self, include_signer=True):
        """Return unique active res.users for the reviewing manager / coach."""
        self.ensure_one()
        rec_sudo = self.sudo()
        users = self.env['res.users']
        emp = rec_sudo.employee_id if 'employee_id' in self._fields else False
        emp_user = emp.user_id if emp and emp.user_id and emp.user_id.active else False

        candidates = []
        if 'manager_id' in self._fields and rec_sudo.manager_id:
            candidates.append(rec_sudo.manager_id)
        if emp and emp.parent_id:
            candidates.append(emp.parent_id)
        for emp_rec in candidates:
            if emp_rec and emp_rec.user_id and emp_rec.user_id.active:
                users |= emp_rec.user_id

        if include_signer:
            for fname in ('manager_sign_user_id', 'manager_approved_by_id', 'extension_manager_approved_by_id'):
                if fname in self._fields:
                    u = getattr(rec_sudo, fname, False)
                    if u and u.active:
                        users |= u

        if not users and emp and emp.coach_id and emp.coach_id.user_id and emp.coach_id.user_id.active:
            users |= emp.coach_id.user_id

        if not users and rec_sudo.create_uid and rec_sudo.create_uid.active:
            if rec_sudo.create_uid != emp_user:
                users |= rec_sudo.create_uid

        if emp_user:
            users = users.filtered(lambda u: u != emp_user)
        return users

    def _get_career_ppdd_users(self, group_xmlids=None, exclude_users=None):
        """Return active internal users belonging to PPDD / HR reviewer groups."""
        self.ensure_one()
        xmlids = group_xmlids or (
            'hr_employee_custom.group_career_path_officer',
            'hr_employee_custom.group_career_path_admin',
        )
        users = self.env['res.users']
        for xmlid in xmlids:
            grp = self.env.ref(xmlid, raise_if_not_found=False)
            if grp:
                users |= grp.sudo().user_ids.filtered(lambda u: u.active and not u.share and u.partner_id)

        if not users:
            hr_mgr_grp = self.env.ref('hr.group_hr_manager', raise_if_not_found=False)
            if hr_mgr_grp:
                users |= hr_mgr_grp.sudo().user_ids.filtered(lambda u: u.active and not u.share and u.partner_id)

        excluded = self.env['res.users']
        for u in (exclude_users or ()):
            if u:
                excluded |= u
        if excluded:
            users = users.filtered(lambda u: u not in excluded)

        # Prefer real HR/PPDD employee accounts over built-in system/Administrator accounts.
        real_users = users.filtered(
            lambda u: u.id not in (1, 2) and (u.login or '').lower() != 'admin'
        )
        if real_users:
            users = real_users
        return users

    def _schedule_career_activity(self, target_users, summary, note, date_deadline=False):
        """Safely schedule a To-Do activity for the Activities clock menu without Discuss clutter."""
        self.ensure_one()
        unique_users = self.env['res.users']
        for u in (target_users or ()):
            if u and u.active:
                unique_users |= u
        for target_user in unique_users:
            try:
                kwargs = {
                    'summary': summary,
                    'note': note,
                    'user_id': target_user.id,
                }
                if date_deadline:
                    kwargs['date_deadline'] = date_deadline
                self.sudo().with_context(
                    mail_activity_quick_update=True,
                    mail_notify_noemail=True,
                ).activity_schedule('mail.mail_activity_data_todo', **kwargs)
            except Exception as exc:
                _logger.warning(
                    "%s %s (%s): failed to schedule activity for user %s: %s",
                    self._name, getattr(self, 'name', self.id), self.id, target_user.id, exc,
                )

    def _complete_career_activities(self, target_user=None, all_users=False):
        """Mark pending To-Do activities on this record as done."""
        self.ensure_one()
        activities = self.sudo().activity_ids
        if not all_users:
            uid = (target_user or self.env.user).id
            activities = activities.filtered(lambda a: a.user_id.id == uid)
        if activities:
            try:
                activities.action_done()
            except Exception as exc:
                _logger.warning(
                    "%s %s (%s): failed to complete activities: %s",
                    self._name, getattr(self, 'name', self.id), self.id, exc,
                )

    @api.model
    def _build_career_notification_html(
        self,
        title,
        greeting_name=None,
        intro='',
        details=None,
        highlight_label=None,
        highlight_text=None,
        highlight_tone='warning',
        next_step=None,
    ):
        """Build structured, XSS-safe HTML notification content for Discuss DM and Chatter."""
        greeting_display = escape(greeting_name) if greeting_name else Markup(_RECIPIENT_NAME_TOKEN)
        blocks = [
            Markup("<p style='margin: 0 0 5px 0;'><b>%s</b></p>") % escape(title),
            Markup("<p style='margin: 0 0 5px 0;'>Dear <b>%s</b>,</p>") % greeting_display,
            Markup("<p style='margin: 0 0 5px 0;'>%s</p>") % (intro if isinstance(intro, Markup) else escape(intro)),
        ]
        valid_details = [(lbl, val) for (lbl, val) in (details or []) if val not in (False, None, '')]
        if valid_details:
            detail_lines = Markup("<br/>").join(
                Markup("<b>%s</b> %s") % (escape(lbl), val if isinstance(val, Markup) else escape(str(val)))
                for lbl, val in valid_details
            )
            blocks.append(Markup("<p style='margin: 0 0 5px 0;'>%s</p>") % detail_lines)

        if highlight_text:
            palette = {
                'warning': ('#fff3cd', '#ffc107'),
                'danger': ('#f8d7da', '#dc3545'),
                'success': ('#e8f5e9', '#198754'),
                'info': ('#e7f3ff', '#0d6efd'),
            }
            bg_col, border_col = palette.get(highlight_tone, palette['warning'])
            lbl_part = Markup("<b>%s</b><br/>") % escape(highlight_label) if highlight_label else Markup("")
            blocks.append(
                Markup(
                    "<p style='margin: 0 0 8px 0; padding: 6px 8px; background-color: %s; "
                    "border-left: 3px solid %s; border-radius: 3px;'>%s%s</p>"
                ) % (bg_col, border_col, lbl_part, escape(str(highlight_text)))
            )

        if next_step:
            blocks.append(
                Markup("<p style='margin: 0;'><b>%s</b> %s</p>") % (
                    escape(_('Next Step:')),
                    next_step if isinstance(next_step, Markup) else escape(next_step),
                )
            )
        return Markup("").join(blocks)

    def _send_career_notification(
        self,
        html_body,
        notify_users=None,
        button_label=None,
        toast_title=None,
        toast_message=None,
        toast_type='info',
        subject=None,
    ):
        """Log an internal chatter audit note and send 1-on-1 Discuss DM + live popup toast."""
        self.ensure_one()
        unique_users = self.env['res.users']
        for user in (notify_users or ()):
            if user and user.active and user.partner_id:
                unique_users |= user

        raw_html = str(html_body if isinstance(html_body, Markup) else Markup(html_body))
        if _RECIPIENT_NAME_TOKEN in raw_html:
            chatter_recipient = (
                ', '.join(self._get_user_display_name(u) for u in unique_users)
                if unique_users else _('Team')
            )
            chatter_body = Markup(raw_html.replace(_RECIPIENT_NAME_TOKEN, str(escape(chatter_recipient))))
        else:
            chatter_body = html_body if isinstance(html_body, Markup) else Markup(html_body)

        note_kwargs = {
            'body': chatter_body,
            'message_type': 'notification',
            'subtype_xmlid': 'mail.mt_note',
        }
        if subject:
            note_kwargs['subject'] = subject
        self.sudo().with_context(
            mail_notify_noemail=True,
            mail_notify_force_send=False,
            mail_create_nosubscribe=True,
        ).message_post(**note_kwargs)

        if not unique_users:
            return

        record_url = self._get_career_record_url()
        btn_text = button_label or _('Open Record')
        sender_partner = self.env.user.partner_id
        for target_user in unique_users:
            target_partner = target_user.partner_id
            if _RECIPIENT_NAME_TOKEN in raw_html:
                recipient_name = self._get_user_display_name(target_user)
                dm_inner = Markup(raw_html.replace(_RECIPIENT_NAME_TOKEN, str(escape(recipient_name))))
            else:
                dm_inner = html_body if isinstance(html_body, Markup) else Markup(html_body)
            dm_body = Markup(
                f"<div>{dm_inner}</div>"
                f"<div style='margin-top: 8px;'>"
                f"<a href='{escape(record_url)}' target='_blank' "
                f"style='display: inline-block; padding: 6px 12px; background-color: #714B67; "
                f"color: #ffffff; text-decoration: none; border-radius: 4px; font-weight: 600;'>"
                f"{escape(btn_text)}"
                f"</a></div>"
            )
            try:
                channel_env = self.env['discuss.channel'].sudo()
                if target_partner == sender_partner:
                    channel_env = channel_env.with_user(SUPERUSER_ID)
                channel = channel_env._get_or_create_chat(partners_to=[target_partner.id])
                if channel:
                    if target_partner == sender_partner:
                        channel = channel.with_user(SUPERUSER_ID)
                    channel.with_context(mail_notify_noemail=True).message_post(
                        body=dm_body,
                        message_type='comment',
                        subtype_xmlid='mail.mt_comment',
                    )
            except Exception as exc:
                _logger.warning(
                    "%s %s (%s): failed to send Discuss DM to partner %s: %s",
                    self._name, getattr(self, 'name', self.id), self.id, target_partner.id, exc,
                )

            if toast_title and toast_message:
                try:
                    self.env['bus.bus'].sudo()._sendone(target_partner, 'simple_notification', {
                        'title': toast_title,
                        'message': toast_message,
                        'type': toast_type,
                        'sticky': False,
                    })
                except Exception as exc:
                    _logger.warning(
                        "%s %s (%s): failed to send bus toast to partner %s: %s",
                        self._name, getattr(self, 'name', self.id), self.id, target_partner.id, exc,
                    )

    def _is_career_soft_delete_admin(self):
        """Return True when the current user is an HR / Career Path / System Administrator."""
        user = self.env.user
        return bool(
            self.env.is_admin()
            or user.has_group('base.group_system')
            or user.has_group('hr.group_hr_manager')
            or user.has_group('hr_employee_custom.group_career_path_admin')
        )

    def _is_own_career_record(self):
        """Return True when the record belongs to the current user's employee profile."""
        self.ensure_one()
        rec_sudo = self.sudo()
        current_emp = self.env.user.employee_id
        emp = rec_sudo.employee_id if 'employee_id' in self._fields else False
        if emp:
            if emp.user_id and emp.user_id == self.env.user:
                return True
            if current_emp and emp.id == current_emp.id:
                return True
        return False

    def _check_career_archive_access(self, vals, record_label):
        """Prevent administrators from archiving (soft-deleting) their own career records."""
        if (
            'active' in vals
            and not vals['active']
            and not self.env.su
            and not self.env.context.get('career_soft_delete')
            and self._is_career_soft_delete_admin()
        ):
            for rec in self:
                if rec._is_own_career_record():
                    raise UserError(_(
                        "This %s record (%s) cannot be deleted by its owner. Please contact another administrator if it needs to be removed."
                    ) % (record_label, rec.sudo().name or rec.id))

    def _career_soft_delete_or_unlink(self, record_label, super_unlink):
        """Soft-delete (archive) records for admins except their own; restrict non-admins to own drafts."""
        ctx = self.env.context
        if (
            self.env.su
            or ctx.get('install_mode')
            or ctx.get('uninstall_mode')
            or ctx.get('module_loading')
            or ctx.get('force_unlink')
        ):
            return super_unlink(self)

        self.check_access('unlink')
        is_admin = self._is_career_soft_delete_admin()
        to_soft_delete = self.browse()
        to_hard_delete = self.browse()

        for rec in self:
            rec_sudo = rec.sudo()
            if is_admin:
                if rec._is_own_career_record():
                    raise UserError(_(
                        "This %s record (%s) cannot be deleted by its owner. Please contact another administrator if it needs to be removed."
                    ) % (record_label, rec_sudo.name or rec.id))
                to_soft_delete |= rec
            elif rec_sudo.state == 'draft' and rec_sudo.create_uid == self.env.user:
                to_hard_delete |= rec
            elif rec_sudo.state == 'draft':
                raise UserError(_(
                    "Draft %s '%s' can only be deleted by its creator (%s) or an Administrator."
                ) % (record_label, rec_sudo.name or rec.id, rec_sudo.create_uid.name or 'unknown'))
            else:
                state_label = dict(rec_sudo._fields['state'].selection).get(rec_sudo.state, rec_sudo.state)
                raise UserError(_(
                    "%s '%s' in status '%s' cannot be permanently deleted. Only Administrators can soft-delete non-draft records."
                ) % (record_label, rec_sudo.name or rec.id, state_label))

        if to_soft_delete:
            active_recs = to_soft_delete.filtered(lambda r: r.sudo().active)
            if active_recs:
                active_recs.sudo().with_context(force_write=True, career_soft_delete=True).write({'active': False})
                for rec in active_recs:
                    rec._complete_career_activities(all_users=True)
                    rec.sudo().message_post(
                        body=_("%s soft-deleted (archived) by Administrator %s.") % (record_label, self.env.user.name),
                        message_type='notification',
                        subtype_xmlid='mail.mt_note',
                    )
        if to_hard_delete:
            return super_unlink(to_hard_delete)
        return True
