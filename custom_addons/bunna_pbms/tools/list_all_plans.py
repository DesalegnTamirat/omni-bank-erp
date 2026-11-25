# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, r"D:\projects\odoo19\source\odoo")
import odoo
from odoo import api
from odoo.modules.registry import Registry

def list_all_active_plans():
    config_file = r"D:\projects\odoo19\config\odoo.conf"
    odoo.tools.config.parse_config(["-c", config_file, "-d", "odoo_dev"])
    registry = Registry("odoo_dev")
    with registry.cursor() as cr:
        env = api.Environment(cr, odoo.SUPERUSER_ID, {})
        plans = env['pbms.planning.category'].search([])
        print(f"Total plans: {len(plans)}")
        for p in plans:
            print(f"ID={p.id}, cat={p.category}, state={p.state}, cycle={p.cycle_id.id}, unit={p.org_unit_id.name}, dist={p.is_consolidated_district_plan}, ho={p.is_consolidated_ho_plan}")

list_all_active_plans()
