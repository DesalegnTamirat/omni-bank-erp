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
                'bunna_succession_management.menu_succession_reporting_root',
                'bunna_succession_management.menu_succession_configuration_root',
            ]
            for xmlid in admin_menu_xmlids:
                menu_rec = self.env.ref(xmlid, raise_if_not_found=False)
                if menu_rec and menu_rec.id not in res:
                    res.append(menu_rec.id)

        # 2. Check 'My Succession' eligibility on employee master navbar
        if not is_ppdd_spmc_or_admin:
            emp = getattr(user, 'employee_id', False)
            if not emp:
                emp = self.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)

            is_eligible = False
            if emp:
                # A. Any employee who has received invitations or nominations MUST see the menu
                has_invitations = bool(self.env['succession.candidate.invitation'].sudo().search_count([
                    ('employee_id', '=', emp.id)
                ]))
                if has_invitations:
                    is_eligible = True
                else:
                    # B. Check if employee matches the Eligible Grades and Eligible Positions
                    # configured on any approved Critical Position (hr.job)
                    emp_grade = emp.job_grade or getattr(emp, 'grade_id', False)
                    emp_job = emp.job_id
                    approved_cps = self.env['succession.critical.position'].sudo().search([('state', '=', 'approved')])
                    for cp in approved_cps:
                        job = cp.job_id
                        if not job:
                            continue
                        grade_match = True
                        if hasattr(job, 'grade_recruitment_id') and job.grade_recruitment_id:
                            allowed_grade_recs = job.grade_recruitment_id.filtered(lambda g: g.status and g.job_grade).mapped('job_grade')
                            if allowed_grade_recs:
                                if emp_grade and emp_grade.id in allowed_grade_recs.ids:
                                    # 1. Exact same grade match as in recruitment configuration
                                    grade_match = True
                                else:
                                    # 2. Also eligible if employee holds a grade above or equal to required grade
                                    policy = self.env['succession.governance.policy'].sudo().get_policy()
                                    if policy and emp_grade:
                                        emp_rank = policy._parse_grade_num(emp_grade)
                                        allowed_ranks = [policy._parse_grade_num(g) for g in allowed_grade_recs if policy._parse_grade_num(g) > 0]
                                        min_allowed_rank = min(allowed_ranks) if allowed_ranks else 0
                                        target_req_grade = getattr(job, 'required_grade_id', False) or getattr(job, 'grade', False) or cp.required_grade_id
                                        target_req_rank = policy._parse_grade_num(target_req_grade) if target_req_grade else 0
                                        effective_min_rank = min_allowed_rank or target_req_rank
                                        grade_match = bool(emp_rank > 0 and effective_min_rank > 0 and emp_rank >= effective_min_rank)
                                    else:
                                        grade_match = False
                        pos_match = True
                        if hasattr(job, 'position_id') and job.position_id:
                            allowed_positions = job.position_id.filtered(lambda p: p.status and p.position).mapped('position.id')
                            if allowed_positions:
                                pos_match = bool(emp_job and emp_job.id in allowed_positions)
                        if grade_match and pos_match:
                            is_eligible = True
                            break

                    # C. Governance policy fallback (minimum grade or director level)
                    if not is_eligible:
                        policy = self.env['succession.governance.policy'].sudo().get_policy()
                        if policy and policy.is_invitation_required(emp):
                            is_eligible = True

            if not is_eligible:
                succ_root = self.env.ref('bunna_succession_management.menu_hr_employee_succession_root', raise_if_not_found=False)
                if succ_root:
                    if succ_root.id not in res:
                        res.append(succ_root.id)
                    child_menus = self.sudo().search([('parent_id', '=', succ_root.id)])
                    for cm in child_menus:
                        if cm.id not in res:
                            res.append(cm.id)

        return res
