import sys
sys.path.insert(0, r"d:\projects\odoo19\source\odoo")
import odoo
from odoo.modules.registry import Registry
from odoo import api, SUPERUSER_ID

odoo.tools.config.parse_config(["-c", r"d:\projects\odoo19\config\odoo.conf"])
registry = Registry("odoo_dev")
with registry.cursor() as cr:
    s_env = api.Environment(cr, SUPERUSER_ID, {})
    for u in s_env["res.users"].search([]):
        if not u.login or "@" not in u.login: continue
        env = api.Environment(cr, u.id, {})
        data = env["pbms.dashboard"].get_dashboard_data(cycle_id=19)
        if data["pipeline_totals"]["total"] > 0:
            print(f"User: {u.login} ({u.name}): total={data['pipeline_totals']['total']}, draft={data['pipeline_totals']['draft']}, submitted={data['pipeline_totals']['submitted']}, approved={data['pipeline_totals']['approved']}")
            for sub in data["submission"]:
                if any(sub["counts"].values()):
                    print(f"   {sub['label']}: {sub['counts']}")
