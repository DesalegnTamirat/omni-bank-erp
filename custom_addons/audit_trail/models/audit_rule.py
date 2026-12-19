# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from .audit_delete_policy import (
    DELETE_POLICY_SELECTION,
    OVERRIDE_DELETE_POLICY_SELECTION,
    invalidate_delete_policy_cache,
)

AUDITED_AUDIT_MODELS = ('audit.config', 'audit.rule', 'audit.delete.policy')


class AuditRule(models.Model):
    """
    Defines which models (and which operations) should be audited.
    Admins enable auditing per model from the Audit > Configuration menu.
    """
    _name = 'audit.rule'
    _description = 'Audit Rule'
    _order = 'model_id'

    name = fields.Char(string='Rule Name', required=True)
    model_id = fields.Many2one(
        'ir.model', string='Model', required=True, ondelete='cascade',
        help='The Odoo model to audit (e.g. res.partner, sale.order)'
    )
    model_name = fields.Char(
        related='model_id.model', string='Technical Model Name', store=True, readonly=True
    )
    module = fields.Char(
        string='Module', compute='_compute_module', store=True,
        help='The Odoo module that owns this model'
    )
    active = fields.Boolean(default=True, string='Active')

    # Which operations to log
    log_create = fields.Boolean(string='Log Create', default=True)
    log_write  = fields.Boolean(string='Log Write',  default=True)
    log_unlink = fields.Boolean(string='Log Unlink', default=True)

    delete_policy = fields.Selection(
        OVERRIDE_DELETE_POLICY_SELECTION,
        string='Deletion Policy',
        required=True,
        default='inherit',
        help="Optional per-model deletion override. Leave as 'Inherit Default Policy' to follow the module policy "
             "in Deletion Policies (or System Default Policy in Settings).",
    )
    effective_delete_policy = fields.Selection(
        DELETE_POLICY_SELECTION,
        string='Effective Deletion Policy',
        compute='_compute_effective_delete_policy',
    )

    # Optional: restrict auditing to specific fields only (blank = all fields)
    field_ids = fields.Many2many(
        'ir.model.fields', string='Fields to Audit',
        domain="[('model_id', '=', model_id)]",
        help='Leave empty to audit ALL fields on the model'
    )

    _model_unique = models.Constraint(
        'unique (model_id)',
        'An audit rule already exists for this model.',
    )

    @api.depends('model_id')
    def _compute_module(self):
        for rule in self:
            if rule.model_id:
                # Derive primary declaring module from ir.model.data
                data = self.env['ir.model.data'].search(
                    [('model', '=', 'ir.model'), ('res_id', '=', rule.model_id.id)],
                    order='id asc',
                    limit=1,
                )
                if data and data.module:
                    rule.module = data.module
                else:
                    rule.module = (rule.model_id.modules or 'base').split(',')[0].strip()
            else:
                rule.module = False

    def _compute_effective_delete_policy(self):
        cfg = self.env['audit.config'].sudo().get_config()
        default_policy = cfg.default_delete_policy or 'soft'
        mod_policies = {
            p.module_name: p.delete_policy
            for p in self.env['audit.delete.policy'].sudo().search([
                ('active', '=', True),
                ('delete_policy', '!=', 'inherit'),
            ])
            if p.module_name
        }
        for rule in self:
            if not cfg.deletion_policy_enabled:
                rule.effective_delete_policy = 'permanent'
            elif rule.active and rule.delete_policy and rule.delete_policy != 'inherit':
                rule.effective_delete_policy = rule.delete_policy
            elif rule.module and rule.module in mod_policies:
                rule.effective_delete_policy = mod_policies[rule.module]
            else:
                rule.effective_delete_policy = default_policy

    @api.model
    def get_rules(self):
        """Return a dict keyed by model name for fast runtime lookup."""
        rules = self.search([('active', '=', True)])
        return {r.model_name: r for r in rules}

    @api.model
    def is_audit_enabled(self):
        """Check if global audit trail tracking master switch is enabled."""
        enabled = self.env['ir.config_parameter'].sudo().get_param('audit_trail.enabled', 'True')
        return str(enabled).strip().lower() not in ('false', '0', 'off', 'no')

    @api.model
    def _sync_models_internal(self):
        """
        Internal helper to auto-discover and synchronize business models from ir.model into audit.rule.
        Excludes system internal framework models (ir.*, bus.*, audit.*, mail.notification) and transient wizards.
        """
        existing_model_ids = set(self.sudo().search([]).mapped('model_id.id'))
        
        domain = []
        if 'transient' in self.env['ir.model']._fields:
            domain.append(('transient', '=', False))

        all_models = self.env['ir.model'].sudo().search(domain)
        EXCLUDED_PREFIXES = ('ir.', 'bus.', 'audit.', 'rel.', 'mail.notification', 'mail.tracking')
        
        new_rules = []
        created_count = 0

        for m in all_models:
            if m.id in existing_model_ids:
                continue
            m_name = m.model or ''
            if any(m_name.startswith(p) for p in EXCLUDED_PREFIXES) and m_name not in AUDITED_AUDIT_MODELS:
                continue
            
            new_rules.append({
                'name': m.name or m_name,
                'model_id': m.id,
                'log_create': True,
                'log_write': True,
                'log_unlink': True,
                'active': True,
            })
            created_count += 1

        if new_rules:
            self.sudo().create(new_rules)
        return created_count

    @api.model
    def _ensure_config_audit_rules(self):
        """Ensure audit configuration models have audit rules created on install/upgrade."""
        existing_model_ids = set(self.sudo().with_context(active_test=False).search([]).mapped('model_id.id'))
        config_models = self.env['ir.model'].sudo().search([('model', 'in', list(AUDITED_AUDIT_MODELS))])
        to_create = []
        for m in config_models:
            if m.id in existing_model_ids:
                continue
            to_create.append({
                'name': m.name or m.model,
                'model_id': m.id,
                'log_create': True,
                'log_write': True,
                'log_unlink': True,
                'active': True,
            })
        if to_create:
            self.sudo().create(to_create)
        return len(to_create)

    @api.model
    def action_sync_models(self):
        """Action handler to sync models manually or via button."""
        created_count = self._sync_models_internal()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Model Synchronization Completed'),
                'message': _('Successfully synchronized models. Created %s new Audit Rule(s).') % created_count if created_count > 0 else _('All business models are already synchronized.'),
                'type': 'success' if created_count > 0 else 'info',
                'sticky': False,
            }
        }

    @api.model_create_multi
    def create(self, vals_list):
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