# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, r"D:\projects\odoo19\source\odoo")
import odoo
from odoo import api
from odoo.modules.registry import Registry

def check_branch_district():
    config_file = r"D:\projects\odoo19\config\odoo.conf"
    odoo.tools.config.parse_config(["-c", config_file, "-d", "odoo_dev"])
    registry = Registry("odoo_dev")
    with registry.cursor() as cr:
        env = api.Environment(cr, odoo.SUPERUSER_ID, {})
        for pid in [702, 705, 706, 707]:
            p = env['pbms.planning.category'].browse(pid)
            print(f"Plan {p.id}: cat={p.category}, org_unit={p.org_unit_id.name} (id={p.org_unit_id.id}), district_id={p.district_id.name if p.district_id else None} (id={p.district_id.id if p.district_id else None}), state={p.state}")
            print(f"  org_unit.parent_id={p.org_unit_id.parent_id.name if p.org_unit_id.parent_id else None}")
            print(f"  org_unit.district_id={getattr(p.org_unit_id, 'district_id', None)}")

check_branch_district()
