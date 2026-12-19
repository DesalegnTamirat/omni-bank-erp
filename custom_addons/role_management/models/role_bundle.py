# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError


class HrAutoRoleBundle(models.Model):
    _name = 'hr.auto.role.bundle'
    _description = 'Role Bundle / Job Profile'
    _order = 'sequence, name, id'

    name = fields.Char(string='Bundle Name', required=True, index=True)
    code = fields.Char(string='Code', index=True, copy=False)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True, index=True)
    description = fields.Text(string='Description / Scope')

    group_ids = fields.Many2many(
        'res.groups', 'hr_auto_role_bundle_group_rel', 'bundle_id', 'group_id',
        string='Included Roles', required=True,
        help="Security groups bundled together under this job/access profile.")
    group_count = fields.Integer(compute='_compute_counts', string='Roles')

    rule_ids = fields.Many2many(
        'hr.auto.role.rule', 'hr_auto_role_rule_bundle_rel', 'bundle_id', 'rule_id',
        string='Linked Rules', readonly=True)
    rule_count = fields.Integer(compute='_compute_counts', string='Linked Rules')

    temp_role_ids = fields.Many2many(
        'hr.auto.role.temporary', 'hr_auto_role_temp_bundle_rel', 'bundle_id', 'temp_id',
        string='Linked Temporary Grants', readonly=True)

    @api.depends('group_ids', 'rule_ids')
    def _compute_counts(self):
        for rec in self:
            rec.group_count = len(rec.group_ids)
            rec.rule_count = len(rec.rule_ids)

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        if not self.env.su:
            self.env['hr.auto.role.rule']._check_protected_groups(records.mapped('group_ids'))
        Log = self.env['hr.auto.role.log'].sudo()
        for rec in records:
            roles_str = ', '.join(sorted(rec.group_ids.mapped('display_name'))) or _('None')
            Log._log_security_event(
                target_label=_('Bundle: %s', rec.name),
                old_state=_('None'),
                new_state=roles_str,
                action='granted',
                source='bundle',
                details=_('Created Role Bundle "%(name)s" with roles: %(roles)s.',
                          name=rec.name, roles=roles_str),
            )
        return records

    def write(self, vals):
        track_groups = 'group_ids' in vals
        track_active = 'active' in vals
        before = {b.id: set(b.group_ids.ids) for b in self} if track_groups else {}

        res = super().write(vals)

        if track_groups and not self.env.su:
            self.env['hr.auto.role.rule']._check_protected_groups(self.mapped('group_ids'))

        Log = self.env['hr.auto.role.log'].sudo()
        if track_groups:
            Groups = self.env['res.groups'].sudo()
            for bundle in self:
                after = set(bundle.group_ids.ids)
                prev = before.get(bundle.id, set())
                added = after - prev
                removed = prev - after
                if added or removed:
                    added_names = ', '.join(sorted(Groups.browse(list(added)).mapped('display_name'))) or _('None')
                    removed_names = ', '.join(sorted(Groups.browse(list(removed)).mapped('display_name'))) or _('None')
                    Log._log_security_event(
                        target_label=_('Bundle: %s', bundle.name),
                        old_state=_('Removed: %s', removed_names),
                        new_state=_('Added: %s', added_names),
                        action='granted' if added else 'revoked',
                        source='bundle',
                        details=_('Updated Role Bundle "%(name)s" (Added: %(a)s; Removed: %(r)s).',
                                  name=bundle.name, a=added_names, r=removed_names),
                    )
                    bundle._sync_linked_rules(added_gids=added, removed_gids=removed)
        if track_active:
            for bundle in self:
                Log._log_security_event(
                    target_label=_('Bundle: %s', bundle.name),
                    old_state=_('Archived') if bundle.active else _('Active'),
                    new_state=_('Active') if bundle.active else _('Archived'),
                    action='granted' if bundle.active else 'revoked',
                    source='bundle',
                    details=_('%s Role Bundle "%s".',
                              _('Restored') if bundle.active else _('Archived'), bundle.name),
                )
        return res

    def unlink(self):
        snap = [(b.name, ', '.join(sorted(b.group_ids.mapped('display_name'))) or _('None')) for b in self]
        res = super().unlink()
        Log = self.env['hr.auto.role.log'].sudo()
        for name, roles_str in snap:
            Log._log_security_event(
                target_label=_('Bundle: %s', name),
                old_state=roles_str,
                new_state=_('Deleted'),
                action='revoked',
                source='bundle',
                details=_('Deleted Role Bundle "%s".', name),
            )
        return res

    def _sync_linked_rules(self, added_gids=None, removed_gids=None):
        """Propagate bundle group changes to linked rules and re-sync active ones."""
        self.ensure_one()
        added_gids = set(added_gids or ())
        removed_gids = set(removed_gids or ())
        current_gids = set(self.group_ids.ids)

        synced_rules = 0
        for rule in self.rule_ids.sudo():
            other_bundle_gids = set((rule.bundle_ids - self).mapped('group_ids').ids)
            cur_rule_gids = set(rule.group_ids.ids)
            if not added_gids and not removed_gids:
                # Manual resync: ensure all current bundle groups are included
                new_gids = cur_rule_gids | current_gids
            else:
                effective_remove = removed_gids - other_bundle_gids
                new_gids = (cur_rule_gids | current_gids) - effective_remove

            if new_gids != cur_rule_gids:
                if not new_gids and rule.state == 'active':
                    raise UserError(_(
                        "Cannot remove the last role from active rule '%s'. Disable or archive the rule first.",
                        rule.name,
                    ))
                rule.with_context(auto_role_bundle_sync=True).write({
                    'group_ids': [(6, 0, sorted(new_gids))],
                    'state': rule.state,
                })
                if rule.active and rule.state == 'active':
                    rule._sync_rule(source='rule')
                synced_rules += 1
        return synced_rules

    def action_sync_linked_rules(self):
        self.env['hr.auto.role.rule']._ensure_role_admin()
        total = 0
        for bundle in self:
            total += bundle._sync_linked_rules()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Bundle Rules Synced'),
                'message': _('Updated and synced %s linked rule(s).') % total,
                'type': 'success',
                'sticky': False,
            },
        }

    def action_open_assign_wizard(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Assign Bundle: %s', self.name),
            'res_model': 'hr.role.assign.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_bundle_ids': [(6, 0, [self.id])],
                'default_note': _('Assigned via Role Bundle: %s', self.name),
            },
        }

    def action_view_rules(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Rules Using %s', self.name),
            'res_model': 'hr.auto.role.rule',
            'view_mode': 'list,form',
            'domain': [('id', 'in', self.rule_ids.ids)],
        }
