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
    cycle = p723.cycle_id
    dist_unit = p723.district_id
    
    # Check if p723 has _consolidate_district_plan_data
    print("hasattr:", hasattr(p723, "_consolidate_district_plan_data"))
    dist_plan = p723.sudo().with_context(
        target_category="digital_banking",
        category="digital_banking",
        skip_sync_category_records=True,
    )._consolidate_district_plan_data(cycle, dist_unit)
    print("dist_plan returned:", dist_plan)
    print("dist_plan state before write:", dist_plan.state)
    
    # Try writing state: district_endorsed
    try:
        dist_plan.sudo().with_context(bypass_plan_lock=True, skip_sync_category_records=True).write({
            "state": "district_endorsed",
            "active": True,
        })
        print("dist_plan state after write:", dist_plan.state)
    except Exception as e:
        print("write exception:", e)
        
    cr.rollback()
