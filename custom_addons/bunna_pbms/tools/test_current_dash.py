# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, r"D:\projects\odoo19\source\odoo")
import odoo
from odoo import api
from odoo.modules.registry import Registry

def test_current_dash():
    config_file = r"D:\projects\odoo19\config\odoo.conf"
    odoo.tools.config.parse_config(["-c", config_file, "-d", "odoo_dev"])
    registry = Registry("odoo_dev")
    with registry.cursor() as cr:
        env = api.Environment(cr, odoo.SUPERUSER_ID, {})
        for login in ['geawbb95@gmail.com', 'abebe@gmail.com', 'abel@gmail.com', 'aster@gmail.com']:
            u = env['res.users'].search([('login', '=', login)], limit=1)
            if not u:
                continue
            dash = env['pbms.dashboard'].with_user(u).get_dashboard_data(19)
            print(f"User: {u.login} ({u.name})")
            print(f"  Pipeline Totals: {dash['pipeline_totals']}")
            print(f"  Submissions:")
            for s in dash['submission']:
                if s['counts']:
                    print(f"    {s['model']} ({s['label']}): {s['counts']}")
            print("-" * 50)

test_current_dash()
