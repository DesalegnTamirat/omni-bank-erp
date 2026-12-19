# -*- coding: utf-8 -*-
from odoo import _, api, models


class ResUsers(models.Model):
    _inherit = 'res.users'

    @api.model_create_multi
    def create(self, vals_list):
        users = super().create(vals_list)
        ctx = self.env.context
        if not ctx.get('install_mode') and not ctx.get('auto_role_sync'):
            base_user = self.env.ref('base.group_user', raise_if_not_found=False)
            base_id = base_user.id if base_user else None
            changes = {}
            for user in users:
                if user.share:
                    continue
                gids = set(user.sudo().group_ids.ids)
                if base_id:
                    gids.discard(base_id)
                if gids:
                    changes[user.id] = {'added': gids, 'removed': set()}
            if changes:
                self.env['hr.auto.role.log'].sudo()._record_external_changes(
                    changes, origin_label='Settings / User Create')
            self.env['hr.auto.role.rule']._trigger_sync('user')
        return users

    def write(self, vals):
        ctx = self.env.context
        has_group_key = (
            'group_ids' in vals
            or any(k.startswith(('in_group_', 'sel_groups_')) for k in vals)
        )
        check_self = (
            not self.env.su
            and self.env.uid != 1
            and not ctx.get('install_mode')
            and not ctx.get('auto_role_sync')
            and (has_group_key or 'active' in vals)
            and self.env.uid in self.ids
        )
        if check_self and 'active' in vals:
            self.env['hr.auto.role.config']._check_self_access_change(
                self.filtered(lambda u: u.id == self.env.uid),
                action_label=_('modify your own active status'),
            )
        track_groups = (
            has_group_key
            and not ctx.get('install_mode')
            and not ctx.get('auto_role_sync')
            and not ctx.get('role_management_manual_wizard')
        )
        track_active = (
            'active' in vals
            and not ctx.get('install_mode')
            and not ctx.get('auto_role_sync')
        )
        before = {}
        if track_groups or check_self:
            before = {u.id: set(u.sudo().group_ids.ids) for u in self}
        before_active = {u.id: bool(u.active) for u in self} if track_active else {}

        res = super().write(vals)

        if check_self and has_group_key:
            me = self.filtered(lambda u: u.id == self.env.uid)
            if me and set(me.sudo().group_ids.ids) != before.get(me.id, set()):
                self.env['hr.auto.role.config']._check_self_access_change(
                    me, action_label=_('modify your own security groups or privileges'),
                )

        if track_groups:
            changes = {}
            for u in self:
                after = set(u.sudo().group_ids.ids)
                prev = before.get(u.id, set())
                added = after - prev
                removed = prev - after
                if added or removed:
                    changes[u.id] = {'added': added, 'removed': removed}
            if changes:
                self.env['hr.auto.role.log'].sudo()._record_external_changes(
                    changes, origin_label='Settings / Users')

        if track_active:
            target_active = bool(vals.get('active'))
            toggled = self.filtered(
                lambda u: not u.share and before_active.get(u.id) != target_active
            )
            if toggled:
                self.env['hr.auto.role.log'].sudo()._record_user_status_changes(
                    toggled,
                    is_enable=target_active,
                    source='settings',
                    actor=self.env.user,
                )
                self.env['hr.auto.role.notification.config'].sudo()._notify_user_status_change(
                    toggled,
                    is_enable=target_active,
                    actor=self.env.user,
                    note='Changed via Settings / Users',
                )

        if {'active', 'share'} & set(vals) and not ctx.get('auto_role_sync'):
            self.env['hr.auto.role.rule']._trigger_sync('user')
        return res
