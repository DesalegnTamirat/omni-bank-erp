# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, r"D:\projects\odoo19\source\odoo")
import odoo
from odoo import api
from odoo.modules.registry import Registry

def inspect():
    config_file = r"D:\projects\odoo19\config\odoo.conf"
    odoo.tools.config.parse_config(["-c", config_file, "-d", "odoo_dev"])
    registry = Registry("odoo_dev")
    with registry.cursor() as cr:
        env = api.Environment(cr, odoo.SUPERUSER_ID, {})
        cycle = env['pbms.planning.cycle'].search([('state', 'in', ['budget_call', 'open'])], limit=1)
        print(f"Active cycle: ID={cycle.id}, Name={cycle.name}")

        plans = env['pbms.planning.category'].search([('cycle_id', '=', cycle.id)])
        print(f"\n--- PLANS in pbms.planning.category (total {len(plans)}) ---")
        for p in plans:
            print(f"Plan ID={p.id}, display_name={p.display_name}, category={p.category}, state={p.state}, is_ho={p.is_consolidated_ho_plan}, is_dist={p.is_consolidated_district_plan}, unit={p.org_unit_id.name} (ID={p.org_unit_id.id}, type={getattr(p.org_unit_id, 'org_unit_type', None)}), active={p.active}")
            print(f"   lines count={len(p.line_ids)}, line_types={[l.line_type for l in p.line_ids]}")

        lines = env['pbms.plan.category.line'].search([('plan_id.cycle_id', '=', cycle.id)])
        print(f"\n--- LINES in pbms.plan.category.line (total {len(lines)}) ---")
        for l in lines:
            print(f"Line ID={l.id}, plan_id={l.plan_id.id} ({l.plan_id.category}), line_type={l.line_type}, plan_state={l.plan_state}, unit={l.source_unit_id.name}")

        # Check users: Abebe, Abel, Admin, etc.
        print("\n--- USERS ---")
        users = env['res.users'].search([('login', 'in', ['admin', 'abebe@gmail.com', 'abel@gmail.com', 'almaz@gmail.com'])])
        for u in users:
            u_env = api.Environment(cr, u.id, {})
            allowed_cats = u._pbms_allowed_categories()
            dash = env['pbms.dashboard'].with_user(u).get_dashboard_data(cycle.id)
            print(f"User {u.login} (ID={u.id}): allowed_cats={allowed_cats}")
            print(f"   Dashboard pipeline_totals: {dash.get('pipeline_totals')}")
            print(f"   Dashboard submissions: {[(s['model'], s['label'], s['counts']) for s in dash.get('submission', []) if s['counts']]}")

inspect()
