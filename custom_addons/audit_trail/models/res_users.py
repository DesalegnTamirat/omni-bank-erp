# -*- coding: utf-8 -*-
import logging
import math
from datetime import timedelta
import pytz

from odoo import models, fields, api, modules, SUPERUSER_ID, _
from odoo.exceptions import AccessDenied, AccessError
from odoo.http import request

_logger = logging.getLogger(__name__)


class ResUsers(models.Model):
    _inherit = 'res.users'

    privacy_policy_accepted = fields.Boolean(
        string='Privacy Policy Accepted',
        default=False,
        copy=False,
    )
    privacy_policy_accepted_date = fields.Datetime(
        string='Privacy Policy Accepted On',
        copy=False,
    )
    privacy_policy_version = fields.Char(
        string='Accepted Policy Version',
        copy=False,
    )

    # ── Wrong Password Login Lock Fields (computed from audit.login.lock) ─
    login_failed_attempts = fields.Integer(
        string='Failed Login Attempts',
        compute='_compute_login_lock_fields',
    )
    login_last_failed_at = fields.Datetime(
        string='Last Failed Login At',
        compute='_compute_login_lock_fields',
    )
    login_locked_until = fields.Datetime(
        string='Locked Until',
        compute='_compute_login_lock_fields',
    )
    login_is_permanently_locked = fields.Boolean(
        string='Locked Until Admin Unlocks',
        compute='_compute_login_lock_fields',
    )
    login_lock_reason = fields.Char(
        string='Lock Reason',
        compute='_compute_login_lock_fields',
    )
    is_login_locked = fields.Boolean(
        string='Currently Locked',
        compute='_compute_login_lock_fields',
        search='_search_is_login_locked',
    )

    def _compute_login_lock_fields(self):
        if 'audit.login.lock' not in self.env or not self.ids:
            for user in self:
                user.login_failed_attempts = 0
                user.login_last_failed_at = False
                user.login_locked_until = False
                user.login_is_permanently_locked = False
                user.login_lock_reason = False
                user.is_login_locked = False
            return
        locks = self.env['audit.login.lock'].sudo().search([('user_id', 'in', self.ids)])
        by_uid = {l.user_id.id: l for l in locks}
        now = fields.Datetime.now()
        for user in self:
            rec = by_uid.get(user.id)
            if rec:
                user.login_failed_attempts = rec.failed_attempts
                user.login_last_failed_at = rec.last_failed_at
                user.login_locked_until = rec.locked_until
                user.login_is_permanently_locked = rec.is_permanently_locked
                user.login_lock_reason = rec.lock_reason
                user.is_login_locked = bool(
                    rec.is_permanently_locked
                    or (rec.locked_until and rec.locked_until > now)
                )
            else:
                user.login_failed_attempts = 0
                user.login_last_failed_at = False
                user.login_locked_until = False
                user.login_is_permanently_locked = False
                user.login_lock_reason = False
                user.is_login_locked = False

    @api.model
    def _search_is_login_locked(self, operator, value):
        vals = {bool(v) for v in (value if isinstance(value, (list, tuple, set)) else [value])}
        if operator == 'in':
            if vals == {True}:
                want_locked = True
            elif vals == {False}:
                want_locked = False
            elif vals == {True, False}:
                return []
            else:
                return [('id', '=', 0)]
        elif operator == '=':
            want_locked = bool(value)
        elif operator == '!=':
            want_locked = not bool(value)
        else:
            return NotImplemented

        if 'audit.login.lock' not in self.env:
            return [('id', '=', 0)] if want_locked else []
        now = fields.Datetime.now()
        locked_uids = self.env['audit.login.lock'].sudo().search([
            '|',
            ('is_permanently_locked', '=', True),
            ('locked_until', '>', now),
        ]).mapped('user_id').ids
        return [('id', 'in', locked_uids)] if want_locked else [('id', 'not in', locked_uids)]

    @api.model
    def _get_audit_icp_bool(self, key, default=True):
        val = self.env['ir.config_parameter'].sudo().get_param(key, str(default))
        return str(val).strip().lower() not in ('false', '0', 'off', 'no', '')

    def needs_privacy_policy_acceptance(self):
        self.ensure_one()
        if self.id == SUPERUSER_ID or self._is_public() or self.share:
            return False
        if not self._get_audit_icp_bool('audit.privacy_policy_enabled', True):
            return False
        current_ver = (
            self.env['ir.config_parameter'].sudo().get_param('audit.privacy_policy_version', '1.0') or '1.0'
        ).strip()
        return not (
            self.privacy_policy_accepted
            and (self.privacy_policy_version or '').strip() == current_ver
        )

    def needs_profile_validation_confirmation(self):
        self.ensure_one()
        if self.id == SUPERUSER_ID or self._is_public() or self.share:
            return False
        if not self._get_audit_icp_bool('audit.profile_validation_enabled', True):
            return False
        privacy_enabled = self._get_audit_icp_bool('audit.privacy_policy_enabled', True)
        current_ver = (
            self.env['ir.config_parameter'].sudo().get_param('audit.privacy_policy_version', '1.0') or '1.0'
        ).strip()
        if privacy_enabled and not (
            self.privacy_policy_accepted
            and (self.privacy_policy_version or '').strip() == current_ver
        ):
            return False
        if self.needs_privacy_policy_acceptance():
            return False

        if 'hr.employee' not in self.env or 'audit.profile.confirmation' not in self.env:
            return False

        employee = self.env['hr.employee'].sudo().search([
            ('user_id', '=', self.id),
            ('active', '=', True),
        ], limit=1)
        if not employee:
            return False

        Confirmation = self.env['audit.profile.confirmation'].sudo()
        cycle = Confirmation._get_current_cycle()
        rec = Confirmation.search([
            ('employee_id', '=', employee.id),
            ('cycle_number', '=', cycle),
        ], limit=1)
        if not rec:
            return True
        return rec.status == 'pending'

    # ── Wrong Password Lock Helpers ───────────────────────────────────────
    @api.model
    def _get_audit_http_request_info(self):
        try:
            if request and request.httprequest:
                ip = (
                    request.httprequest.headers.get('X-Forwarded-For', '').split(',')[0].strip()
                    or request.httprequest.remote_addr
                    or ''
                )
                req_url = request.httprequest.full_path or request.httprequest.path or '/web/login'
                return request, ip, req_url
        except RuntimeError:
            pass
        return None, '', ''

    @api.model
    def _get_audit_login_lock_settings(self):
        if 'audit.config' not in self.env or 'audit.login.lock.rule' not in self.env:
            return {'enabled': False, 'rules': ()}
        return self.env['audit.config'].sudo()._get_login_lock_settings_cached()

    @api.model
    def _resolve_audit_login_user(self, login):
        raw = (login or '').strip()
        if not raw:
            return self.browse()
        self.env.cr.execute(
            """
            SELECT id
              FROM res_users
             WHERE LOWER(login) = LOWER(%s)
             ORDER BY active DESC, id DESC
             LIMIT 1
            """,
            (raw,),
        )
        row = self.env.cr.fetchone()
        return self.sudo().browse(row[0]) if row else self.browse()

    @api.model
    def _is_audit_lock_exempt(self, user):
        if not user or not user.exists():
            return True
        if user.id == SUPERUSER_ID or user._is_public():
            return True
        return False

    @api.model
    def _read_fresh_login_lock_state(self, user_id):
        if not user_id or 'audit.login.lock' not in self.env:
            return None
        overrides = None if modules.module.current_test else getattr(self.env.cr, '_audit_lock_overrides', None)
        if isinstance(overrides, dict) and user_id in overrides:
            return dict(overrides[user_id])
        self.env.cr.execute(
            """
            SELECT l.failed_attempts,
                   l.last_failed_at,
                   l.locked_until,
                   l.is_permanently_locked,
                   l.lock_reason,
                   u.login,
                   p.tz
              FROM res_users u
              LEFT JOIN audit_login_lock l ON l.user_id = u.id
              LEFT JOIN res_partner p ON p.id = u.partner_id
             WHERE u.id = %s
            """,
            (user_id,),
        )
        row = self.env.cr.fetchone()
        if not row:
            return None
        return {
            'attempts': int(row[0] or 0),
            'last_failed_at': row[1],
            'locked_until': row[2],
            'is_permanent': bool(row[3]),
            'reason': row[4] or '',
            'login': row[5] or '',
            'tz': row[6] or None,
        }

    @api.model
    def _format_audit_duration(self, total_seconds):
        total_seconds = max(1, int(total_seconds))
        hours, rem = divmod(total_seconds, 3600)
        mins, secs = divmod(rem, 60)
        parts = []
        if hours:
            parts.append(_("%s hour(s)", hours))
        if mins:
            parts.append(_("%s minute(s)", mins))
        if secs and not hours:
            parts.append(_("%s second(s)", secs))
        return " ".join(parts) or _("1 second")

    @api.model
    def _format_unlock_clock(self, dt_utc, user_tz=None, req_obj=None):
        if not dt_utc:
            return ''
        tz_name = None
        if req_obj:
            try:
                cookie_tz = req_obj.cookies.get('tz')
                if cookie_tz in pytz.all_timezones:
                    tz_name = cookie_tz
            except Exception:
                tz_name = None
        if not tz_name and user_tz and user_tz in pytz.all_timezones:
            tz_name = user_tz
        if tz_name:
            utc_aware = pytz.utc.localize(dt_utc) if dt_utc.tzinfo is None else dt_utc
            local_dt = utc_aware.astimezone(pytz.timezone(tz_name))
            return local_dt.strftime('%H:%M:%S')
        return dt_utc.strftime('%H:%M:%S UTC')

    @api.model
    def _build_audit_lock_message(
        self,
        locked_until,
        is_permanent,
        attempts=0,
        user_tz=None,
        req_obj=None,
        just_locked_minutes=None,
    ):
        if is_permanent:
            return _(
                "Your account is locked due to repeated wrong password attempts. "
                "Database access is blocked until an administrator unlocks your account."
            )
        now = fields.Datetime.now()
        rem_secs = max(1, int(math.ceil((locked_until - now).total_seconds())))
        if just_locked_minutes:
            expected_secs = int(just_locked_minutes) * 60
            if expected_secs - 2 <= rem_secs <= expected_secs:
                rem_secs = expected_secs
        dur_str = self._format_audit_duration(rem_secs)
        until_str = self._format_unlock_clock(locked_until, user_tz=user_tz, req_obj=req_obj)
        if just_locked_minutes:
            return _(
                "Account locked for %(duration)s (until %(until)s) after %(attempts)s wrong password attempt(s). "
                "Database access is blocked until the lock expires or an administrator unlocks your account.",
                duration=dur_str,
                until=until_str,
                attempts=attempts,
            )
        return _(
            "Your account is temporarily locked due to wrong password attempts. "
            "Please try again in %(duration)s (until %(until)s). Database access is blocked while locked.",
            duration=dur_str,
            until=until_str,
        )

    @api.model
    def _clear_expired_lock_isolated(self, user_id):
        try:
            with self.env.registry.cursor() as lock_cr:
                lock_cr.execute("SET LOCAL lock_timeout = '2000'")
                lock_cr.execute(
                    """
                    UPDATE audit_login_lock
                       SET locked_until = NULL,
                           lock_reason = NULL
                     WHERE user_id = %s
                       AND is_permanently_locked = FALSE
                       AND locked_until IS NOT NULL
                       AND locked_until <= NOW() AT TIME ZONE 'UTC'
                    """,
                    (user_id,),
                )
                lock_cr.commit()
            if 'audit.login.lock' in self.env:
                self.env['audit.login.lock'].invalidate_model()
        except Exception as e:
            _logger.debug("audit_trail: Failed clearing expired lock for user %s: %s", user_id, e)

    @api.model
    def _reset_audit_login_lock_state(self, user):
        """Fast path on successful login: only writes if the user actually had prior failures/locks."""
        if not user or not user.exists() or self._is_audit_lock_exempt(user):
            return
        if 'audit.login.lock' not in self.env:
            return
        self.env.cr.execute(
            """
            SELECT id, failed_attempts, locked_until, is_permanently_locked
              FROM audit_login_lock
             WHERE user_id = %s
            """,
            (user.id,),
        )
        row = self.env.cr.fetchone()
        if not row:
            return
        if not row[1] and not row[2] and not row[3]:
            return
        self.env.cr.execute(
            """
            UPDATE audit_login_lock
               SET failed_attempts = 0,
                   last_failed_at = NULL,
                   locked_until = NULL,
                   is_permanently_locked = FALSE,
                   lock_reason = NULL
             WHERE id = %s
            """,
            (row[0],),
        )
        self.env['audit.login.lock'].invalidate_model()
        overrides = getattr(self.env.cr, '_audit_lock_overrides', None)
        if isinstance(overrides, dict):
            overrides.pop(user.id, None)

    @api.model
    def _log_security_event_isolated(
        self,
        lock_cr,
        operation,
        user_id=False,
        user_login='',
        ip_address='',
        req_url='',
        old_value='',
        new_value='',
        reason='',
    ):
        if 'audit.log' not in self.env:
            return
        lock_env = api.Environment(lock_cr, SUPERUSER_ID, {'audit_skip': True})
        user_rec = lock_env['res.users'].sudo().browse(user_id) if user_id else None
        lock_env['audit.log'].sudo().log_login_security_event(
            operation=operation,
            user=user_rec,
            user_login=user_login,
            ip_address=ip_address,
            requested_url=req_url,
            old_value=old_value,
            new_value=new_value,
            reason=reason,
        )

    @api.model
    def _check_audit_user_lock_or_raise(self, user, cfg, req_obj=None, ip_address='', req_url='', log_blocked=True):
        if not cfg.get('enabled') or self._is_audit_lock_exempt(user):
            return
        state = self._read_fresh_login_lock_state(user.id)
        if not state:
            return
        now = fields.Datetime.now()
        if state['is_permanent'] or (state['locked_until'] and state['locked_until'] > now):
            msg = self._build_audit_lock_message(
                state['locked_until'],
                state['is_permanent'],
                attempts=state['attempts'],
                user_tz=state['tz'],
                req_obj=req_obj,
            )
            already_handled = bool(req_obj and getattr(req_obj, '_audit_login_attempt_handled', False))
            if log_blocked and not already_handled:
                try:
                    with self.env.registry.cursor() as lock_cr:
                        self._log_security_event_isolated(
                            lock_cr,
                            operation='access_denied',
                            user_id=user.id,
                            user_login=state['login'],
                            ip_address=ip_address,
                            req_url=req_url,
                            old_value=f"Failed attempts: {state['attempts']}",
                            new_value=msg,
                            reason='Login attempt rejected because account is locked.',
                        )
                        lock_cr.commit()
                except Exception as e:
                    _logger.debug("audit_trail: Failed logging locked login rejection: %s", e)
            if req_obj:
                req_obj._audit_login_attempt_handled = True
                req_obj._audit_account_locked = True
                req_obj._audit_login_denied_msg = msg
            raise AccessDenied(msg)
        if state['locked_until'] and state['locked_until'] <= now:
            self._clear_expired_lock_isolated(user.id)

    @api.model
    def _record_audit_failed_login(self, user, login_str, cfg, req_obj=None, ip_address='', req_url=''):
        if not cfg.get('enabled'):
            return None
        now = fields.Datetime.now()
        denied_msg = None

        with self.env.registry.cursor() as lock_cr:
            lock_cr.execute("SET LOCAL lock_timeout = '3000'")
            if not user or self._is_audit_lock_exempt(user):
                self._log_security_event_isolated(
                    lock_cr,
                    operation='login_failed',
                    user_id=False,
                    user_login=login_str or '',
                    ip_address=ip_address,
                    req_url=req_url,
                    new_value='Wrong login or unknown username',
                    reason='Authentication failed (unmatched user).',
                )
                lock_cr.commit()
                return None

            # Read user metadata read-only (never locks res_users row!)
            lock_cr.execute(
                """
                SELECT u.login, p.tz, p.name
                  FROM res_users u
                  LEFT JOIN res_partner p ON p.id = u.partner_id
                 WHERE u.id = %s
                """,
                (user.id,),
            )
            urow = lock_cr.fetchone()
            if not urow:
                return None
            canonical_login = urow[0] or login_str or ''
            user_tz = urow[1]
            user_name = urow[2] or canonical_login

            # Ensure row exists in dedicated audit_login_lock table, then lock only that row
            lock_cr.execute(
                """
                INSERT INTO audit_login_lock (
                    user_id, user_login, user_name, failed_attempts, is_permanently_locked,
                    create_uid, create_date, write_uid, write_date
                )
                VALUES (%s, %s, %s, 0, FALSE, %s, %s, %s, %s)
                ON CONFLICT (user_id) DO NOTHING
                """,
                (user.id, canonical_login, user_name, SUPERUSER_ID, now, SUPERUSER_ID, now),
            )
            lock_cr.execute(
                """
                SELECT id, failed_attempts, last_failed_at
                  FROM audit_login_lock
                 WHERE user_id = %s
                   FOR UPDATE
                """,
                (user.id,),
            )
            lrow = lock_cr.fetchone()
            lock_id = lrow[0]
            prev_attempts = int(lrow[1] or 0)
            last_failed_at = lrow[2]

            reset_minutes = cfg.get('reset_minutes', 0)
            if (
                reset_minutes > 0
                and last_failed_at
                and (now - last_failed_at) > timedelta(minutes=reset_minutes)
            ):
                prev_attempts = 0

            new_attempts = prev_attempts + 1
            rules = cfg.get('rules') or ()
            matched_rule = None
            if rules:
                for threshold, lock_type, duration_min in rules:
                    if threshold == new_attempts:
                        matched_rule = (threshold, lock_type, duration_min)
                        break
                if not matched_rule and new_attempts > rules[-1][0]:
                    matched_rule = rules[-1]

            if matched_rule:
                threshold, lock_type, duration_min = matched_rule
                is_permanent = lock_type == 'permanent'
                locked_until = None if is_permanent else (now + timedelta(minutes=duration_min))
                if is_permanent:
                    lock_reason = _(
                        "Locked permanently after %s wrong password attempts.",
                        new_attempts,
                    )
                else:
                    lock_reason = _(
                        "Locked for %s minute(s) after %s wrong password attempts.",
                        duration_min,
                        new_attempts,
                    )

                lock_cr.execute(
                    """
                    UPDATE audit_login_lock
                       SET failed_attempts = %s,
                           last_failed_at = %s,
                           locked_until = %s,
                           is_permanently_locked = %s,
                           lock_reason = %s,
                           last_ip_address = %s,
                           write_uid = %s,
                           write_date = %s
                     WHERE id = %s
                    """,
                    (
                        new_attempts,
                        now,
                        locked_until,
                        is_permanent,
                        str(lock_reason),
                        ip_address or None,
                        SUPERUSER_ID,
                        now,
                        lock_id,
                    ),
                )

                if cfg.get('terminate_sessions'):
                    lock_cr.execute("SELECT to_regclass('public.user_active_session')")
                    if lock_cr.fetchone()[0]:
                        lock_cr.execute(
                            """
                            UPDATE user_active_session
                               SET is_active = FALSE
                             WHERE user_id = %s
                               AND is_active = TRUE
                            """,
                            (user.id,),
                        )

                self._log_security_event_isolated(
                    lock_cr,
                    operation='account_locked',
                    user_id=user.id,
                    user_login=canonical_login,
                    ip_address=ip_address,
                    req_url=req_url,
                    old_value=f"Attempts: {prev_attempts}",
                    new_value=str(lock_reason),
                    reason=str(lock_reason),
                )
                lock_cr.commit()
                if 'audit.login.lock' in self.env:
                    self.env['audit.login.lock'].invalidate_model()
                overrides = getattr(self.env.cr, '_audit_lock_overrides', None)
                if not isinstance(overrides, dict):
                    overrides = self.env.cr._audit_lock_overrides = {}
                overrides[user.id] = {
                    'attempts': new_attempts,
                    'last_failed_at': now,
                    'locked_until': locked_until,
                    'is_permanent': is_permanent,
                    'reason': str(lock_reason),
                    'login': canonical_login,
                    'tz': user_tz,
                }

                if req_obj:
                    req_obj._audit_account_locked = True
                denied_msg = self._build_audit_lock_message(
                    locked_until,
                    is_permanent,
                    attempts=new_attempts,
                    user_tz=user_tz,
                    req_obj=req_obj,
                    just_locked_minutes=None if is_permanent else duration_min,
                )
            else:
                lock_cr.execute(
                    """
                    UPDATE audit_login_lock
                       SET failed_attempts = %s,
                           last_failed_at = %s,
                           last_ip_address = %s,
                           write_uid = %s,
                           write_date = %s
                     WHERE id = %s
                    """,
                    (new_attempts, now, ip_address or None, SUPERUSER_ID, now, lock_id),
                )
                self._log_security_event_isolated(
                    lock_cr,
                    operation='login_failed',
                    user_id=user.id,
                    user_login=canonical_login,
                    ip_address=ip_address,
                    req_url=req_url,
                    old_value=f"Attempts: {prev_attempts}",
                    new_value=f"Attempts: {new_attempts}",
                    reason=f"Wrong password attempt #{new_attempts}.",
                )
                lock_cr.commit()
                if 'audit.login.lock' in self.env:
                    self.env['audit.login.lock'].invalidate_model()
                overrides = getattr(self.env.cr, '_audit_lock_overrides', None)
                if not isinstance(overrides, dict):
                    overrides = self.env.cr._audit_lock_overrides = {}
                overrides[user.id] = {
                    'attempts': new_attempts,
                    'last_failed_at': now,
                    'locked_until': None,
                    'is_permanent': False,
                    'reason': '',
                    'login': canonical_login,
                    'tz': user_tz,
                }

                if cfg.get('show_remaining') and rules:
                    next_rules = [r for r in rules if r[0] > new_attempts]
                    if next_rules:
                        next_thresh, next_type, next_mins = next_rules[0]
                        remaining = next_thresh - new_attempts
                        if next_type == 'permanent':
                            denied_msg = _(
                                "Wrong login or password. %(rem)s attempt(s) remaining before your account is locked.",
                                rem=remaining,
                            )
                        else:
                            denied_msg = _(
                                "Wrong login or password. %(rem)s attempt(s) remaining before your account is locked for %(mins)s minute(s).",
                                rem=remaining,
                                mins=next_mins,
                            )

        return denied_msg

    def _is_audit_login_locked_now(self):
        self.ensure_one()
        if self._is_audit_lock_exempt(self):
            return False, ''
        cfg = self._get_audit_login_lock_settings()
        if not cfg.get('enabled'):
            return False, ''
        state = self._read_fresh_login_lock_state(self.id)
        if not state:
            return False, ''
        now = fields.Datetime.now()
        if state['is_permanent'] or (state['locked_until'] and state['locked_until'] > now):
            req_obj, _ip, _url = self._get_audit_http_request_info()
            msg = self._build_audit_lock_message(
                state['locked_until'],
                state['is_permanent'],
                attempts=state['attempts'],
                user_tz=state['tz'],
                req_obj=req_obj,
            )
            return True, msg
        if state['locked_until'] and state['locked_until'] <= now:
            self._clear_expired_lock_isolated(self.id)
        return False, ''

    def action_unlock_user(self):
        if 'audit.login.lock' not in self.env:
            return True
        locks = self.env['audit.login.lock'].sudo().search([('user_id', 'in', self.ids)])
        if locks:
            return locks.with_user(self.env.user).action_unlock_user()
        if not (
            self.env.is_superuser()
            or self.env.user.has_group('audit_trail.group_audit_manager')
            or self.env.user.has_group('base.group_system')
        ):
            raise AccessError(_('Only Audit Managers or System Administrators can unlock user accounts.'))
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Account Already Unlocked'),
                'message': _('No active lock or failed attempt record exists for the selected user(s).'),
                'type': 'info',
                'sticky': False,
            },
        }

    # ── Core Auth Overrides (Web, RPC, API, LDAP Protection) ──────────────
    def _on_login_cooldown(self, failures, previous):
        cfg = self._get_audit_login_lock_settings()
        if cfg.get('enabled'):
            return False
        return super()._on_login_cooldown(failures, previous)

    def authenticate(self, credential, user_agent_env):
        cfg = self._get_audit_login_lock_settings()
        req_obj, ip, req_url = self._get_audit_http_request_info()
        login_str = credential.get('login', '') if isinstance(credential, dict) else ''
        user = self._resolve_audit_login_user(login_str) if cfg.get('enabled') else self.browse()

        prechecked_uid = False
        if cfg.get('enabled') and user:
            self._check_audit_user_lock_or_raise(user, cfg, req_obj=req_obj, ip_address=ip, req_url=req_url)
            prechecked_uid = user.id

        try:
            auth_info = super(
                ResUsers,
                self.with_context(_audit_prechecked_uid=prechecked_uid),
            ).authenticate(credential, user_agent_env)
        except AccessDenied as exc:
            if req_obj and getattr(req_obj, '_audit_login_denied_msg', None):
                raise AccessDenied(req_obj._audit_login_denied_msg) from exc
            raise

        if cfg.get('enabled') and isinstance(auth_info, dict) and auth_info.get('uid'):
            uid = auth_info['uid']
            authed_user = self.sudo().browse(uid)
            if uid != prechecked_uid:
                self._check_audit_user_lock_or_raise(authed_user, cfg, req_obj=req_obj, ip_address=ip, req_url=req_url)
            if not (req_obj and getattr(req_obj, '_audit_lock_reset_done', False)):
                self._reset_audit_login_lock_state(authed_user)
                if req_obj:
                    req_obj._audit_lock_reset_done = True

        return auth_info

    def _login(self, credential, user_agent_env):
        cfg = self._get_audit_login_lock_settings()
        if not cfg.get('enabled'):
            return super()._login(credential, user_agent_env=user_agent_env)

        req_obj, ip, req_url = self._get_audit_http_request_info()
        login_str = credential.get('login', '') if isinstance(credential, dict) else ''
        prechecked_uid = self.env.context.get('_audit_prechecked_uid') or 0

        if req_obj and getattr(req_obj, '_audit_login_attempt_handled', False):
            stored_msg = getattr(req_obj, '_audit_login_denied_msg', None)
            if stored_msg:
                raise AccessDenied(stored_msg)
            raise AccessDenied()

        if prechecked_uid:
            user = self.sudo().browse(prechecked_uid)
        else:
            user = self._resolve_audit_login_user(login_str)
            if user:
                self._check_audit_user_lock_or_raise(user, cfg, req_obj=req_obj, ip_address=ip, req_url=req_url)
                prechecked_uid = user.id

        try:
            auth_info = super(
                ResUsers,
                self.with_context(_audit_inside_login=True, _audit_prechecked_uid=prechecked_uid),
            )._login(credential, user_agent_env=user_agent_env)
        except AccessDenied as exc:
            if req_obj and getattr(req_obj, '_audit_login_attempt_handled', False):
                stored_msg = getattr(req_obj, '_audit_login_denied_msg', None)
                if stored_msg:
                    raise AccessDenied(stored_msg) from exc
                raise
            if req_obj:
                req_obj._audit_login_attempt_handled = True
            custom_msg = self._record_audit_failed_login(
                user, login_str, cfg, req_obj=req_obj, ip_address=ip, req_url=req_url
            )
            if custom_msg:
                if req_obj:
                    req_obj._audit_login_denied_msg = custom_msg
                raise AccessDenied(custom_msg) from exc
            raise

        if isinstance(auth_info, dict) and auth_info.get('uid'):
            uid = auth_info['uid']
            authed_user = self.sudo().browse(uid)
            if uid != prechecked_uid:
                self._check_audit_user_lock_or_raise(authed_user, cfg, req_obj=req_obj, ip_address=ip, req_url=req_url)
            if not (req_obj and getattr(req_obj, '_audit_lock_reset_done', False)):
                self._reset_audit_login_lock_state(authed_user)
                if req_obj:
                    req_obj._audit_lock_reset_done = True

        return auth_info

    def _check_credentials(self, credential, env):
        cfg = self._get_audit_login_lock_settings()
        if not cfg.get('enabled'):
            return super()._check_credentials(credential, env)

        req_obj, ip, req_url = self._get_audit_http_request_info()
        user = self.env.user.sudo()
        prechecked_uid = self.env.context.get('_audit_prechecked_uid') or 0
        if user and user.exists() and user.id != prechecked_uid:
            self._check_audit_user_lock_or_raise(user, cfg, req_obj=req_obj, ip_address=ip, req_url=req_url)

        inside_login = bool(self.env.context.get('_audit_inside_login'))
        is_password_cred = isinstance(credential, dict) and credential.get('type') == 'password'

        try:
            res = super()._check_credentials(credential, env)
        except AccessDenied as exc:
            if not inside_login and is_password_cred:
                if req_obj and getattr(req_obj, '_audit_login_attempt_handled', False):
                    stored_msg = getattr(req_obj, '_audit_login_denied_msg', None)
                    if stored_msg:
                        raise AccessDenied(stored_msg) from exc
                    raise
                if req_obj:
                    req_obj._audit_login_attempt_handled = True
                custom_msg = self._record_audit_failed_login(
                    user,
                    user.login if user else '',
                    cfg,
                    req_obj=req_obj,
                    ip_address=ip,
                    req_url=req_url,
                )
                if custom_msg:
                    if req_obj:
                        req_obj._audit_login_denied_msg = custom_msg
                    raise AccessDenied(custom_msg) from exc
            raise

        if not inside_login and is_password_cred and user and user.exists():
            self._reset_audit_login_lock_state(user)

        return res
