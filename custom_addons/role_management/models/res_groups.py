# -*- coding: utf-8 -*-
from odoo import _, models


class ResGroups(models.Model):
    _inherit = 'res.groups'

    def write(self, vals):
        ctx = self.env.context
        check_self = (
            'user_ids' in vals
            and not self.env.su
            and self.env.uid != 1
            and not ctx.get('install_mode')
            and not ctx.get('auto_role_sync')
        )
        track_users = (
            'user_ids' in vals
            and not ctx.get('install_mode')
            and not ctx.get('auto_role_sync')
            and not ctx.get('role_management_manual_wizard')
        )
        before = {}
        if track_users or check_self:
            before = {g.id: set(g.sudo().user_ids.ids) for g in self}

        res = super().write(vals)

        if check_self:
            actor_uid = self.env.uid
            for g in self:
                after = set(g.sudo().user_ids.ids)
                prev = before.get(g.id, set())
                if actor_uid in (after ^ prev):
                    self.env['hr.auto.role.config']._check_self_access_change(
                        self.env.user,
                        action_label=_('add or remove yourself from group "%s"', g.display_name),
                    )

        if track_users:
            changes = {}
            for g in self:
                after = set(g.sudo().user_ids.ids)
                prev = before.get(g.id, set())
                for uid in after - prev:
                    changes.setdefault(uid, {'added': set(), 'removed': set()})['added'].add(g.id)
                for uid in prev - after:
                    changes.setdefault(uid, {'added': set(), 'removed': set()})['removed'].add(g.id)
            if changes:
                self.env['hr.auto.role.log'].sudo()._record_external_changes(
                    changes, origin_label='Settings / Groups')

        return res
