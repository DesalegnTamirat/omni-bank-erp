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
    
    # Check users
    print("USERS:")
    for u in env["res.users"].search([("login", "in", ["admin", "aster@gmail.com", "solomon@gmail.com", "kebede@gmail.com", "abel@gmail.com"])]):
        cats = u._pbms_allowed_categories()
        print(f"User: {u.login}, id: {u.id}, name: {u.name}, allowed_cats: {cats}")

    print("\nALL pbms.planning.category:")
    for p in env["pbms.planning.category"].search([]):
        print(f"ID: {p.id}, cat: {p.category}, state: {p.state}, cycle: {p.cycle_id.name} (id {p.cycle_id.id}), is_dist: {p.is_consolidated_district_plan}")

    print("\nALL pbms.plan.category.line:")
    for l in env["pbms.plan.category.line"].search([]):
        print(f"Line {l.id}: plan_id={l.plan_id.id if l.plan_id else 'None'}, line_type={l.line_type}, cycle={l.cycle_id.name if l.cycle_id else 'None'} (id {l.cycle_id.id if l.cycle_id else 'None'}), plan_state={l.plan_state}")
