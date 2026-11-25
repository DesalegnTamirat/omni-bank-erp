# -*- coding: utf-8 -*-
import logging
from odoo import models, api

_logger = logging.getLogger(__name__)


class ResUsers(models.Model):
    """Succession Management extension for res.users.

    Automatically maintains group_succession_line_manager membership
    so that active direct line managers (parent_id) and coaches (coach_id)
    have access to evaluate their subordinate candidates, while non-managers do not.
    """
    _inherit = 'res.users'

    @api.model
    def _sync_succession_manager_users(self):
        """Batch-synchronize membership of group_succession_line_manager.

        All active users whose linked employee is designated as parent_id (Manager)
        or coach_id (Coach) of at least one active employee are automatically granted
        the succession coach/manager role. Users without active subordinates/coachees
        have it removed.
        """
        group = self.env.ref('bunna_succession_management.group_succession_line_manager', raise_if_not_found=False)
        if not group:
            return

        try:
            self.env.cr.execute("""
                SELECT DISTINCT u.id
                FROM res_users u
                JOIN hr_employee m ON m.user_id = u.id
                JOIN hr_employee e ON (e.parent_id = m.id OR e.coach_id = m.id)
                WHERE e.active = true AND m.active = true AND u.active = true
            """)
            target_uids = {r[0] for r in self.env.cr.fetchall()}
            current_uids = set(group.sudo().user_ids.ids)

            to_add = target_uids - current_uids
            to_remove = current_uids - target_uids

            if to_add:
                group.sudo().write({'user_ids': [(4, uid) for uid in to_add]})
                _logger.info("Succession Auto-Manager: Added %s coach/manager users to succession role.", len(to_add))
            if to_remove:
                group.sudo().write({'user_ids': [(3, uid) for uid in to_remove]})
                _logger.info("Succession Auto-Manager: Removed %s users without active subordinates.", len(to_remove))
        except Exception as e:
            _logger.warning("Succession Auto-Manager sync encountered an error: %s", e)

    @api.model
    def _sync_single_user_succession_manager(self, user_id):
        """Quickly check and synchronize a single user upon login or profile update."""
        if not user_id:
            return
        group = self.env.ref('bunna_succession_management.group_succession_line_manager', raise_if_not_found=False)
        if not group:
            return

        try:
            self.env.cr.execute("""
                SELECT 1
                FROM hr_employee m
                JOIN hr_employee e ON (e.parent_id = m.id OR e.coach_id = m.id)
                WHERE m.user_id = %s AND e.active = true AND m.active = true
                LIMIT 1
            """, (user_id,))
            is_mgr_or_coach = bool(self.env.cr.fetchone())
            has_group = user_id in group.sudo().user_ids.ids

            if is_mgr_or_coach and not has_group:
                group.sudo().write({'user_ids': [(4, user_id)]})
                _logger.info("Succession Auto-Manager: User %s granted succession role on login.", user_id)
            elif not is_mgr_or_coach and has_group:
                group.sudo().write({'user_ids': [(3, user_id)]})
                _logger.info("Succession Auto-Manager: User %s removed from succession role on login.", user_id)
        except Exception as e:
            _logger.warning("Succession Auto-Manager single sync error for user %s: %s", user_id, e)

    def _login(self, credential, user_agent_env=None):
        """Ensure coach/manager role is up-to-date dynamically upon user login."""
        auth_info = super()._login(credential, user_agent_env=user_agent_env)
        try:
            uid = auth_info.get('uid') if isinstance(auth_info, dict) else auth_info
            if uid:
                self.sudo()._sync_single_user_succession_manager(uid)
        except Exception as e:
            _logger.warning("Succession Auto-Manager single sync error: %s", e)
        return auth_info

    def _register_hook(self):
        """Run group synchronization when registry is fully loaded."""
        super()._register_hook()
        try:
            self.env['res.users'].sudo()._sync_succession_manager_users()
        except Exception:
            pass
