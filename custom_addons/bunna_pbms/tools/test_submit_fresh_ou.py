import sys
sys.path.insert(0, r"D:\projects\odoo19\source\odoo")
import odoo
from odoo.modules.registry import Registry

odoo.tools.config.parse_config(["-c", r"D:\projects\odoo19\config\odoo.conf", "-d", "odoo_dev"])
with Registry("odoo_dev").cursor() as cr:
    env = odoo.api.Environment(cr, odoo.SUPERUSER_ID, {})
    ab = env['res.users'].search([('login', '=', 'ab@gmail.com')])
    cycle = env['pbms.planning.cycle'].search([('state', '=', 'open')], limit=1)
    ou = env['operating.unit'].search([('id', 'not in', [1, 3])], limit=1)
    print(f"Testing with OU {ou.id}: {ou.name}")
    
    # Create unified draft plan
    p = env['pbms.planning.category'].sudo().create({
        'cycle_id': cycle.id,
        'org_unit_id': ou.id,
        'category': 'customer_base',
        'state': 'draft',
    })
    # Non-decreasing months: 10, 20, 30...
    m_vals = {f"m{i:02d}": 10.0 * i for i in range(1, 13)}
    m_vals['annual_total'] = 120.0
    m_vals['plan_id'] = p.id
    m_vals['source_unit_id'] = ou.id
    m_vals['line_type'] = 'customer_base'
    l1 = env['pbms.plan.category.line'].sudo().create(m_vals)
    
    m_vals2 = {f"m{i:02d}": 10.0 * i for i in range(1, 13)}
    m_vals2['annual_total'] = 120.0
    m_vals2['plan_id'] = p.id
    m_vals2['source_unit_id'] = ou.id
    m_vals2['line_type'] = 'digital_banking'
    l2 = env['pbms.plan.category.line'].sudo().create(m_vals2)
    
    print(f"Initial plan {p.id} with lines: {[(l.id, l.line_type, l.plan_id.id) for l in p.line_ids]}")
    try:
        p.with_user(ab).action_submit()
        print("action_submit succeeded!")
        all_ou_plans = env['pbms.planning.category'].sudo().search([('cycle_id', '=', cycle.id), ('org_unit_id', '=', ou.id)])
        print(f"Plans for OU {ou.id} after submit:")
        for op in all_ou_plans:
            print(f"  Plan {op.id}: cat={op.category}, state={op.state}, lines={[(l.id, l.line_type) for l in op.line_ids]}")
    except Exception as e:
        import traceback
        traceback.print_exc()
    cr.rollback()
