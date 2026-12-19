# -*- coding: utf-8 -*-
from datetime import timedelta
import logging

from odoo import models, fields, api, modules, _
from odoo.exceptions import ValidationError

from .audit_log import EVENT_TYPE_SELECTION, OPERATION_SELECTION

_logger = logging.getLogger(__name__)


class AuditLogArchive(models.Model):
    """
    Immutable Audit Log Archive (Audit History).
    Stores expired audit.log records migrated by manual retention or daily cron.
    """
    _name = 'audit.log.archive'
    _description = 'Archived Audit Log History'
    _order = 'event_date desc, id desc'
    _rec_name = 'display_name_computed'

    # ── Retention / Archive Metadata ──────────────────────────────────────
    original_log_id = fields.Integer(string='Original Log ID', required=True, index=True, readonly=True)
    transaction_id = fields.Char(string='Transaction ID', index=True, readonly=True)
    batch_ref = fields.Char(string='Batch Ref', index=True, readonly=True)
    archived_date = fields.Datetime(
        string='Archived On',
        default=fields.Datetime.now,
        required=True,
        readonly=True,
        index=True,
    )
    archived_by = fields.Many2one(
        'res.users',
        string='Archived By',
        ondelete='set null',
        readonly=True,
        index=True,
    )

    # ── Mirrored Audit Log Fields ─────────────────────────────────────────
    event_date = fields.Datetime(string='Event Date & Time', required=True, readonly=True, index=True)
    event_type = fields.Selection(
        EVENT_TYPE_SELECTION,
        string='Event Type',
        default='data_change',
        required=True,
        readonly=True,
        index=True,
    )
    module = fields.Char(string='Module', index=True, readonly=True)
    model_id = fields.Many2one('ir.model', string='Model', ondelete='set null', index=True, readonly=True)
    model_name = fields.Char(string='Model (Technical)', index=True, readonly=True)
    model_description = fields.Char(string='Model Label', readonly=True)
    res_id = fields.Integer(string='Record ID', index=True, readonly=True)
    res_name = fields.Char(string='Record Name', readonly=True)
    operation = fields.Selection(OPERATION_SELECTION, string='Operation', required=True, index=True, readonly=True)

    field_id = fields.Many2one('ir.model.fields', string='Field', ondelete='set null', readonly=True)
    field_name = fields.Char(string='Field (Technical)', readonly=True)
    field_description = fields.Char(string='Field Label', readonly=True)
    field_type = fields.Char(string='Field Type', readonly=True)
    old_value = fields.Text(string='Old Value', readonly=True)
    new_value = fields.Text(string='New Value', readonly=True)

    version_before = fields.Char(string='Version Before', readonly=True)
    version_after = fields.Char(string='Version After', readonly=True)
    state_before = fields.Char(string='State Before', readonly=True)
    state_after = fields.Char(string='State After', readonly=True)

    user_id = fields.Many2one('res.users', string='User', ondelete='set null', index=True, readonly=True)
    user_name = fields.Char(string='User Name', readonly=True)
    user_login = fields.Char(string='User Login', readonly=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', ondelete='set null', index=True, readonly=True)
    employee_name = fields.Char(string='Employee Name', readonly=True)
    ip_address = fields.Char(string='IP Address', readonly=True)

    display_name_computed = fields.Char(
        string='Audit Display Name',
        compute='_compute_display_name_field',
        store=False,
    )

    @api.depends('operation', 'model_description', 'model_name', 'res_name', 'batch_ref')
    def _compute_display_name_field(self):
        for rec in self:
            parts = [(rec.operation or 'event').upper(), rec.model_description or rec.model_name or 'System']
            if rec.res_name:
                parts.append(f'"{rec.res_name}"')
            if rec.batch_ref:
                parts.append(f'[{rec.batch_ref}]')
            rec.display_name_computed = ' / '.join(parts)

    def write(self, vals):
        raise ValidationError(_('Archived audit logs are immutable and cannot be modified.'))

    def unlink(self):
        raise ValidationError(_('Archived audit logs are immutable and cannot be deleted.'))

    @api.model
    def _get_retention_days(self):
        raw = self.env['ir.config_parameter'].sudo().get_param('audit.retention_days', '365')
        try:
            days = int(raw)
        except (TypeError, ValueError):
            days = 365
        return max(days, 1)

    @api.model
    def _archive_expired_logs_core(self, retention_days=None, batch_size=1000, include_unexpired=False, max_batches=None):
        days = int(retention_days) if retention_days is not None else self._get_retention_days()
        if not include_unexpired and days < 1:
            raise ValidationError(_('Audit retention days must be at least 1.'))

        batch_size = max(int(batch_size or 1000), 1)
        now = fields.Datetime.now()
        cutoff = now - timedelta(days=days)
        batch_ref = f"RET-{now.strftime('%Y%m%d%H%M%S')}"
        archived_by_id = self.env.user.id if self.env.user else False

        AuditLog = self.env['audit.log'].sudo()
        domain = [] if include_unexpired else [('create_date', '<', cutoff)]
        total_migrated = 0
        batches_run = 0

        while True:
            if max_batches is not None and batches_run >= int(max_batches):
                break
            expired = AuditLog.search(
                domain,
                order='id asc',
                limit=batch_size,
            )
            if not expired:
                break

            vals_list = []
            for log in expired:
                vals_list.append({
                    'original_log_id': log.id,
                    'transaction_id': log.transaction_id,
                    'batch_ref': batch_ref,
                    'archived_date': now,
                    'archived_by': archived_by_id,
                    'event_date': log.create_date or now,
                    'event_type': log.event_type or 'data_change',
                    'module': log.module,
                    'model_id': log.model_id.id if log.model_id else False,
                    'model_name': log.model_name,
                    'model_description': log.model_description,
                    'res_id': log.res_id,
                    'res_name': log.res_name,
                    'operation': log.operation,
                    'field_id': log.field_id.id if log.field_id else False,
                    'field_name': log.field_name,
                    'field_description': log.field_description,
                    'field_type': log.field_type,
                    'old_value': log.old_value,
                    'new_value': log.new_value,
                    'version_before': log.version_before,
                    'version_after': log.version_after,
                    'state_before': log.state_before,
                    'state_after': log.state_after,
                    'user_id': log.user_id.id if log.user_id else False,
                    'user_name': log.user_name,
                    'user_login': log.user_login,
                    'employee_id': log.employee_id.id if log.employee_id else False,
                    'employee_name': log.employee_name,
                    'ip_address': log.ip_address,
                })

            super(AuditLogArchive, self.sudo()).create(vals_list)
            expired.sudo().unlink()
            total_migrated += len(vals_list)
            batches_run += 1
            if not modules.module.current_test:
                self.env.cr.commit()

        if total_migrated > 0:
            AuditLog.sudo_create_log([{
                'event_type': 'retention_archive',
                'module': 'audit_trail',
                'model_name': 'audit.log.archive',
                'model_description': 'Audit History Archive',
                'res_id': 0,
                'res_name': batch_ref,
                'operation': 'archive',
                'field_name': 'retention_days',
                'field_description': 'Retention Policy',
                'old_value': 'Immediate Archive (All Active Logs)' if include_unexpired else f'Retention > {days} day(s)',
                'new_value': f'Archived {total_migrated} audit log(s) into {batch_ref}',
                'user_id': archived_by_id,
                'user_name': self.env.user.name if self.env.user else 'System',
                'user_login': self.env.user.login if self.env.user else 'system',
            }])

        summary = (
            _('Archived %s active audit log(s) immediately (before expiry) [Batch: %s].') % (total_migrated, batch_ref)
            if include_unexpired
            else _('Archived %s expired audit log(s) older than %s day(s) [Batch: %s].') % (total_migrated, days, batch_ref)
        )
        return {
            'records_processed': total_migrated,
            'batch_ref': batch_ref,
            'retention_days': days,
            'summary': summary,
        }

    @api.model
    def archive_expired_logs(self, retention_days=None, batch_size=1000, trigger_type=None, include_unexpired=False):
        """
        Archive expired (or all active when include_unexpired=True) audit.log records in batches
        and record execution in audit.cron.history.
        """
        cron_rec = self.env.ref('audit_trail.ir_cron_audit_log_retention', raise_if_not_found=False)

        def _job():
            return self._archive_expired_logs_core(
                retention_days=retention_days,
                batch_size=batch_size,
                include_unexpired=include_unexpired,
            )

        job_title = (
            'Audit Log Immediate Archive (All Active Logs)'
            if include_unexpired
            else (cron_rec.name if cron_rec else 'Audit Log Retention Archival')
        )
        return self.env['audit.cron.history'].execute_tracked_job(
            job_name=job_title,
            callback=_job,
            cron_id=cron_rec.id if cron_rec else False,
            trigger_type=trigger_type,
            user_id=self.env.user.id if self.env.user else False,
        )

    @api.model
    def archive_all_logs_now(self, batch_size=1000, trigger_type='manual'):
        return self.archive_expired_logs(
            retention_days=0,
            batch_size=batch_size,
            trigger_type=trigger_type,
            include_unexpired=True,
        )

    @api.model
    def _cron_archive_expired_logs(self):
        return self.archive_expired_logs()
