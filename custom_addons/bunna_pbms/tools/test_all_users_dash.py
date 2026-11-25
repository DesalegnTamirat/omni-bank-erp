# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, r"D:\projects\odoo19\source\odoo")
import odoo
from odoo import api
from odoo.modules.registry import Registry

def test_all_users_dash():
    config_file = r"D:\projects\odoo19\config\odoo.conf"
    odoo.tools.config.parse_config(["-c", config_file, "-d", "odoo_dev"])
    registry = Registry("odoo_dev")
    with registry.cursor() as cr:
        env = api.Environment(cr, odoo.SUPERUSER_ID, {})
        for u in env['res.users'].search([('active', '=', True)]):
            d = env['pbms.dashboard'].with_user(u).get_dashboard_data(19)
            tot = d.get('pipeline_totals', {}).get('total', 0)
            if tot > 0:
                print(f"User {u.id} - {u.login} - {u.name}: pipeline_totals={d.get('pipeline_totals')}")
                for s in d.get('submission', []):
                    if s['counts']:
                        print(f"    {s['model']}: {s['counts']}")

test_all_users_dash()
