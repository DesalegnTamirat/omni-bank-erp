import sys
sys.path.insert(0, r"d:\projects\odoo19\source\odoo")
import odoo
from odoo.modules.registry import Registry
from odoo import api, SUPERUSER_ID

odoo.tools.config.parse_config(["-c", r"d:\projects\odoo19\config\odoo.conf"])
registry = Registry("odoo_dev")
with registry.cursor() as cr:
    cr.execute("SELECT id, category, state, cycle_id, active, is_consolidated_district_plan, is_consolidated_ho_plan FROM pbms_planning_category")
    for r in cr.fetchall():
        print(r)
