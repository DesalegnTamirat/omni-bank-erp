# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, r"D:\projects\odoo19\source\odoo")
import odoo
from odoo import api
from odoo.modules.registry import Registry

def set_proper_states():
    config_file = r"D:\projects\odoo19\config\odoo.conf"
    odoo.tools.config.parse_config(["-c", config_file, "-d", "odoo_dev"])
    registry = Registry("odoo_dev")
    with registry.cursor() as cr:
        env = api.Environment(cr, odoo.SUPERUSER_ID, {})
        
        # Plan 702 (Customer Base): approved
        p702 = env['pbms.planning.category'].browse(702)
        p702.with_context(bypass_plan_lock=True).write({'state': 'approved'})
        
        # Plan 705 (General Expense): district_approved
        p705 = env['pbms.planning.category'].browse(705)
        p705.with_context(bypass_plan_lock=True).write({'state': 'district_approved'})
        
        # Plan 706 (Workforce): chief_review
        p706 = env['pbms.planning.category'].browse(706)
        p706.with_context(bypass_plan_lock=True).write({'state': 'chief_review', 'district_reviewer_id': 10})
        
        # Plan 707 (Fixed Asset): district_approved
        p707 = env['pbms.planning.category'].browse(707)
        p707.with_context(bypass_plan_lock=True).write({'state': 'district_approved'})

        cr.commit()

        print("=== PROPER STATES COMMITTED ===")
        for login in ['geawbb95@gmail.com', 'abebe@gmail.com', 'abel@gmail.com', 'aster@gmail.com']:
            u = env['res.users'].search([('login', '=', login)], limit=1)
            dash = env['pbms.dashboard'].with_user(u).get_dashboard_data(19)
            print(f"User: {u.login} ({u.name})")
            print(f"  Pipeline Totals: {dash['pipeline_totals']}")
            print(f"  Submissions:")
            for s in dash['submission']:
                if s['counts']:
                    print(f"    {s['model']} ({s['label']}): {s['counts']}")
            print("-" * 50)

set_proper_states()
