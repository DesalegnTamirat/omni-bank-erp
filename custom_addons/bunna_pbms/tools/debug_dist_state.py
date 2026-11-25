import sys
sys.path.insert(0, r"d:\projects\odoo19\source\odoo")
import odoo
from odoo.modules.registry import Registry
from odoo import api, SUPERUSER_ID

odoo.tools.config.parse_config(["-c", r"d:\projects\odoo19\config\odoo.conf"])
registry = Registry("odoo_dev")
with registry.cursor() as cr:
    env = api.Environment(cr, SUPERUSER_ID, {})
    abebe = env["res.users"].search([("login", "=", "abebe@gmail.com")], limit=1)
    env_abebe = api.Environment(cr, abebe.id, {})
    
    p723 = env_abebe["pbms.planning.category"].browse(723)
    
    print("Testing action_district_approve on p723:")
    p723.action_district_approve()
    
    dist_db = env["pbms.planning.category"].search([
        ("cycle_id", "=", 19),
        ("category", "=", "digital_banking"),
        ("is_consolidated_district_plan", "=", True),
    ])
    print(f"Dist Plan {dist_db.id} state: {dist_db.state}")
    
    cr.rollback()
