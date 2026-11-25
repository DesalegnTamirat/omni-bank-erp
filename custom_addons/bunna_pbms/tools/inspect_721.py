import sys
sys.path.insert(0, r"d:\projects\odoo19\source\odoo")
import odoo
from odoo.modules.registry import Registry
from odoo import api, SUPERUSER_ID

odoo.tools.config.parse_config(["-c", r"d:\projects\odoo19\config\odoo.conf"])
registry = Registry("odoo_dev")
with registry.cursor() as cr:
    env = api.Environment(cr, SUPERUSER_ID, {})
    p721 = env["pbms.planning.category"].browse(721)
    print(f"Plan 721: cycle={p721.cycle_id.id} ({p721.cycle_id.name}), org_unit={p721.org_unit_id.id} ({p721.org_unit_id.name}), cat={p721.category}, state={p721.state}")
