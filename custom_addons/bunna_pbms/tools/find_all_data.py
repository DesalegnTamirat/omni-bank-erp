import sys
sys.path.insert(0, r"d:\projects\odoo19\source\odoo")
import odoo
from odoo.modules.registry import Registry
from odoo import api, SUPERUSER_ID

odoo.tools.config.parse_config(["-c", r"d:\projects\odoo19\config\odoo.conf"])
db_name = odoo.tools.config["db_name"]
if isinstance(db_name, list):
    db_name = db_name[0]
registry = Registry(db_name)
with registry.cursor() as cr:
    env = api.Environment(cr, SUPERUSER_ID, {})
    
    # Check all pbms.planning.category
    for p in env["pbms.planning.category"].search([]):
        print("PLAN:", p.id, p.category, p.state, p.cycle_id.name, p.cycle_id.id, p.active)

    # Check pbms.plan.category.line
    for l in env["pbms.plan.category.line"].search([]):
        print("LINE:", l.id, l.line_type, l.plan_id.id, l.plan_state, l.cycle_id.name, l.cycle_id.id)
        
    # Check pbms.budget.request or any other model
    for m in ["pbms.budget.request", "pbms.plan.request"]:
        if m in env:
            print(f"\n{m}:")
            for r in env[m].search([]):
                print(r.id, getattr(r, 'name', ''), getattr(r, 'state', ''), getattr(r, 'cycle_id', False))
