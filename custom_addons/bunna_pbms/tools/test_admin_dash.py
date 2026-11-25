# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, r"D:\projects\odoo19\source\odoo")
import odoo
from odoo import api
from odoo.modules.registry import Registry

def test_admin_dash():
    config_file = r"D:\projects\odoo19\config\odoo.conf"
    odoo.tools.config.parse_config(["-c", config_file, "-d", "odoo_dev"])
    registry = Registry("odoo_dev")
    with registry.cursor() as cr:
        env = api.Environment(cr, odoo.SUPERUSER_ID, {})
        admin_user = env['res.users'].browse(2)
        d = env['pbms.dashboard'].with_user(admin_user).get_dashboard_data(19)
        print("ADMIN DASHBOARD (cycle 19):")
        print("  pipeline_totals:", d.get('pipeline_totals'))
        for s in d.get('submission', []):
            if s['counts']:
                print(f"  {s['model']} ({s['label']}): {s['counts']}")

test_admin_dash()
