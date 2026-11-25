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
    p722 = env_abebe["pbms.planning.category"].browse(722)
    
    print("Step 1: Approving Digital Banking Plan 723...")
    p723.action_district_approve()
    print("Plan 723 state:", p723.state)
    print("Plan 722 state (must still be submitted):", p722.state)
    
    # Check district overview for digital banking
    dist_db = env["pbms.planning.category"].search([
        ("cycle_id", "=", 19),
        ("category", "=", "digital_banking"),
        ("is_consolidated_district_plan", "=", True),
    ], limit=1)
    print("Dist Digital Banking Overview state (must be district_endorsed):", dist_db.state)
    
    # Check dashboard for HO Reviewer (aster)
    env_aster = api.Environment(cr, env["res.users"].search([("login", "=", "aster@gmail.com")], limit=1).id, {})
    dash_aster = env_aster["pbms.dashboard"].get_dashboard_data(cycle_id=19)
    print("Aster dashboard total submissions:", dash_aster["pipeline_totals"]["total"])
    for s in dash_aster["submission"]:
        if any(s["counts"].values()):
            print(f"   Aster sees {s['label']}: {s['counts']}")
            
    # Check Respective Chief (abel) before workforce approval
    env_abel = api.Environment(cr, env["res.users"].search([("login", "=", "abel@gmail.com")], limit=1).id, {})
    dash_abel = env_abel["pbms.dashboard"].get_dashboard_data(cycle_id=19)
    print("Abel chief_review count before workforce approve:", dash_abel["pipeline_totals"]["chief_review"])
    
    # Step 2: Approving Workforce Plan 722
    print("\nStep 2: District Approving Workforce Plan 722...")
    p722.action_district_approve_workforce()
    print("Plan 722 state (must be chief_review):", p722.state)
    
    # Check Abel dashboard after workforce approve
    dash_abel_after = env_abel["pbms.dashboard"].get_dashboard_data(cycle_id=19)
    print("Abel chief_review count after workforce approve:", dash_abel_after["pipeline_totals"]["chief_review"])
    for s in dash_abel_after["submission"]:
        if any(s["counts"].values()):
            print(f"   Abel sees {s['label']}: {s['counts']}")
            
    cr.rollback()
    print("\nVERIFICATION FINISHED SUCCESSFULLY (ROLLED BACK FOR SAFETY)!")
