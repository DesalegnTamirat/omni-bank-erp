# -*- coding: utf-8 -*-
from odoo import models, api


class HrEmployee(models.Model):
    """Succession Management extension for hr.employee.

    Monitors organizational hierarchy changes (reporting lines, user assignments)
    to trigger synchronization of the line manager succession role.
    """
    _inherit = 'hr.employee'

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        if any('parent_id' in v or 'user_id' in v for v in vals_list):
            self.env['res.users'].sudo()._sync_succession_manager_users()
        return records

    def write(self, vals):
        res = super().write(vals)
        if any(f in vals for f in ('parent_id', 'user_id', 'active', 'job_grade', 'grade_id', 'job_id')):
            self.env['res.users'].sudo()._sync_succession_manager_users()
        if not self.env.context.get('skip_pool_sync'):
            pool_trigger_fields = {
                'resignation_status', 'active', 'departure_date', 'departure_reason_id',
                'is_demoted', 'is_ineligible_for_promotion_transfer', 'demotion_count',
                'job_id', 'job_position', 'job_grade', 'grade_id',
            }
            if pool_trigger_fields.intersection(vals.keys()):
                if 'succession.candidate' in self.env:
                    try:
                        self.env['succession.candidate'].with_context(skip_pool_sync=True).sudo()._sync_talent_pool_status_changes()
                    except Exception:
                        pass
                if 'succession.candidate.invitation' in self.env:
                    try:
                        self.env['succession.candidate.invitation'].sudo()._cancel_for_inactive_employees(self)
                    except Exception:
                        pass
        return res

    def unlink(self):
        res = super().unlink()
        self.env['res.users'].sudo()._sync_succession_manager_users()
        return res


class HrJobHistorySuccessionHook(models.Model):
    """Trigger immediate succession pool sync when promotions or demotions are logged in Job History."""
    _inherit = 'hr.job.history'

    @staticmethod
    def _has_promotion_or_demotion(vals):
        return (
            vals.get('reason_for_movement') == 'promotion'
            or vals.get('reason_for_change') in ('promotion', 'demotion')
        )

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        if not self.env.context.get('skip_pool_sync') and 'succession.candidate' in self.env:
            if any(self._has_promotion_or_demotion(v) for v in vals_list):
                try:
                    self.env['succession.candidate'].with_context(skip_pool_sync=True).sudo()._sync_talent_pool_status_changes()
                except Exception:
                    pass
        return records

    def write(self, vals):
        res = super().write(vals)
        if not self.env.context.get('skip_pool_sync') and 'succession.candidate' in self.env:
            if any(f in vals for f in ('reason_for_movement', 'reason_for_change', 'to_job_id', 'to_grade_id')):
                if any(
                    r.reason_for_movement == 'promotion' or r.reason_for_change in ('promotion', 'demotion')
                    for r in self.sudo()
                ):
                    try:
                        self.env['succession.candidate'].with_context(skip_pool_sync=True).sudo()._sync_talent_pool_status_changes()
                    except Exception:
                        pass
        return res
