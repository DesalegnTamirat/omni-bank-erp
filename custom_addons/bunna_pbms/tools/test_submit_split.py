import sys
sys.path.insert(0, r"D:\projects\odoo19\source\odoo")
import odoo
from odoo.modules.registry import Registry

odoo.tools.config.parse_config(["-c", r"D:\projects\odoo19\config\odoo.conf", "-d", "odoo_dev"])
with Registry("odoo_dev").cursor() as cr:
    env = odoo.api.Environment(cr, odoo.SUPERUSER_ID, {})
    ab = env['res.users'].search([('login', '=', 'ab@gmail.com')])
    cycle = env['pbms.planning.cycle'].search([('state', '=', 'open')], limit=1)
    ou = env['operating.unit'].browse(1) # Main Operating Unit
    
    # Let's create a test draft plan with two lines of different categories under user ab
    p = env['pbms.planning.category'].with_user(ab).create({
        'cycle_id': cycle.id,
        'org_unit_id': ou.id,
        'category': 'customer_base',
        'state': 'draft',
    })
    l1 = env['pbms.plan.category.line'].with_user(ab).create({
        'plan_id': p.id,
        'source_unit_id': ou.id,
        'line_type': 'customer_base',
        'annual_total': 100,
    })
    l2 = env['pbms.plan.category.line'].with_user(ab).create({
        'plan_id': p.id,
        'source_unit_id': ou.id,
        'line_type': 'digital_banking',
        'annual_total': 200,
    })
    print(f"Created test plan {p.id} with lines: {p.line_ids.ids}")
    try:
        p.with_user(ab).action_submit()
        print("action_submit succeeded!")
        print(f"Plan {p.id} lines now: {[l.line_type for l in p.line_ids]}")
        p_dig = env['pbms.planning.category'].with_user(ab).search([('cycle_id', '=', cycle.id), ('org_unit_id', '=', ou.id), ('category', '=', 'digital_banking'), ('state', '!=', 'draft')])
        print(f"Digital banking plan: {p_dig.ids}, state: {[x.state for x in p_dig]}")
    except Exception as e:
        import traceback
        traceback.print_exc()
    cr.rollback()
