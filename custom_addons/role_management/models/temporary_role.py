# -*- coding: utf-8 -*-
from datetime import timedelta
import logging

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)


class HrAutoRoleTemporary(models.Model):
    _name = 'hr.auto.role.temporary'
    _description = 'Temporary Employee Role Access'
    _order = 'state asc, date_end asc, id desc'

    name = fields.Char(string='Reference', required=True, copy=False, default='New')
    employee_id = fields.Many2one(
        'hr.employee', string='Employee', required=True, index=True,
        domain="[('user_id', '!=', False)]")
    user_id = fields.Many2one(
        'res.users', string='User Account', related='employee_id.user_id',
        store=True, index=True, readonly=True)
    user_login = fields.Char(
        string='User Login', related='user_id.login', readonly=True)
    employee_identification = fields.Char(
        string='Employee Identification', compute='_compute_employee_details')
    operating_unit_id = fields.Many2one(
        'operating.unit', string='Operating Unit', compute='_compute_employee_details')
    department_id = fields.Many2one(
        'hr.department', string='Department', related='employee_id.department_id',
        store=True, readonly=True)
    job_id = fields.Many2one(
        'hr.job', string='Job Position', compute='_compute_employee_details')
    work_email = fields.Char(
        string='Work Email', compute='_compute_employee_details')
    bundle_ids = fields.Many2many(
        'hr.auto.role.bundle', 'hr_auto_role_temp_bundle_rel', 'temp_id', 'bundle_id',
        string='Role Bundles / Profiles')
    group_ids = fields.Many2many(
        'res.groups', 'hr_auto_role_temp_group_rel', 'temp_id', 'group_id',
        string='Temporary Roles')
    date_start = fields.Datetime(
        string='Start Date & Time', required=True, default=fields.Datetime.now, index=True)
    date_end = fields.Datetime(
        string='Expiry Date & Time', required=True, index=True)
    state = fields.Selection([
        ('scheduled', 'Scheduled'),
        ('active', 'Active'),
        ('expired', 'Expired'),
        ('revoked', 'Revoked Early'),
    ], string='Status', default='scheduled', required=True, readonly=True, index=True, copy=False)
    reason = fields.Text(string='Reason / Justification')
    source = fields.Selection([
        ('form', 'Temporary Access Form'),
        ('wizard', 'Assign Employee Roles Wizard'),
    ], string='Source', default='form', readonly=True)
    granted_by_id = fields.Many2one(
        'res.users', string='Granted By', default=lambda self: self.env.user, readonly=True)
    granted_date = fields.Datetime(string='Activated On', readonly=True)
    revoked_by_id = fields.Many2one('res.users', string='Revoked By', readonly=True)
    revoked_date = fields.Datetime(string='Ended On', readonly=True)
    reminder_sent = fields.Boolean(string='Expiry Reminder Sent', default=False, readonly=True, copy=False)

    expiring_soon = fields.Boolean(string='Expiring Soon', compute='_compute_time_status')
    is_overdue = fields.Boolean(string='Past Expiry', compute='_compute_time_status')
    remaining_display = fields.Char(string='Time Remaining', compute='_compute_time_status')

    def init(self):
        self.env.cr.execute(
            """
            CREATE INDEX IF NOT EXISTS hr_auto_role_temporary_state_dates_idx
                ON hr_auto_role_temporary (state, date_start, date_end)
            """
        )

    @api.depends('employee_id')
    def _compute_employee_details(self):
        for rec in self:
            emp = rec.employee_id.sudo().with_context(active_test=False)
            if not emp:
                rec.employee_identification = ''
                rec.operating_unit_id = False
                rec.job_id = False
                rec.work_email = ''
                continue
            info = emp._role_extract_details()
            rec.employee_identification = info['identification']
            rec.operating_unit_id = info['operating_unit']
            rec.job_id = info['job']
            rec.work_email = info['work_email']

    @api.depends('state', 'date_start', 'date_end')
    def _compute_time_status(self):
        now = fields.Datetime.now()
        soon_cutoff = now + timedelta(hours=24)
        for rec in self:
            rec.expiring_soon = False
            rec.is_overdue = False
            if rec.state == 'expired':
                rec.remaining_display = _('Expired')
            elif rec.state == 'revoked':
                rec.remaining_display = _('Revoked early')
            elif rec.state == 'scheduled':
                if rec.date_start and rec.date_start > now:
                    rec.remaining_display = _('Starts in %s') % self._format_delta(rec.date_start - now)
                else:
                    rec.remaining_display = _('Ready to activate')
            elif rec.state == 'active':
                if not rec.date_end or rec.date_end <= now:
                    rec.is_overdue = True
                    rec.remaining_display = _('Due for expiry')
                else:
                    rec.expiring_soon = rec.date_end <= soon_cutoff
                    rec.remaining_display = _('%s left') % self._format_delta(rec.date_end - now)
            else:
                rec.remaining_display = ''

    @api.model
    def _format_delta(self, delta):
        total_seconds = max(0, int(delta.total_seconds()))
        days, rem = divmod(total_seconds, 86400)
        hours, rem = divmod(rem, 3600)
        minutes = rem // 60
        if days:
            return _('%sd %sh') % (days, hours)
        if hours:
            return _('%sh %sm') % (hours, minutes)
        return _('%sm') % max(1, minutes)

    @api.constrains('date_start', 'date_end')
    def _check_dates(self):
        for rec in self:
            if rec.date_start and rec.date_end and rec.date_end <= rec.date_start:
                raise ValidationError(_("Expiry Date & Time must be strictly after Start Date & Time."))

    @api.onchange('bundle_ids')
    def _onchange_bundle_ids(self):
        if self.bundle_ids:
            self.group_ids |= self.bundle_ids.mapped('group_ids')

    @api.model_create_multi
    def create(self, vals_list):
        Emp = self.env['hr.employee'].sudo()
        for vals in vals_list:
            if not vals.get('name') or vals.get('name') == 'New':
                emp = Emp.browse(vals['employee_id']) if vals.get('employee_id') else Emp
                vals['name'] = _('Temporary: %s') % (emp.name or 'Employee')
        records = super().create(vals_list)
        for rec in records:
            if rec.bundle_ids and rec.source != 'wizard':
                missing = set(rec.bundle_ids.mapped('group_ids').ids) - set(rec.group_ids.ids)
                if missing:
                    rec.sudo().write({'group_ids': [(4, gid) for gid in sorted(missing)]})
            if not rec.group_ids:
                raise ValidationError(_("Select at least one Temporary Role or Role Bundle."))
        if not self.env.su:
            self.env['hr.auto.role.config']._check_self_access_change(
                records.mapped('user_id'),
                action_label=_('create temporary role grants for yourself'),
            )
            self.env['hr.auto.role.rule']._check_protected_groups(records.mapped('group_ids'))
        return records

    def write(self, vals):
        if not self.env.su:
            if any(r.state in ('expired', 'revoked') for r in self):
                raise UserError(_("Expired or revoked temporary role records are read-only for audit integrity."))
            if any(r.state == 'active' for r in self):
                locked = {'employee_id', 'bundle_ids', 'group_ids', 'date_start'} & set(vals)
                if locked:
                    raise UserError(_("Cannot change employee, roles, or start time on an active temporary grant. Revoke and create a new one instead."))
        if 'date_end' in vals and 'reminder_sent' not in vals:
            vals = dict(vals, reminder_sent=False)
        res = super().write(vals)
        if 'bundle_ids' in vals:
            for rec in self:
                if rec.bundle_ids:
                    missing = set(rec.bundle_ids.mapped('group_ids').ids) - set(rec.group_ids.ids)
                    if missing:
                        rec.sudo().write({'group_ids': [(4, gid) for gid in sorted(missing)]})
        if ('group_ids' in vals or 'bundle_ids' in vals) and not self.env.su:
            self.env['hr.auto.role.rule']._check_protected_groups(self.mapped('group_ids'))
        if not self.env.su and ({'employee_id', 'bundle_ids', 'group_ids', 'date_start', 'date_end'} & set(vals)):
            self.env['hr.auto.role.config']._check_self_access_change(
                self.mapped('user_id'),
                action_label=_('modify temporary role grants for yourself'),
            )
        return res

    def unlink(self):
        if any(r.state != 'scheduled' for r in self):
            raise UserError(_("Active, expired, or revoked temporary role records cannot be deleted to preserve audit history."))
        return super().unlink()

    # ------------------------------------------------------------------
    # Shared protection & sync helpers
    # ------------------------------------------------------------------
    @api.model
    def _active_protected_pairs(self, user_ids=None, exclude_ids=None):
        """Return set of (user_id, group_id) currently held by active temporary grants."""
        now = fields.Datetime.now()
        where = ["t.state = 'active'", "t.date_end > %s"]
        params = [now]
        if user_ids is not None:
            uid_list = [int(u) for u in user_ids if u]
            if not uid_list:
                return set()
            where.append("t.user_id = ANY(%s)")
            params.append(uid_list)
        if exclude_ids:
            ex_list = [int(i) for i in exclude_ids if i]
            if ex_list:
                where.append("t.id <> ALL(%s)")
                params.append(ex_list)
        self.env.cr.execute(
            f"""
            SELECT DISTINCT t.user_id, rel.group_id
              FROM hr_auto_role_temporary t
              JOIN hr_auto_role_temp_group_rel rel ON rel.temp_id = t.id
             WHERE {' AND '.join(where)}
               AND t.user_id IS NOT NULL
            """,
            params,
        )
        return {(r[0], r[1]) for r in self.env.cr.fetchall() if r[0] and r[1]}

    @api.model
    def _rule_protected_pairs(self, user_ids):
        """Return set of (user_id, group_id) granted by active automated rules."""
        uid_list = [int(u) for u in user_ids if u]
        if not uid_list:
            return set()
        self.env.cr.execute(
            """
            SELECT DISTINCT g.user_id, g.group_id
              FROM hr_auto_role_grant g
             WHERE g.user_id = ANY(%s)
               AND g.group_id IS NOT NULL
            """,
            [uid_list],
        )
        return {(r[0], r[1]) for r in self.env.cr.fetchall() if r[0] and r[1]}

    @api.model
    def _sync_manual_removals(self, user_id, removed_group_ids, actor=None):
        """Keep active temporary records consistent when roles are removed manually/externally."""
        if not user_id or not removed_group_ids:
            return
        removed_set = set(removed_group_ids)
        active_recs = self.sudo().search([
            ('user_id', '=', user_id),
            ('state', '=', 'active'),
            ('group_ids', 'in', list(removed_set)),
        ])
        now = fields.Datetime.now()
        actor = actor or self.env.user
        for rec in active_recs:
            remaining = rec.group_ids.filtered(lambda g: g.id not in removed_set)
            if remaining:
                rec.sudo().write({'group_ids': [(6, 0, remaining.ids)]})
            else:
                rec.sudo().write({
                    'state': 'revoked',
                    'revoked_by_id': actor.id if actor else False,
                    'revoked_date': now,
                })

    # ------------------------------------------------------------------
    # Lifecycle transitions
    # ------------------------------------------------------------------
    def _activate_records(self, actor=None, now=None):
        now = now or fields.Datetime.now()
        actor = actor or self.env.user
        actor_name = actor.name if actor else 'System'
        Users = self.env['res.users'].sudo().with_context(active_test=False, auto_role_sync=True)
        Log = self.env['hr.auto.role.log'].sudo()
        Notifier = self.env['hr.auto.role.notification.config'].sudo()

        for rec in self.sudo():
            if rec.state != 'scheduled' or not rec.user_id or not rec.group_ids:
                continue
            user = rec.user_id
            cur_gids = set(user.group_ids.ids)
            to_add = rec.group_ids.filtered(lambda g: g.id not in cur_gids)
            if to_add:
                Users.browse(user.id).write({'group_ids': [(4, g.id) for g in to_add]})

            vals = {
                'state': 'active',
                'granted_date': now,
                'granted_by_id': actor.id if actor else rec.granted_by_id.id,
            }
            if rec.date_start > now:
                vals['date_start'] = now
            rec.write(vals)

            expiry_str = fields.Datetime.to_string(rec.date_end)
            reason_suffix = (' — %s' % rec.reason) if rec.reason else ''
            entries = []
            for grp in rec.group_ids:
                entries.append({
                    'rule_name': False,
                    'group_name': grp.display_name,
                    'old_role': _('None (No access)') if grp in to_add else grp.display_name,
                    'new_role': grp.display_name,
                    'change_date': now,
                    'source': 'temporary',
                    'action': 'granted',
                    'actor_id': actor.id if actor else False,
                    'actor_name': actor_name,
                    'user_id': user.id,
                    'user_login': user.login,
                    'employee_id': rec.employee_id.id,
                    'employee_name': rec.employee_id.name,
                    'details': _('Temporary access granted until %s%s') % (expiry_str, reason_suffix),
                })
            if entries:
                Log.create(entries)
            Notifier._notify_temporary_role_event(rec, 'granted', actor=actor)

    def _deactivate_records(self, target_state='expired', actor=None, now=None):
        now = now or fields.Datetime.now()
        actor = actor or self.env.user
        actor_name = actor.name if actor else 'System'
        Users = self.env['res.users'].sudo().with_context(active_test=False, auto_role_sync=True)
        Log = self.env['hr.auto.role.log'].sudo()
        Notifier = self.env['hr.auto.role.notification.config'].sudo()

        recs = self.sudo().filtered(lambda r: r.state in ('scheduled', 'active'))
        if not recs:
            return 0

        user_ids = recs.mapped('user_id').ids
        rule_protected = self._rule_protected_pairs(user_ids)
        processed = 0

        for rec in recs:
            was_active = rec.state == 'active'
            user = rec.user_id
            revoked_groups = self.env['res.groups']

            if was_active and user and rec.group_ids:
                other_temp = self._active_protected_pairs([user.id], exclude_ids=[rec.id])
                protected = rule_protected | other_temp
                cur_gids = set(user.group_ids.ids)
                to_remove = rec.group_ids.filtered(
                    lambda g: g.id in cur_gids and (user.id, g.id) not in protected
                )
                if to_remove:
                    Users.browse(user.id).write({'group_ids': [(3, g.id) for g in to_remove]})
                    revoked_groups = to_remove

            rec.write({
                'state': target_state,
                'revoked_by_id': actor.id if (actor and target_state == 'revoked') else False,
                'revoked_date': now,
            })
            processed += 1

            if revoked_groups:
                if target_state == 'expired':
                    detail_msg = _('Temporary access auto-expired (end: %s).') % fields.Datetime.to_string(rec.date_end)
                else:
                    detail_msg = _('Temporary access revoked early by %s.') % actor_name
                Log.create([{
                    'rule_name': False,
                    'group_name': grp.display_name,
                    'old_role': grp.display_name,
                    'new_role': _('None (Revoked)'),
                    'change_date': now,
                    'source': 'temporary',
                    'action': 'revoked',
                    'actor_id': actor.id if (actor and target_state == 'revoked') else False,
                    'actor_name': actor_name if target_state == 'revoked' else 'System (Auto-Expiry)',
                    'user_id': user.id,
                    'user_login': user.login,
                    'employee_id': rec.employee_id.id,
                    'employee_name': rec.employee_id.name,
                    'details': detail_msg,
                } for grp in revoked_groups])
                Notifier._notify_temporary_role_event(
                    rec, target_state, revoked_groups=revoked_groups, actor=actor
                )
        return processed

    # ------------------------------------------------------------------
    # UI Button Actions
    # ------------------------------------------------------------------
    def action_activate(self):
        now = fields.Datetime.now()
        if not self.env.su:
            self.env['hr.auto.role.config']._check_self_access_change(
                self.mapped('user_id'),
                action_label=_('activate temporary roles for yourself'),
            )
        self.env['hr.auto.role.rule']._check_protected_groups(self.mapped('group_ids'))
        for rec in self:
            if rec.state != 'scheduled':
                raise UserError(_("Only Scheduled temporary assignments can be activated."))
            if not rec.user_id:
                raise UserError(_("Employee '%s' does not have an internal user account.", rec.employee_id.name))
            if not rec.group_ids:
                raise UserError(_("Select at least one Temporary Role before activating."))
            if rec.date_end <= now:
                raise UserError(_("Expiry Date & Time must be in the future before activating."))
        self._activate_records(actor=self.env.user, now=now)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Temporary Access Activated'),
                'message': _('Temporary roles have been granted and will auto-expire at the configured time.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    def action_revoke_early(self):
        if not self.env.su:
            self.env['hr.auto.role.config']._check_self_access_change(
                self.mapped('user_id'),
                action_label=_('revoke temporary roles for yourself'),
            )
        self.env['hr.auto.role.rule']._check_protected_groups(self.mapped('group_ids'))
        self._deactivate_records(target_state='revoked', actor=self.env.user)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Temporary Access Revoked'),
                'message': _('Temporary access has been ended early.'),
                'type': 'warning',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    def _extend_by_days(self, days):
        now = fields.Datetime.now()
        for rec in self:
            if rec.state not in ('scheduled', 'active'):
                raise UserError(_("Only Scheduled or Active temporary grants can be extended."))
            base_dt = max(now, rec.date_end or now)
            rec.write({
                'date_end': base_dt + timedelta(days=days),
                'reminder_sent': False,
            })
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Expiry Extended'),
                'message': _('Temporary access extended by %s day(s).') % days,
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    def action_extend_1d(self):
        return self._extend_by_days(1)

    def action_extend_7d(self):
        return self._extend_by_days(7)

    # ------------------------------------------------------------------
    # Cron / Auto-Expiry Engine
    # ------------------------------------------------------------------
    @api.model
    def _process_due_grants(self, now=None):
        """Activate scheduled grants whose start arrived, expire overdue grants, and send reminders."""
        now = now or fields.Datetime.now()
        activated = expired = reminded = 0

        # 1. Activate scheduled grants whose window is currently open
        due_start = self.sudo().search([
            ('state', '=', 'scheduled'),
            ('date_start', '<=', now),
            ('date_end', '>', now),
        ])
        if due_start:
            due_start._activate_records(actor=None, now=now)
            activated = len(due_start)

        # 2. Expire scheduled grants whose end passed before activation
        missed_window = self.sudo().search([
            ('state', '=', 'scheduled'),
            ('date_end', '<=', now),
        ])
        if missed_window:
            expired += missed_window._deactivate_records(target_state='expired', actor=None, now=now)

        # 3. Expire active grants whose date_end has arrived
        due_expire = self.sudo().search([
            ('state', '=', 'active'),
            ('date_end', '<=', now),
        ])
        if due_expire:
            expired += due_expire._deactivate_records(target_state='expired', actor=None, now=now)

        # 4. Upcoming expiry reminders
        Notifier = self.env['hr.auto.role.notification.config'].sudo()
        cfg = Notifier.get_config()
        if cfg.notifications_enabled and cfg.temp_reminder_hours > 0:
            cutoff = now + timedelta(hours=cfg.temp_reminder_hours)
            soon_recs = self.sudo().search([
                ('state', '=', 'active'),
                ('reminder_sent', '=', False),
                ('date_end', '>', now),
                ('date_end', '<=', cutoff),
            ])
            for rec in soon_recs:
                Notifier._notify_temporary_role_event(rec, 'expiring_soon')
                rec.reminder_sent = True
                reminded += 1

        if activated or expired or reminded:
            _logger.info(
                "Temporary roles processed: activated=%s expired=%s reminded=%s",
                activated, expired, reminded,
            )
        return {'activated': activated, 'expired': expired, 'reminded': reminded}

    @api.model
    def _cron_process_temporary_roles(self):
        return self.sudo()._process_due_grants()
