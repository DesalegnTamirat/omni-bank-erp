# -*- coding: utf-8 -*-
from odoo import models


class IrUiMenu(models.Model):
    """Succession Management dynamic menu visibility security rules.

    Enforces bank confidentiality rules:
    1. Non-PPDD/SPMC/Admin users (such as Coaches/Line Managers) are restricted from
       administrative succession configuration, critical positions, and analytics.
    2. 'My Succession' on the employee navbar is restricted to employees whose
       grade meets or exceeds the bank's configured Minimum Grade Requiring Invitation.
    """
    _inherit = 'ir.ui.menu'

    def _load_menus_blacklist(self):
        res = super()._load_menus_blacklist()
        user = self.env.user
        if not user:
            return res

        is_ppdd_spmc_or_admin = (
            user._is_admin() or user._is_system() or
            user.has_group('bunna_succession_management.group_succession_ppdd') or
            user.has_group('bunna_succession_management.group_succession_ppdd_manager') or
            user.has_group('bunna_succession_management.group_succession_spmc') or
            user.has_group('bunna_succession_management.group_succession_admin')
        )

        # 1. Non-PPDD/SPMC/Admin users (such as Coaches/Line Managers): hide administrative succession menus
        if not is_ppdd_spmc_or_admin:
            admin_menu_xmlids = [
                'bunna_succession_management.menu_succession_critical_positions',
                'bunna_succession_management.menu_succession_nominate_accepted',
                'bunna_succession_management.menu_succession_position_assessment_plans',
                'bunna_succession_management.menu_succession_talent_pool',
                'bunna_succession_management.menu_succession_readiness_level_overview',
                'bunna_succession_management.menu_succession_9box',
                'bunna_succession_management.menu_succession_dashboard_root',
                'bunna_succession_management.menu_succession_development_root',
                'bunna_succession_management.menu_succession_development_plans',
                'bunna_succession_management.menu_succession_reporting_root',
                'bunna_succession_management.menu_succession_configuration_root',
            ]
            for xmlid in admin_menu_xmlids:
                menu_rec = self.env.ref(xmlid, raise_if_not_found=False)
                if menu_rec and menu_rec.id not in res:
                    res.append(menu_rec.id)

        # 2. Check 'My Succession' visibility based on Employee Grade vs Configured Minimum Grade
        if not is_ppdd_spmc_or_admin:
            emp = getattr(user, 'employee_id', False) or self.env['hr.employee'].sudo().search(
                [('user_id', '=', user.id)], limit=1)

            is_eligible = False
            if emp:
                # 1. If employee has received any succession invitation or nomination, they MUST see My Succession
                has_invitation = bool(self.env['succession.candidate.invitation'].sudo().search_count([
                    ('employee_id', '=', emp.id)
                ]) > 0)
                has_candidate = bool(self.env['succession.candidate'].sudo().search_count([
                    ('employee_id', '=', emp.id)
                ]) > 0)
                if has_invitation or has_candidate:
                    is_eligible = True
                else:
                    policy = self.env['succession.governance.policy'].sudo().get_policy()
                    # 2. Employee's assigned grade
                    emp_grade = emp.job_grade or emp.grade_id
                    emp_rank = policy._parse_grade_num(emp_grade) if emp_grade else 0

                    # 3. Configured threshold grade in Policy (e.g. VI, VIII, etc.)
                    min_grade = policy.invitation_min_grade_id
                    min_rank = policy._parse_grade_num(min_grade) if min_grade else 0

                    # 4. Only employees at or above the configured grade get the menu by default
                    if emp_rank > 0 and (min_rank == 0 or emp_rank >= min_rank):
                        is_eligible = True

            # If employee grade is below the configured threshold, hide the menu completely
            if not is_eligible:
                succ_root = self.env.ref('bunna_succession_management.menu_hr_employee_succession_root',
                                         raise_if_not_found=False)
                if succ_root and succ_root.id not in res:
                    res.append(succ_root.id)
                    for cm in self.sudo().search([('parent_id', '=', succ_root.id)]):
                        if cm.id not in res:
                            res.append(cm.id)
        return res
