# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, r"D:\projects\odoo19\source\odoo")
import odoo
from odoo import api
from odoo.modules.registry import Registry

def check_all_cycle_lines():
    config_file = r"D:\projects\odoo19\config\odoo.conf"
    odoo.tools.config.parse_config(["-c", config_file, "-d", "odoo_dev"])
    registry = Registry("odoo_dev")
    with registry.cursor() as cr:
        env = api.Environment(cr, odoo.SUPERUSER_ID, {})
        cr.execute("SELECT id, line_type, plan_id, plan_state, cycle_id, source_unit_id, active FROM pbms_plan_category_line;")
        lines = cr.fetchall()
        print(f"Total lines in DB across ALL cycles: {len(lines)}")
        for l in lines:
            print(f"  Line {l[0]}: type={l[1]}, plan_id={l[2]}, state={l[3]}, cycle={l[4]}, unit={l[5]}, active={l[6]}")

check_all_cycle_lines()
