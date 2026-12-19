# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import UserError


def invalidate_archived_cache(env):
    """Clear RAM cache of centrally archived record IDs across workers."""
    registry = getattr(env, 'registry', None)
    if not registry:
        return
    if hasattr(registry, '_audit_archived_ids'):
        try:
            delattr(registry, '_audit_archived_ids')
        except Exception:
            pass
    try:
        registry.clear_cache()
    except Exception:
        pass


class AuditArchivedRecord(models.Model):
    """
    Centralized Archive Registry for models without a native 'active' / 'is_active'
    or archive/cancel 'state' field.
    When a non-exempt module/model deletes a record, it is archived here and
    automatically hidden from active queries instead of raising a policy error.
    """
    _name = 'audit.archived.record'
    _description = 'Archived Record (Soft-Deleted)'
    _order = 'archived_date desc, id desc'
    _rec_name = 'res_name'

    model_id = fields.Many2one('ir.model', string='Model', ondelete='cascade', index=True)
    model_name = fields.Char(string='Technical Model', required=True, index=True)
    model_description = fields.Char(string='Model Label')
    module = fields.Char(string='Module', index=True)
    res_id = fields.Integer(string='Record ID', required=True, index=True)
    res_name = fields.Char(string='Record Name', required=True)
    archived_by_id = fields.Many2one('res.users', string='Archived By', default=lambda self: self.env.user, ondelete='set null')
    archived_date = fields.Datetime(string='Archived On', default=fields.Datetime.now, required=True)
    restored_by_id = fields.Many2one('res.users', string='Restored By', ondelete='set null')
    restored_date = fields.Datetime(string='Restored On')
    active = fields.Boolean(string='Currently Archived', default=True, index=True)

    _model_res_uniq = models.Constraint(
        'unique (model_name, res_id)',
        'Only one archive entry can exist per model and record ID.',
    )

    @api.model
    def archive_records(self, records, module_name='base'):
        """Mark records from a model without native archive support as archived."""
        if not records:
            return self.browse()
        model_name = records._name
        ir = self.env['ir.model'].sudo().search([('model', '=', model_name)], limit=1)
        model_desc = ir.name if ir else (records._description or model_name)
        existing = {
            rec.res_id: rec
            for rec in self.sudo().with_context(active_test=False).search([
                ('model_name', '=', model_name),
                ('res_id', 'in', records.ids),
            ])
        }
        now = fields.Datetime.now()
        to_create = []
        archived = self.browse()
        for r in records:
            rname = r.display_name if hasattr(r, 'display_name') else str(r.id)
            if rname == f'{model_name},{r.id}':
                rname = getattr(r, 'title', None) or getattr(r, 'name', None) or rname
            if r.id in existing:
                rec = existing[r.id]
                rec.sudo().write({
                    'active': True,
                    'res_name': rname,
                    'module': module_name or rec.module,
                    'archived_by_id': self.env.user.id,
                    'archived_date': now,
                    'restored_by_id': False,
                    'restored_date': False,
                })
                archived |= rec
            else:
                to_create.append({
                    'model_id': ir.id if ir else False,
                    'model_name': model_name,
                    'model_description': model_desc,
                    'module': module_name or 'base',
                    'res_id': r.id,
                    'res_name': rname,
                    'archived_by_id': self.env.user.id,
                    'archived_date': now,
                    'active': True,
                })
        if to_create:
            archived |= self.sudo().create(to_create)
        self.flush_model(['model_name', 'res_id', 'active'])
        invalidate_archived_cache(self.env)
        return archived

    def action_restore(self):
        """Restore archived records so they become visible in their original module again."""
        now = fields.Datetime.now()
        for rec in self:
            rec.sudo().write({
                'active': False,
                'restored_by_id': self.env.user.id,
                'restored_date': now,
            })
            if rec.model_name in self.env:
                target = self.env[rec.model_name].sudo().with_context(
                    active_test=False, include_audit_archived=True
                ).browse(rec.res_id)
                if target.exists() and hasattr(target, 'message_post'):
                    try:
                        target.message_post(
                            body=_("Record restored from Audit Archive by %s.") % self.env.user.name,
                            message_type='notification',
                        )
                    except Exception:
                        pass
            self.env['audit.log'].sudo_create_log([{
                'module': rec.module or 'base',
                'model_id': rec.model_id.id if rec.model_id else False,
                'model_name': rec.model_name,
                'model_description': rec.model_description or rec.model_name,
                'res_id': rec.res_id,
                'res_name': rec.res_name,
                'operation': 'write',
                'field_name': False,
                'field_description': 'Archive Status',
                'field_type': 'boolean',
                'old_value': 'Archived (Soft-Deleted)',
                'new_value': 'Restored (Active)',
                'user_id': self.env.user.id,
                'user_name': self.env.user.name,
                'user_login': self.env.user.login,
            }])
        self.flush_model(['model_name', 'res_id', 'active'])
        invalidate_archived_cache(self.env)
        return True

    def action_open_record(self):
        """Open the archived source record in read/form view."""
        self.ensure_one()
        if self.model_name not in self.env:
            raise UserError(_("Model '%s' is not available.") % self.model_name)
        rec = self.env[self.model_name].with_context(
            active_test=False, include_audit_archived=True
        ).browse(self.res_id)
        if not rec.exists():
            raise UserError(_("The source record no longer exists in the database."))
        return {
            'type': 'ir.actions.act_window',
            'name': self.res_name,
            'res_model': self.model_name,
            'res_id': self.res_id,
            'view_mode': 'form',
            'target': 'current',
            'context': {'active_test': False, 'include_audit_archived': True},
        }

    def action_permanent_delete(self):
        """Permanently delete the archived source record from the database (Audit Managers only)."""
        if not self.env.user.has_group('audit_trail.group_audit_manager'):
            raise UserError(_("Only Audit Managers can permanently purge archived records."))
        for rec in self:
            if rec.model_name in self.env:
                target = self.env[rec.model_name].sudo().with_context(
                    active_test=False, include_audit_archived=True, hard_delete=True
                ).browse(rec.res_id)
                if target.exists():
                    target.unlink()
            self.env['audit.log'].sudo_create_log([{
                'module': rec.module or 'base',
                'model_id': rec.model_id.id if rec.model_id else False,
                'model_name': rec.model_name,
                'model_description': rec.model_description or rec.model_name,
                'res_id': rec.res_id,
                'res_name': rec.res_name,
                'operation': 'unlink',
                'old_value': 'Archived (Audit Registry)',
                'new_value': 'Record Permanently Purged',
                'user_id': self.env.user.id,
                'user_name': self.env.user.name,
                'user_login': self.env.user.login,
            }])
        self.sudo().unlink()
        self.flush_model(['model_name', 'res_id', 'active'])
        invalidate_archived_cache(self.env)
        return True
