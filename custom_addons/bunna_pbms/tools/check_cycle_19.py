# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, r"D:\projects\odoo19\source\odoo")
import odoo
from odoo import api
from odoo.modules.registry import Registry

def check_cycle_19():
    config_file = r"D:\projects\odoo19\config\odoo.conf"
    odoo.tools.config.parse_config(["-c", config_file, "-d", "odoo_dev"])
    registry = Registry("odoo_dev")
    with registry.cursor() as cr:
        env = api.Environment(cr, odoo.SUPERUSER_ID, {})
        plans = env['pbms.planning.category'].search([('cycle_id', '=', 19), ('active', 'in', [True, False])])
        print(f"Cycle 19 plans: {len(plans)}")
        for p in plans:
            print(f"  Plan ID={p.id}, cat={p.category}, state={p.state}, active={p.active}, is_ho={p.is_consolidated_ho_plan}, is_dist={p.is_consolidated_district_plan}, unit={p.org_unit_id.name}")
            for l in p.line_ids:
                print(f"    Line ID={l.id}, type={l.line_type}, state={l.plan_state}, unit={l.source_unit_id.name}")

check_cycle_19()
