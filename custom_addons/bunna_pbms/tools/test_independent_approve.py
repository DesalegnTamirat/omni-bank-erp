import sys
sys.path.insert(0, r"D:\projects\odoo19\source\odoo")
import odoo
from odoo.modules.registry import Registry

odoo.tools.config.parse_config(["-c", r"D:\projects\odoo19\config\odoo.conf", "-d", "odoo_dev"])
with Registry("odoo_dev").cursor() as cr:
    env = odoo.api.Environment(cr, odoo.SUPERUSER_ID, {})
    abebe = env['res.users'].search([('login', '=', 'abebe@gmail.com')])
    aster = env['res.users'].search([('login', '=', 'aster@gmail.com')])
    abel = env['res.users'].search([('login', '=', 'abel@gmail.com')])
    
    ou = env['operating.unit'].browse(1) # Main Operating Unit
    
    print("--- 1. Testing District Reviewer approves Digital Banking ---")
    res = ou.with_user(abebe).with_context(default_line_type='digital_banking').action_pbms_unit_district_approve()
    print("Notification:", res.get('params', {}).get('title'))
    
    p720 = env['pbms.planning.category'].browse(720) # customer_base
    p722 = env['pbms.planning.category'].browse(722) # manpower
    p723 = env['pbms.planning.category'].browse(723) # digital_banking
    
    print(f"Customer Base (Plan 720): {p720.state}")
    print(f"Workforce (Plan 722): {p722.state} (MUST BE submitted)")
    print(f"Digital Banking (Plan 723): {p723.state} (MUST BE district_approved)")
    
    dist_dig = env['pbms.planning.category'].search([
        ('cycle_id', '=', 19),
        ('org_unit_id', '=', 3),
        ('category', '=', 'digital_banking'),
        ('is_consolidated_district_plan', '=', True)
    ])
    print(f"District digital banking plan: {dist_dig.ids}, state: {[x.state for x in dist_dig]} (MUST BE district_endorsed)")
    
    print("\n--- 2. Testing District Reviewer approves Workforce ---")
    res_wf = ou.with_user(abebe).with_context(default_line_type='manpower').action_pbms_unit_district_approve()
    print("Notification:", res_wf.get('params', {}).get('title'))
    p722_after = env['pbms.planning.category'].browse(722)
    print(f"Workforce (Plan 722): {p722_after.state} (MUST BE chief_review)")
    
    abel_lines = env['pbms.plan.category.line'].with_user(abel).search([])
    print(f"Respective Chief (Abel) sees {len(abel_lines)} lines: {[l.line_type for l in abel_lines]}")
    
    aster_lines = env['pbms.plan.category.line'].with_user(aster).search([])
    print(f"HO Reviewer (Aster) sees {len(aster_lines)} lines: {[l.line_type for l in aster_lines]}")
    
    cr.rollback()
