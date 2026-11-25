import sys
sys.path.insert(0, r"d:\projects\odoo19\source\odoo")
import odoo
from odoo.modules.registry import Registry
from odoo import api, SUPERUSER_ID

odoo.tools.config.parse_config(["-c", r"d:\projects\odoo19\config\odoo.conf"])
registry = Registry("odoo_dev")
with registry.cursor() as cr:
    cr.execute("""
        SELECT id, category, state, cycle_id, active, is_branch_unit, is_district_unit, is_head_office_unit,
               create_date, write_date
        FROM pbms_planning_category
        WHERE id IN (637, 639, 577, 720, 721, 722, 723)
        ORDER BY id
    """)
    for r in cr.fetchall():
        print(r)
