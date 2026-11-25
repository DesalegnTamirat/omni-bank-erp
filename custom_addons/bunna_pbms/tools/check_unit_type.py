# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, r"D:\projects\odoo19\source\odoo")
import odoo
from odoo import api
from odoo.modules.registry import Registry

def check_unit_type():
    config_file = r"D:\projects\odoo19\config\odoo.conf"
    odoo.tools.config.parse_config(["-c", config_file, "-d", "odoo_dev"])
    registry = Registry("odoo_dev")
    with registry.cursor() as cr:
        env = api.Environment(cr, odoo.SUPERUSER_ID, {})
        unit = env['operating.unit'].browse(1)
        print("UNIT 1 fields:")
        for fname in ['name', 'org_unit_type', 'work_unit_type', 'parent_id', 'district_id']:
            if hasattr(unit, fname):
                print(f"  {fname}: {getattr(unit, fname)}")
        
        plan706 = env['pbms.planning.category'].browse(706)
        print("PLAN 706 fields:")
        for fname in ['name', 'category', 'org_unit_type', 'is_branch_unit', 'is_district_unit', 'is_head_office_unit', 'state']:
            if hasattr(plan706, fname):
                print(f"  {fname}: {getattr(plan706, fname)}")

check_unit_type()
