# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class HrRoleOffboardWizard(models.TransientModel):
    _name = 'hr.role.offboard.wizard'
    _description = 'Offboarded Employee Access Cleanup'

    default_action_mode = fields.Selection([
        ('revoke_roles', 'Revoke Extra Roles (Keep User)'),
        ('revoke_and_disable', 'Revoke Roles & Archive User Account'),
    ], string='Default Cleanup Action', default='revoke_roles', required=True)
    note = fields.Char(string='Audit Reason', default='Offboarding access cleanup')
    line_ids = fields.One2many('hr.role.offboard.line', 'wizard_id', string='Offboarded Employees')
    total_count = fields.Integer(compute='_compute_counts', string='Total Found')
    selected_count = fields.Integer(compute='_compute_counts', string='Selected')

    @api.depends('line_ids.selected')
    def _compute_counts(self):
        for wiz in self:
            wiz.total_count = len(wiz.line_ids)
            wiz.selected_count = len(wiz.line_ids.filtered('selected'))

    @api.onchange('default_action_mode')
    def _onchange_default_action_mode(self):
        if self.default_action_mode:
            for line in self.line_ids:
                line.action_mode = self.default_action_mode

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        if 'line_ids' in fields_list and 'line_ids' not in res:
            emps = self.env['hr.employee'].sudo().with_context(active_test=False).search([
                ('active', '=', False),
                ('user_id', '!=', False),
                ('user_id.active', '=', True),
                ('user_id.share', '=', False),
            ], order='name, id')
            if emps:
                base_gids = set(self.env['ir.model.data'].sudo().search([
                    ('model', '=', 'res.groups'), ('module', '=', 'base')
                ]).mapped('res_id'))
                base_user = self.env.ref('base.group_user', raise_if_not_found=False)
                base_user_id = base_user.id if base_user else None
                tracked_rows = self.env['hr.auto.role.grant'].sudo().search_read(
                    [('user_id', 'in', emps.mapped('user_id').ids)],
                    ['user_id', 'group_id'],
                )
                tracked_by_uid = {}
                for r in tracked_rows:
                    if r.get('user_id') and r.get('group_id'):
                        tracked_by_uid.setdefault(r['user_id'][0], set()).add(r['group_id'][0])

                # Preload user groups in batch before building lines
                _ = emps.mapped('user_id.group_ids.display_name')
                lines = []
                for emp in emps:
                    u = emp.user_id.sudo()
                    direct_gids = set(u.group_ids.ids)
                    tracked_gids = tracked_by_uid.get(u.id, set())
                    removable = [
                        g for g in u.group_ids
                        if g.id != base_user_id and (g.id not in base_gids or g.id in tracked_gids)
                    ]
                    if direct_gids and not removable and u.active:
                        summary = _('Base internal login only (no extra roles)')
                    elif removable:
                        summary = ', '.join(sorted(g.display_name for g in removable))
                    else:
                        summary = _('None')
                    lines.append((0, 0, {
                        'selected': True,
                        'employee_id': emp.id,
                        'user_id': u.id,
                        'user_login': u.login,
                        'removable_group_ids': [(6, 0, [g.id for g in removable])],
                        'role_summary': summary,
                        'role_count': len(removable),
                        'action_mode': res.get('default_action_mode', 'revoke_roles'),
                    }))
                res['line_ids'] = lines
        return res

    def action_apply_cleanup(self):
        self.ensure_one()
        self.env['hr.auto.role.rule']._ensure_role_admin()
        selected = self.line_ids.filtered('selected')
        if not selected:
            raise UserError(_("Select at least one offboarded employee to clean up."))

        all_groups = selected.mapped('removable_group_ids')
        if all_groups:
            self.env['hr.auto.role.rule']._check_protected_groups(all_groups)

        actor = self.env.user
        actor_name = actor.name if actor else 'System'
        now = fields.Datetime.now()
        Grant = self.env['hr.auto.role.grant'].sudo()
        TempRole = self.env['hr.auto.role.temporary'].sudo()
        Log = self.env['hr.auto.role.log'].sudo()
        Notifier = self.env['hr.auto.role.notification.config'].sudo()

        cleaned_users = 0
        revoked_roles = 0
        disabled_users = 0
        reason_base = self.note or _('Offboarding access cleanup')

        for line in selected:
            user = line.user_id.sudo()
            if not user:
                continue
            if line.action_mode == 'revoke_and_disable' and user.id in (self.env.uid, 1):
                raise UserError(_("Cannot disable the current logged-in or root user account (%s).", user.login))

            rm_groups = line.removable_group_ids.filtered(lambda g: g in user.group_ids)
            rm_ids = rm_groups.ids
            if rm_ids:
                user.with_context(role_management_manual_wizard=True).write({
                    'group_ids': [(3, gid) for gid in rm_ids],
                })
                revoked_roles += len(rm_ids)

            Grant.search([('user_id', '=', user.id)]).unlink()
            TempRole._sync_manual_removals(user.id, rm_ids or user.group_ids.ids, actor=actor)

            if line.action_mode == 'revoke_and_disable' and user.active:
                user.with_context(auto_role_sync=True).write({'active': False})
                disabled_users += 1
                Log._record_user_status_changes(
                    user,
                    is_enable=False,
                    source='manual',
                    actor=actor,
                    emp_by_uid={user.id: line.employee_id},
                    details=_('%s (User archived)') % reason_base,
                )
                Notifier._notify_user_status_change(
                    user,
                    is_enable=False,
                    actor=actor,
                    emp_by_uid={user.id: line.employee_id},
                    note=reason_base,
                )

            cleaned_users += 1
            mode_note = _('%s (User archived)') % reason_base if line.action_mode == 'revoke_and_disable' else reason_base
            if rm_groups:
                Log.create([{
                    'rule_name': False,
                    'group_name': grp.display_name,
                    'old_role': grp.display_name,
                    'new_role': _('None (Revoked)'),
                    'change_date': now,
                    'source': 'manual',
                    'action': 'revoked',
                    'actor_id': actor.id if actor else False,
                    'actor_name': actor_name,
                    'user_id': user.id,
                    'user_login': user.login,
                    'employee_id': line.employee_id.id,
                    'employee_name': line.employee_id.name,
                    'details': mode_note,
                } for grp in rm_groups])
                Notifier._notify_user_role_change(
                    user, line.employee_id, [], sorted(rm_groups, key=lambda g: g.display_name),
                    'manual', actor, note=mode_note,
                )

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Offboarding Cleanup Complete'),
                'message': _(
                    'Processed %(u)s employee(s): revoked %(r)s role(s), archived %(d)s user(s).',
                    u=cleaned_users, r=revoked_roles, d=disabled_users,
                ),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }


class HrRoleOffboardLine(models.TransientModel):
    _name = 'hr.role.offboard.line'
    _description = 'Offboarded Employee Cleanup Line'

    wizard_id = fields.Many2one('hr.role.offboard.wizard', ondelete='cascade', index=True)
    selected = fields.Boolean(string='Clean Up', default=True)
    employee_id = fields.Many2one('hr.employee', string='Archived Employee', readonly=True)
    user_id = fields.Many2one('res.users', string='Active User', readonly=True)
    user_login = fields.Char(string='Login', readonly=True)
    removable_group_ids = fields.Many2many(
        'res.groups', 'hr_role_offboard_line_group_rel', 'line_id', 'group_id',
        string='Extra Roles Held', readonly=True)
    role_summary = fields.Char(string='Roles Held', readonly=True)
    role_count = fields.Integer(string='Role Count', readonly=True)
    action_mode = fields.Selection([
        ('revoke_roles', 'Revoke Extra Roles (Keep User)'),
        ('revoke_and_disable', 'Revoke Roles & Archive User Account'),
    ], string='Cleanup Action', required=True, default='revoke_roles')
