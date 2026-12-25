# -*- coding: utf-8 -*-
from datetime import timedelta
import logging
import threading
import traceback

from odoo import models, fields, api, modules, _
from odoo.exceptions import AccessError

_logger = logging.getLogger(__name__)

# Thread-local tracker so clicking Odoo's built-in "Run Manually" on ir.cron
# is recorded with trigger_type='manual' and the actual triggering user.
_MANUAL_CRON_CTX = threading.local()


class AuditCronHistory(models.Model):
    """
    Execution History for Audit Scheduled Actions (both manual and scheduled runs).
    """
    _name = 'audit.cron.history'
    _description = 'Audit Cron Execution History'
    _order = 'start_time desc, id desc'

    name = fields.Char(string='Cron Job Name', required=True, readonly=True, index=True)
    cron_id = fields.Many2one('ir.cron', string='Scheduled Action', ondelete='set null', readonly=True, index=True)
    trigger_type = fields.Selection([
        ('scheduled', 'Scheduled'),
        ('manual', 'Manual'),
    ], string='Trigger Type', required=True, default='scheduled', readonly=True, index=True)
    user_id = fields.Many2one('res.users', string='Executed By', ondelete='set null', readonly=True, index=True)
    start_time = fields.Datetime(string='Start Time', required=True, readonly=True, index=True)
    end_time = fields.Datetime(string='End Time', readonly=True)
    duration_seconds = fields.Float(string='Duration (sec)', digits=(12, 3), readonly=True)
    records_processed = fields.Integer(string='Records Processed', default=0, readonly=True)
    status = fields.Selection([
        ('running', 'Running'),
        ('success', 'Success'),
        ('failed', 'Failed'),
    ], string='Status', required=True, default='running', readonly=True, index=True)
    summary = fields.Text(string='Summary', readonly=True)
    traceback = fields.Text(string='Traceback', readonly=True)

    @staticmethod
    def _format_window_label(window_mins):
        if window_mins % 1440 == 0 and window_mins >= 1440:
            days = window_mins // 1440
            return _('%s Day') % days if days == 1 else _('%s Days') % days
        if window_mins % 60 == 0 and window_mins >= 60:
            hours = window_mins // 60
            return _('%s Hour') % hours if hours == 1 else _('%s Hours') % hours
        return _('%s Min') % window_mins

    @staticmethod
    def _format_countdown_label(delta_sec):
        if delta_sec <= 0:
            return _('Due now'), 0
        if delta_sec < 60:
            return _('< 1 min'), 0
        mins = int(round(delta_sec / 60.0))
        if mins < 60:
            return _('in %s min') % mins, mins
        hours, rem_mins = divmod(mins, 60)
        if hours < 24:
            label = _('in %sh %sm') % (hours, rem_mins) if rem_mins else _('in %s hr') % hours
            return label, mins
        days, rem_hours = divmod(hours, 24)
        label = _('in %sd %sh') % (days, rem_hours) if rem_hours else _('in %s d') % days
        return label, mins

    @api.model
    def get_dashboard_cron_summary(self, upcoming_minutes=15):
        """Return currently running crons, crons due within `upcoming_minutes`, and active/failed counts."""
        History = self.sudo()
        Cron = self.env['ir.cron'].sudo()
        now = fields.Datetime.now()
        try:
            window_mins = max(min(int(upcoming_minutes or 15), 525600), 1)
        except (TypeError, ValueError):
            window_mins = 15
        horizon = now + timedelta(minutes=window_mins)

        active_cron_count = Cron.search_count([('active', '=', True)])
        inactive_cron_count = Cron.with_context(active_test=False).search_count([('active', '=', False)])

        failed_ir_crons = Cron.with_context(active_test=False).search([('failure_count', '>', 0)])
        failed_cron_ids = set(failed_ir_crons.ids)

        # Also count crons whose latest tracked audit.cron.history entry failed
        recent_tracked = History.search([('cron_id', '!=', False)], order='start_time desc, id desc', limit=200)
        seen_cids = set()
        for h in recent_tracked:
            if h.cron_id.id not in seen_cids:
                seen_cids.add(h.cron_id.id)
                if h.status == 'failed':
                    failed_cron_ids.add(h.cron_id.id)

        failed_history_count = History.search_count([('status', '=', 'failed')])

        running_rows = History.search([('status', '=', 'running')], order='start_time desc, id desc', limit=10)
        running_crons = []
        for r in running_rows:
            start_local = ''
            if r.start_time:
                start_local = fields.Datetime.context_timestamp(self.env.user, r.start_time).strftime('%Y-%m-%d %H:%M:%S')
            running_crons.append({
                'id': r.id,
                'name': r.name,
                'trigger_type': r.trigger_type,
                'cron_id': r.cron_id.id if r.cron_id else False,
                'start_time': start_local,
            })

        upcoming_all = Cron.search([
            ('active', '=', True),
            ('nextcall', '<=', horizon),
        ], order='nextcall asc, id asc')
        upcoming_rows = upcoming_all[:100]
        upcoming_count = len(upcoming_all)
        upcoming_crons = []
        for c in upcoming_rows:
            delta_sec = (c.nextcall - now).total_seconds() if c.nextcall else 0
            countdown_label, mins_until = self._format_countdown_label(delta_sec)
            next_local = ''
            if c.nextcall:
                next_local = fields.Datetime.context_timestamp(self.env.user, c.nextcall).strftime('%Y-%m-%d %H:%M:%S')
            upcoming_crons.append({
                'id': c.id,
                'name': c.name,
                'nextcall': next_local,
                'minutes_until': mins_until,
                'countdown_label': countdown_label,
                'interval_label': f"{c.interval_number} {c.interval_type}",
                'is_audit': bool(c.model_id and (c.model_id.model or '').startswith('audit.')),
                'failure_count': c.failure_count or 0,
            })

        return {
            'upcoming_minutes': window_mins,
            'upcoming_window_label': self._format_window_label(window_mins),
            'active_cron_count': active_cron_count,
            'inactive_cron_count': inactive_cron_count,
            'failed_cron_count': len(failed_cron_ids),
            'failed_cron_ids': sorted(failed_cron_ids),
            'failed_history_count': failed_history_count,
            'running_count': History.search_count([('status', '=', 'running')]),
            'running_crons': running_crons,
            'upcoming_count': upcoming_count,
            'upcoming_cron_ids': upcoming_all.ids,
            'upcoming_crons': upcoming_crons,
            'is_audit_manager': bool(self.env.user.has_group('audit_trail.group_audit_manager')),
        }

    @api.model
    def action_open_cron_jobs(self, domain=None, name=None, res_id=False):
        """Open Scheduled Cron Jobs filtered to an exact domain or single cron record."""
        if not self.env.user.has_group('audit_trail.group_audit_manager'):
            raise AccessError(_('Only Audit Managers can access Scheduled Cron Jobs.'))
        action = self.env['ir.actions.actions']._for_xml_id('audit_trail.action_audit_cron_jobs')
        if name:
            action['name'] = name
            action['display_name'] = name
        if res_id:
            form_view = self.env.ref('audit_trail.view_audit_ir_cron_form', raise_if_not_found=False)
            action['res_id'] = int(res_id)
            action['view_mode'] = 'form'
            action['views'] = [(form_view.id if form_view else False, 'form')]
        elif domain is not None:
            action['domain'] = domain
        return action

    @api.model
    def execute_tracked_job(self, job_name, callback, cron_id=False, trigger_type=None, user_id=False):
        """
        Execute `callback()` while recording an audit.cron.history entry.
        Persists failure rows with traceback even when exceptions occur.
        """
        manual_info = getattr(_MANUAL_CRON_CTX, 'info', None)
        if trigger_type is None:
            if manual_info and (not cron_id or manual_info.get('cron_id') == cron_id):
                trigger_type = 'manual'
                user_id = manual_info.get('user_id') or user_id
            else:
                trigger_type = 'scheduled'

        effective_user_id = user_id or (self.env.user.id if self.env.user else False)
        start_dt = fields.Datetime.now()

        in_test = bool(modules.module.current_test)
        history_vals = {
            'name': job_name,
            'cron_id': cron_id or False,
            'trigger_type': trigger_type,
            'user_id': effective_user_id,
            'start_time': start_dt,
            'status': 'running',
            'records_processed': 0,
        }

        if in_test:
            history = self.sudo().create(history_vals)
        else:
            # Persist the 'running' record immediately in an independent cursor
            with self.env.registry.cursor() as hist_cr:
                hist_env = api.Environment(hist_cr, self.env.uid, self.env.context)
                history = hist_env['audit.cron.history'].sudo().create(history_vals)
                hist_id = history.id
                hist_cr.commit()

        try:
            result = callback()
            end_dt = fields.Datetime.now()
            duration = max((end_dt - start_dt).total_seconds(), 0.0)
            if isinstance(result, dict):
                processed = int(result.get('records_processed', 0) or 0)
                summary = result.get('summary') or ''
            elif isinstance(result, int):
                processed = result
                summary = _('Processed %s record(s).') % processed
            else:
                processed = 0
                summary = _('Completed successfully.')

            update_vals = {
                'end_time': end_dt,
                'duration_seconds': duration,
                'records_processed': processed,
                'status': 'success',
                'summary': summary,
            }
            if in_test:
                history.sudo().write(update_vals)
            else:
                with self.env.registry.cursor() as hist_cr:
                    hist_env = api.Environment(hist_cr, self.env.uid, self.env.context)
                    hist_env['audit.cron.history'].sudo().browse(hist_id).write(update_vals)
                    hist_cr.commit()

            return result
        except Exception as exc:
            end_dt = fields.Datetime.now()
            duration = max((end_dt - start_dt).total_seconds(), 0.0)
            tb = traceback.format_exc()
            fail_vals = {
                'end_time': end_dt,
                'duration_seconds': duration,
                'status': 'failed',
                'summary': str(exc),
                'traceback': tb,
            }
            if in_test:
                # Re-create or update in test mode (avoid rollback wiping history if caller catches)
                history.sudo().write(fail_vals)
            else:
                with self.env.registry.cursor() as hist_cr:
                    hist_env = api.Environment(hist_cr, self.env.uid, self.env.context)
                    hist_env['audit.cron.history'].sudo().browse(hist_id).write(fail_vals)
                    hist_cr.commit()
            raise


