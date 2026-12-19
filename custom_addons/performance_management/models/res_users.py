# -*- coding: utf-8 -*-
from odoo import models, api
import logging

_logger = logging.getLogger(__name__)


class ResUsers(models.Model):
    _inherit = 'res.users'

    @api.model
    def _get_group_field_name(self):
        return 'group_ids' if 'group_ids' in self._fields else 'groups_id'

    @api.model
    def _get_performance_groups(self):
        return {
            'user': self.env.ref('performance_management.group_performance_user', raise_if_not_found=False),
            'manager': self.env.ref('performance_management.group_performance_manager', raise_if_not_found=False),
            'planning': self.env.ref('performance_management.group_performance_planning', raise_if_not_found=False),
            'hr': self.env.ref('performance_management.group_performance_hr', raise_if_not_found=False),
            'admin': self.env.ref('performance_management.group_performance_admin', raise_if_not_found=False),
        }

    @api.model
    def _sync_operating_unit_manager_groups(self, user_ids=None):
        """Ensure users managing an active Operating Unit hold at least Manager access."""
        groups = self._get_performance_groups()
        perf_mgr_group = groups.get('manager')
        if not perf_mgr_group:
            return
        elevated_group_ids = {
            g.id for g in (groups['manager'], groups['planning'], groups['hr'], groups['admin']) if g
        }
        ou_domain = [('active', '=', True), ('manager_id.user_id', '!=', False)]
        if user_ids is not None:
            if not user_ids:
                return
            ou_domain.append(('manager_id.user_id', 'in', list(user_ids)))

        managed_ous = self.env['operating.unit'].sudo().search(ou_domain)
        mgr_users = managed_ous.mapped('manager_id.user_id').filtered(lambda u: u and not u.share)
        if not mgr_users:
            return

        group_field = self._get_group_field_name()
        users_to_promote = mgr_users.filtered(
            lambda u: not (set(u[group_field].ids) & elevated_group_ids)
        )
        if users_to_promote:
            users_to_promote.sudo().write({group_field: [(4, perf_mgr_group.id)]})

    @api.model
    def _register_hook(self):
        """Ensure internal users have Employee/User role and Operating Unit managers have Manager role."""
        res = super()._register_hook()
        try:
            groups = self._get_performance_groups()
            perf_user_group = groups['user']
            perf_mgr_group = groups['manager']
            internal_group = self.env.ref('base.group_user', raise_if_not_found=False)

            if perf_user_group and internal_group:
                # 1. Backfill internal users who have no performance group yet
                all_perf_ids = tuple(g.id for g in groups.values() if g)
                self.env.cr.execute("""
                    INSERT INTO res_groups_users_rel (gid, uid)
                    SELECT %s, u.id
                    FROM res_users u
                    WHERE u.share = false
                      AND u.id IN (SELECT uid FROM res_groups_users_rel WHERE gid = %s)
                      AND u.id NOT IN (SELECT uid FROM res_groups_users_rel WHERE gid IN %s)
                    ON CONFLICT DO NOTHING;
                """, (perf_user_group.id, internal_group.id, all_perf_ids))

            if perf_mgr_group and internal_group:
                # 2. Promote active Operating Unit managers without an elevated performance role to Manager
                elevated_ids = tuple(
                    g.id for g in (groups['manager'], groups['planning'], groups['hr'], groups['admin']) if g
                )
                self.env.cr.execute("""
                    INSERT INTO res_groups_users_rel (gid, uid)
                    SELECT %s, u.id
                    FROM operating_unit ou
                    JOIN hr_employee emp ON emp.id = ou.manager_id
                    JOIN res_users u ON u.id = emp.user_id
                    WHERE ou.active = true
                      AND u.share = false
                      AND u.id IN (SELECT uid FROM res_groups_users_rel WHERE gid = %s)
                      AND u.id NOT IN (SELECT uid FROM res_groups_users_rel WHERE gid IN %s)
                    ON CONFLICT DO NOTHING;
                """, (perf_mgr_group.id, internal_group.id, elevated_ids))

            if perf_user_group or perf_mgr_group:
                self.env.registry.clear_cache('groups')
        except Exception as e:
            _logger.warning("Could not auto-assign performance groups in hook: %s", e)
        return res

    @api.model_create_multi
    def create(self, vals_list):
        """Assign Manager to Operating Unit managers or Employee/User by default for new internal users."""
        users = super().create(vals_list)
        try:
            groups = self._get_performance_groups()
            perf_user_group = groups['user']
            perf_group_ids = {g.id for g in groups.values() if g}
            group_field = self._get_group_field_name()

            self._sync_operating_unit_manager_groups(user_ids=users.ids)

            if perf_user_group:
                users_to_assign = users.filtered(
                    lambda u: not u.share and not (set(u[group_field].ids) & perf_group_ids)
                )
                if users_to_assign:
                    users_to_assign.sudo().write({group_field: [(4, perf_user_group.id)]})
        except Exception as e:
            _logger.warning("Could not auto-assign performance user group on create: %s", e)
        return users

    def write(self, vals):
        """Maintain Employee/User role for internal users when groups are updated unless another performance role is selected."""
        res = super().write(vals)
        group_field = self._get_group_field_name()
        if group_field in vals or 'groups_id' in vals:
            try:
                groups = self._get_performance_groups()
                perf_user_group = groups['user']
                perf_group_ids = {g.id for g in groups.values() if g}

                if perf_user_group:
                    users_to_assign = self.filtered(
                        lambda u: not u.share and not (set(u[group_field].ids) & perf_group_ids)
                    )
                    if users_to_assign:
                        users_to_assign.sudo().write({group_field: [(4, perf_user_group.id)]})
            except Exception as e:
                _logger.warning("Could not maintain performance user group on write: %s", e)
        return res

    def _action_reset_password(self, signup_type=False):
        """Safely intercept password reset / invitation email dispatch
        to prevent IndexError during user creation when mail auto-delete empties the recordset.
        """
        try:
            return super()._action_reset_password(signup_type=signup_type)
        except IndexError:
            _logger.info("Account onboarding/recovery notification handled for user IDs: %s", self.ids)
            return True
