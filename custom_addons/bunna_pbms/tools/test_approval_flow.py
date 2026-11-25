import sys
sys.path.insert(0, r"d:\projects\odoo19\source\odoo")
import odoo
from odoo.modules.registry import Registry
from odoo import api, SUPERUSER_ID

odoo.tools.config.parse_config(["-c", r"d:\projects\odoo19\config\odoo.conf"])
registry = Registry("odoo_dev")
with registry.cursor() as cr:
    env = api.Environment(cr, SUPERUSER_ID, {})
    
    # User abebe is district reviewer
    abebe = env["res.users"].search([("login", "=", "abebe@gmail.com")], limit=1)
    env_abebe = api.Environment(cr, abebe.id, {})
    
    p723 = env_abebe["pbms.planning.category"].browse(723) # Digital Banking
    p722 = env_abebe["pbms.planning.category"].browse(722) # Manpower
    
    print("BEFORE APPROVING DIGITAL BANKING:")
    print("Plan 723 (digital_banking) state:", p723.state)
    print("Plan 722 (manpower) state:", p722.state)
    
    # Approve Plan 723 only!
    res = p723.action_district_approve()
    print("\nAFTER APPROVING PLAN 723:")
    print("Plan 723 (digital_banking) state:", p723.state)
    print("Plan 722 (manpower) state:", p722.state)
    
    # Check South District digital banking overview plan
    dist_db = env["pbms.planning.category"].search([
        ("cycle_id", "=", 19),
        ("category", "=", "digital_banking"),
        ("is_consolidated_district_plan", "=", True),
    ])
    print(f"South District Digital Banking Overview: id={dist_db.id}, state={dist_db.state}, lines={len(dist_db.line_ids)}")
    for l in dist_db.line_ids:
        print(f"   Dist Line {l.id}: channel={l.channel_id.name}, annual={l.annual_total}, prop_annual={l.proposed_annual_total}")
    
    # Now approve Workforce Plan 722
    print("\nNOW APPROVING WORKFORCE PLAN 722:")
    p722.action_district_approve_workforce()
    print("Plan 722 (manpower) state:", p722.state)
    
    # Rollback so we don't change state yet or commit if clean
    cr.rollback()
    print("\nTEST COMPLETED CLEANLY (ROLLED BACK FOR NOW)!")
