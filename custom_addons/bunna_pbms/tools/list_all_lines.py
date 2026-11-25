# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, r"D:\projects\odoo19\source\odoo")
import odoo
from odoo import api
from odoo.modules.registry import Registry

def list_all_lines():
    config_file = r"D:\projects\odoo19\config\odoo.conf"
    odoo.tools.config.parse_config(["-c", config_file, "-d", "odoo_dev"])
    registry = Registry("odoo_dev")
    with registry.cursor() as cr:
        env = api.Environment(cr, odoo.SUPERUSER_ID, {})
        lines = env['pbms.plan.category.line'].search([('cycle_id', '=', 19)])
        print(f"Total lines in cycle 19: {len(lines)}")
        for l in lines:
            print(f"Line ID={l.id}, line_type={l.line_type}, plan_id={l.plan_id.id if l.plan_id else None} ({l.plan_id.category if l.plan_id else None}), plan_state={l.plan_state}, unit={l.source_unit_id.name if l.source_unit_id else None}")

list_all_lines()