class IrCron(models.Model):
    _inherit = 'ir.cron'

    audit_history_ids = fields.One2many(
        'audit.cron.history',
        'cron_id',
        string='Execution History',
    )
    audit_history_count = fields.Integer(
        string='Runs Logged',
        compute='_compute_audit_cron_stats',
    )
    audit_last_status = fields.Selection([
        ('running', 'Running'),
        ('success', 'Success'),
        ('failed', 'Failed'),
    ], string='Last Status', compute='_compute_audit_cron_stats')
    audit_last_trigger = fields.Selection([
        ('scheduled', 'Scheduled'),
        ('manual', 'Manual'),
    ], string='Last Trigger', compute='_compute_audit_cron_stats')

    def _compute_audit_cron_stats(self):
        History = self.env['audit.cron.history'].sudo()
        for cron in self:
            latest = History.search([('cron_id', '=', cron.id)], order='start_time desc, id desc', limit=1)
            cron.audit_history_count = History.search_count([('cron_id', '=', cron.id)])
            cron.audit_last_status = latest.status if latest else False
            cron.audit_last_trigger = latest.trigger_type if latest else False

    def action_view_cron_history(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Execution History — %s') % self.name,
            'res_model': 'audit.cron.history',
            'view_mode': 'list,form',
            'domain': [('cron_id', '=', self.id)],
            'target': 'current',
        }

    def action_toggle_cron_active(self):
        for cron in self:
            cron.sudo().write({'active': not cron.active})
        return True

    def method_direct_trigger(self):
        """Track manual execution of audit_trail scheduled actions."""
        is_audit = any(
            (c.model_id.model or '').startswith('audit.')
            for c in self
        )
        if not is_audit:
            return super().method_direct_trigger()

        prev = getattr(_MANUAL_CRON_CTX, 'info', None)
        _MANUAL_CRON_CTX.info = {
            'cron_id': self.id if len(self) == 1 else False,
            'user_id': self.env.user.id,
        }
        try:
            return super().method_direct_trigger()
        finally:
            _MANUAL_CRON_CTX.info = prev

    def action_run_audit_cron_manually(self):
        """Convenience button for the Scheduled Jobs view (tracks both audit and overall crons)."""
        self.ensure_one()
        is_audit = bool(self.model_id.model and self.model_id.model.startswith('audit.'))
        if is_audit:
            res = self.method_direct_trigger()
        else:
            def _run_any_cron():
                out = self.method_direct_trigger()
                if isinstance(out, dict) and out.get('tag') == 'display_exception':
                    msg = (out.get('params') or {}).get('message') or _('Cron execution reported an error.')
                    raise RuntimeError(msg)
                return {'records_processed': 1, 'summary': _('Manual execution completed for "%s".') % self.name}

            res = self.env['audit.cron.history'].execute_tracked_job(
                job_name=self.name,
                callback=_run_any_cron,
                cron_id=self.id,
                trigger_type='manual',
                user_id=self.env.user.id,
            )
            res = True

        if isinstance(res, dict) and res.get('type'):
            return res
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Scheduled Job Executed'),
                'message': _('Job "%s" was triggered manually. Check Cron Execution History for details.') % self.name,
                'type': 'success',
                'sticky': False,
            },
        }
