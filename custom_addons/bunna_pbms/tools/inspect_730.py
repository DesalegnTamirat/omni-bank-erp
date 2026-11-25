import sys
sys.path.insert(0, r"d:\projects\odoo19\source\odoo")
import odoo
from odoo.modules.registry import Registry
from odoo import api, SUPERUSER_ID

odoo.tools.config.parse_config(["-c", r"d:\projects\odoo19\config\odoo.conf"])
registry = Registry("odoo_dev")
with registry.cursor() as cr:
    env = api.Environment(cr, SUPERUSER_ID, {})
    p730 = env["pbms.planning.category"].browse(730)
    print(f"Plan 730: exists={p730.exists()}, cycle={p730.cycle_id.id} ({p730.cycle_id.name}), org_unit={p730.org_unit_id.id} ({p730.org_unit_id.name}), cat={p730.category}, lines={len(p730.line_ids)}")
