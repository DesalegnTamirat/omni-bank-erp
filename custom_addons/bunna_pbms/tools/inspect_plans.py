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
    plans = env["pbms.planning.category"].search([])
    print("Total plans in DB:", len(plans))
    for p in plans:
        lines = env["pbms.plan.category.line"].search([("plan_id", "=", p.id)])
        line_types = set(lines.mapped("line_type"))
        ou_name = p.branch_id.name if hasattr(p, 'branch_id') and p.branch_id else (p.work_unit_id.name if hasattr(p, 'work_unit_id') and p.work_unit_id else "N/A")
        print(f"ID: {p.id}, DisplayName: {p.display_name}, OU: {ou_name}, Cat: {p.category}, State: {p.state}, Cycle: {p.cycle_id.name}, Lines: {len(lines)}, LineTypes: {line_types}")
    
    # Also inspect all category lines
    lines = env["pbms.plan.category.line"].search([])
    print("\nTotal lines in DB:", len(lines))
    for l in lines:
        print(f"Line ID: {l.id}, Plan ID: {l.plan_id.id if l.plan_id else 'None'}, line_type: {l.line_type}, plan_category: {l.plan_id.category if l.plan_id else 'None'}, plan_state: {l.plan_state}")
