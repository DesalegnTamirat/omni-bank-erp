import sys
sys.path.insert(0, r"d:\projects\odoo19\source\odoo")
import odoo
from odoo.modules.registry import Registry
from odoo import api, SUPERUSER_ID

odoo.tools.config.parse_config(["-c", r"d:\projects\odoo19\config\odoo.conf"])
registry = Registry("odoo_dev")
with registry.cursor() as cr:
    env = api.Environment(cr, SUPERUSER_ID, {})
    lines = env["pbms.plan.category.line"].with_context(active_test=False).search([])
    print("ALL LINES in system (active and inactive):", len(lines))
    for l in lines:
        print(f"Line {l.id}: type={l.line_type}, cycle={l.cycle_id.name if l.cycle_id else 'None'} ({l.cycle_id.id if l.cycle_id else 'None'}), unit={l.operating_unit_id.name if hasattr(l, 'operating_unit_id') and l.operating_unit_id else 'None'}, plan={l.plan_id.id if l.plan_id else 'None'}, plan_cat={l.plan_id.category if l.plan_id else 'None'}, annual={l.annual_total}")
