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
    
    # Check lines 2862-2873
    all_plans = p723._get_workflow_sibling_plans()
    districts_to_consolidate = set()
    for line in all_plans:
        cats_in_plan = set()
        if getattr(line, "category", False) in ("deposit", "customer_base", "fx", "digital_banking"):
            cats_in_plan.add(line.category)
        if hasattr(line, "line_ids") and line.line_ids:
            cats_in_plan |= set(line.line_ids.mapped("line_type")) & {"deposit", "customer_base", "fx", "digital_banking"}
        district = line.district_id or line._find_district_ancestor(line.org_unit_id)
        print("line:", line, "cats_in_plan:", cats_in_plan, "district:", district)
        if district:
            for c in cats_in_plan:
                districts_to_consolidate.add((line.cycle_id.id, district.id, c))
    print("districts_to_consolidate:", districts_to_consolidate)
    
    cr.rollback()
