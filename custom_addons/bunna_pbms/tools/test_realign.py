# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, r"D:\projects\odoo19\source\odoo")
import odoo
from odoo import api
from odoo.modules.registry import Registry

def test_realign():
    config_file = r"D:\projects\odoo19\config\odoo.conf"
    odoo.tools.config.parse_config(["-c", config_file, "-d", "odoo_dev"])
    registry = Registry("odoo_dev")
    with registry.cursor() as cr:
        env = api.Environment(cr, odoo.SUPERUSER_ID, {})
        p708 = env['pbms.planning.category'].browse(708)
        print(f"Plan 708: cat={p708.category}, state={p708.state}, lines count={len(p708.line_ids)}")
        for l in p708.line_ids:
            print(f"  Line {l.id}: type={l.line_type}")

        print("\nCalling _realign_lines_to_matching_cards...")
        p708.with_context(force_realign_to_category_cards=True)._realign_lines_to_matching_cards()
        
        print("\nAfter realign:")
        plans = env['pbms.planning.category'].search([('cycle_id', '=', 19), ('org_unit_id', '=', p708.org_unit_id.id)])
        for p in plans:
            print(f"Plan {p.id}: cat={p.category}, state={p.state}, line_ids={[l.line_type for l in p.line_ids]}")

test_realign()
