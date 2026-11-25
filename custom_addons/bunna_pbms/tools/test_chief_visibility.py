# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, r"D:\projects\odoo19\source\odoo")
import odoo
from odoo import api
from odoo.modules.registry import Registry

def test_chief_visibility():
    config_file = r"D:\projects\odoo19\config\odoo.conf"
    odoo.tools.config.parse_config(["-c", config_file, "-d", "odoo_dev"])
    registry = Registry("odoo_dev")
    with registry.cursor() as cr:
        env = api.Environment(cr, odoo.SUPERUSER_ID, {})
        abel = env['res.users'].search([('login', '=', 'abel@gmail.com')], limit=1)
        plan706 = env['pbms.planning.category'].browse(706)
        line809 = env['pbms.plan.category.line'].browse(809)

        # Set plan 706 to chief_review
        plan706.sudo().with_context(bypass_plan_lock=True).write({'state': 'chief_review'})
        print(f"Plan 706 state is now: {plan706.state}")
        print(f"Line 809 state is now: {line809.plan_state}")

        abel_env = api.Environment(cr, abel.id, {})
        chief_plans = abel_env['pbms.planning.category'].search([('id', '=', 706)])
        print(f"Can abel see Plan 706 directly? {bool(chief_plans)}")
        
        all_abel_plans = abel_env['pbms.planning.category'].search([('cycle_id', '=', 19)])
        print(f"All cycle 19 plans abel can see: {[(p.id, p.category, p.state) for p in all_abel_plans]}")

        chief_lines = abel_env['pbms.plan.category.line'].search([('id', '=', 809)])
        print(f"Can abel see Line 809 directly? {bool(chief_lines)}")

        all_abel_lines = abel_env['pbms.plan.category.line'].search([('plan_id.cycle_id', '=', 19)])
        print(f"All cycle 19 lines abel can see: {[(l.id, l.line_type, l.plan_state) for l in all_abel_lines]}")

        # Check menu action for Human Resources / Workforce review
        act = env.ref('bunna_pbms.action_pbms_workforce_lines_review', raise_if_not_found=False)
        if act:
            print(f"Action action_pbms_workforce_lines_review domain: {act.domain}, context: {act.context}")
            # Evaluate domain as abel
            from odoo.tools.safe_eval import safe_eval
            ctx = safe_eval(act.context or '{}')
            eval_env = {'context': ctx, 'uid': abel.id}
            dom = safe_eval(act.domain or '[]', eval_env)
            filtered_lines = abel_env['pbms.plan.category.line'].search(dom)
            print(f"Lines visible to abel in Workforce review menu: {filtered_lines.ids}")

test_chief_visibility()
