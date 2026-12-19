# -*- coding: utf-8 -*-
from odoo import models, fields, api, _

DELETE_POLICY_SELECTION = [
    ('soft', 'Soft Delete (Archive / Change Status)'),
    ('soft_or_permanent', 'Soft Delete if Native Field Exists, Else Permanent'),
    ('permanent', 'Permanent Delete (Exception List)'),
    ('block', 'Block All Deletions'),
]

OVERRIDE_DELETE_POLICY_SELECTION = [
    ('inherit', 'Inherit Default Policy'),
    *DELETE_POLICY_SELECTION,
]


def invalidate_delete_policy_cache(env):
    """Clear RAM policy and audit rule caches across the registry."""
    registry = getattr(env, 'registry', None)
    if not registry:
        return
    for attr in (
        '_audit_delete_policy_cache',
        '_active_audit_rules',
        '_audit_model_ctx',
        '_audit_exclude_odoobot',
        '_audit_exclude_imports',
    ):
        if hasattr(registry, attr):
            try:
                delattr(registry, attr)
            except Exception:
                pass
    try:
        registry.clear_cache()
    except Exception:
        pass


class AuditDeletePolicy(models.Model):
    """
    Per-module Deletion Policy configuration for centralized delete governance.
    Allows admins to designate which modules allow Permanent Delete,
    which enforce Soft Delete (Archive/Inactive), or which block deletion.
    """
    _name = 'audit.delete.policy'
    _description = 'Module Deletion Policy'
    _order = 'application desc, module_name asc'

    name = fields.Char(string='Module Title', compute='_compute_name', store=True)
    module_id = fields.Many2one(
        'ir.module.module',
        string='Module',
        required=True,
        ondelete='cascade',
        domain="[('state', '=', 'installed')]",
    )
    module_name = fields.Char(
        related='module_id.name',
        string='Technical Module Name',
        store=True,
        readonly=True,
        index=True,
    )
    application = fields.Boolean(
        related='module_id.application',
        string='Application',
        store=True,
        readonly=True,
    )
    author = fields.Char(
        related='module_id.author',
        string='Author',
        readonly=True,
    )
    # config_id = fields.Many2one(
    #     'audit.config',
    #     string='Audit Configuration',
    #     default=lambda self: self.env['audit.config'].sudo().search([], limit=1).id,
    #     ondelete='set null',
    # )
    config_id = fields.Many2one(
        'audit.config',
        string='Audit Configuration',
        ondelete='set null',
    )
    delete_policy = fields.Selection(
        OVERRIDE_DELETE_POLICY_SELECTION,
        string='Deletion Policy',
        required=True,
        default='inherit',
        help="Defines how record deletion (unlink) behaves for models belonging to this module:\n"
             "- Inherit Default Policy: Uses Default Deletion Policy from Audit Settings (Soft Delete / Archive).\n"
             "- Soft Delete (Archive / Change Status): Archives or updates status (never permanently deletes).\n"
             "- Soft Delete if Native Field Exists, Else Permanent: Uses native active/state if available, else permanently deletes.\n"
             "- Permanent Delete (Exception List): Automatically executes real database deletion for this module.\n"
             "- Block All Deletions: Disallows both soft and permanent deletion.",
    )
    effective_policy = fields.Selection(
        DELETE_POLICY_SELECTION,
        string='Effective Policy',
        compute='_compute_effective_policy',
    )
    model_count = fields.Integer(
        string='Audit Rules / Models',
        compute='_compute_model_count',
    )
    active = fields.Boolean(string='Active', default=True)
    notes = fields.Char(string='Notes / Policy Justification')

    _module_uniq = models.Constraint(
        'unique (module_id)',
        'A deletion policy already exists for this module.',
    )

    @api.depends('module_id', 'module_id.shortdesc', 'module_id.name')
    def _compute_name(self):
        for rec in self:
            if rec.module_id:
                rec.name = rec.module_id.shortdesc or rec.module_id.name
            else:
                rec.name = False

    def _compute_effective_policy(self):
        cfg = self.env['audit.config'].sudo().get_config()
        default_policy = cfg.default_delete_policy or 'soft'
        for rec in self:
            if rec.active and rec.delete_policy and rec.delete_policy != 'inherit':
                rec.effective_policy = rec.delete_policy
            else:
                rec.effective_policy = default_policy

    def _compute_model_count(self):
        mod_names = [r.module_name for r in self if r.module_name]
        rule_counts = {}
        imd_counts = {}
        if mod_names:
            for mod, cnt in self.env['audit.rule'].sudo()._read_group(
                domain=[('module', 'in', mod_names)],
                groupby=['module'],
                aggregates=['__count'],
            ):
                if mod:
                    rule_counts[mod] = cnt
            for mod, cnt in self.env['ir.model.data'].sudo()._read_group(
                domain=[('model', '=', 'ir.model'), ('module', 'in', mod_names)],
                groupby=['module'],
                aggregates=['__count'],
            ):
                if mod:
                    imd_counts[mod] = cnt
        for rec in self:
            mod_name = rec.module_name
            if not mod_name:
                rec.model_count = 0
            else:
                rec.model_count = rule_counts.get(mod_name) or imd_counts.get(mod_name) or 0

    @api.model
    def _sync_modules_internal(self):
        """Ensure every installed Odoo module has a row in audit.delete.policy (default: inherit)."""
        config = self.env['audit.config'].sudo().get_config()
        existing = {
            p.module_id.id: p
            for p in self.sudo().with_context(active_test=False).search([])
        }
        installed_mods = self.env['ir.module.module'].sudo().search([
            ('state', '=', 'installed'),
        ])
        to_create = []
        for mod in installed_mods:
            if mod.id in existing:
                rec = existing[mod.id]
                if not rec.config_id and config:
                    rec.config_id = config.id
                continue
            to_create.append({
                'module_id': mod.id,
                'config_id': config.id if config else False,
                'delete_policy': 'inherit',
                'active': True,
            })
        if to_create:
            self.sudo().create(to_create)
        return len(to_create)

    def action_sync_modules(self):
        """Synchronize installed modules into Module Deletion Policies."""
        created_count = self.env['audit.delete.policy']._sync_modules_internal()
        invalidate_delete_policy_cache(self.env)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Module Synchronization Completed'),
                'message': (
                    _('Added %s newly installed module(s) to Deletion Policies.') % created_count
                    if created_count > 0
                    else _('All installed modules are already synchronized.')
                ),
                'type': 'success' if created_count > 0 else 'info',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    @api.model
    def action_open_module_policies(self):
        """Sync missing installed modules on open so the configuration list is always populated."""
        self._sync_modules_internal()
        action = self.env['ir.actions.actions']._for_xml_id('audit_trail.action_audit_delete_policy')
        return action

    def action_view_module_rules(self):
        """Open Audit Rules belonging to this module (syncing any missing rules first)."""
        self.ensure_one()
        self.env['audit.rule'].sudo()._sync_models_internal()
        return {
            'name': _('Audit Rules — %s') % (self.name or self.module_name),
            'type': 'ir.actions.act_window',
            'res_model': 'audit.rule',
            'view_mode': 'list,form',
            'domain': [('module', '=', self.module_name)],
            'context': {'default_delete_policy': self.delete_policy if self.delete_policy != 'inherit' else 'inherit'},
        }

    # @api.model_create_multi
    # def create(self, vals_list):
    #     records = super().create(vals_list)
    #     invalidate_delete_policy_cache(self.env)
    #     return records

    @api.model_create_multi
    def create(self, vals_list):
        config = None
        for vals in vals_list:
            if not vals.get('config_id'):
                config = config or self.env['audit.config'].sudo().get_config()
                vals['config_id'] = config.id
        records = super().create(vals_list)
        invalidate_delete_policy_cache(self.env)
        return records

    def write(self, vals):
        res = super().write(vals)
        invalidate_delete_policy_cache(self.env)
        return res

    def unlink(self):
        res = super().unlink()
        invalidate_delete_policy_cache(self.env)
        return res
