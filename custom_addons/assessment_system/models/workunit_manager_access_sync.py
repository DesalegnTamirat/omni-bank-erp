# -*- coding: utf-8 -*-

from odoo import api, models


class OperatingUnit(models.Model):
    _inherit = "operating.unit"

    @api.model
    def _sync_assessment_workunit_manager_access(self, revoke_users=None):
        """Automatically grant `group_assessment_workunit_manager` to active users
        whose employee is assigned as `manager_id` on an active Operating Unit,
        and optionally revoke direct membership from `revoke_users` who no longer
        manage any active Operating Unit."""
        group = self.env.ref(
            "assessment_system.group_assessment_workunit_manager",
            raise_if_not_found=False,
        )
        if not group:
            return

        active_units = self.sudo().search([
            ("active", "=", True),
            ("manager_id", "!=", False),
            ("manager_id.active", "=", True),
            ("manager_id.user_id", "!=", False),
            ("manager_id.user_id.active", "=", True),
        ])
        manager_users = active_units.mapped("manager_id.user_id").filtered(lambda u: u.active)
        manager_user_ids = set(manager_users.ids)

        commands = []
        for user in manager_users:
            if not user.has_group("assessment_system.group_assessment_workunit_manager"):
                commands.append((4, user.id))

        if revoke_users:
            direct_user_ids = set(group.sudo().user_ids.ids)
            for user in revoke_users:
                if (
                    user.id not in manager_user_ids
                    and user.id in direct_user_ids
                    and user.id not in (1, 2)
                ):
                    commands.append((3, user.id))

        if commands:
            group.sudo().write({"user_ids": commands})

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        if any(rec.active and rec.manager_id for rec in records):
            self._sync_assessment_workunit_manager_access()
        return records

    def write(self, vals):
        track_change = "manager_id" in vals or "active" in vals
        old_mgr_users = self.env["res.users"]
        if track_change:
            old_mgr_users = self.sudo().mapped("manager_id.user_id")
        res = super().write(vals)
        if track_change and not self.env.context.get("_in_ou_hierarchy_sync"):
            self._sync_assessment_workunit_manager_access(revoke_users=old_mgr_users)
        return res

    def action_sync_employees_to_manager(self):
        res = super().action_sync_employees_to_manager()
        self._sync_assessment_workunit_manager_access()
        return res


class HrEmployee(models.Model):
    _inherit = "hr.employee"

    def write(self, vals):
        track_change = "user_id" in vals or "active" in vals
        old_users = self.env["res.users"]
        managed_emp_ids = set()
        if track_change:
            managed_units = self.env["operating.unit"].sudo().search([
                ("manager_id", "in", self.ids),
            ])
            managed_emp_ids = set(managed_units.mapped("manager_id").ids)
            old_users = self.sudo().filtered(lambda e: e.id in managed_emp_ids).mapped("user_id")

        res = super().write(vals)
        if track_change and managed_emp_ids:
            self.env["operating.unit"]._sync_assessment_workunit_manager_access(
                revoke_users=old_users
            )
        return res


class ResUsers(models.Model):
    _inherit = "res.users"

    def write(self, vals):
        res = super().write(vals)
        if vals.get("active"):
            managed = self.env["operating.unit"].sudo().search_count([
                ("active", "=", True),
                ("manager_id.user_id", "in", self.ids),
            ])
            if managed:
                self.env["operating.unit"]._sync_assessment_workunit_manager_access()
        return res
