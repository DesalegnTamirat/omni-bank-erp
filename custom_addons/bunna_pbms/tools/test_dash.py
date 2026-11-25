import sys
sys.path.insert(0, r"d:\projects\odoo19\source\odoo")
import odoo
from odoo.modules.registry import Registry
from odoo import api, SUPERUSER_ID

odoo.tools.config.parse_config(["-c", r"d:\projects\odoo19\config\odoo.conf"])
db_name = odoo.tools.config["db_name"]
if isinstance(db_name, list):
    db_name = db_name[0]
registry = Registry(db_name)
with registry.cursor() as cr:
    s_env = api.Environment(cr, SUPERUSER_ID, {})
    for login in ["admin", "aster@gmail.com", "kebede@gmail.com", "solomon@gmail.com"]:
        user = s_env["res.users"].search([("login", "=", login)], limit=1)
        if not user:
            continue
        env = api.Environment(cr, user.id, {})
        for cid in [19, 21, 1]:
            cycle = env["pbms.planning.cycle"].browse(cid)
            data = env["pbms.dashboard"].get_dashboard_data(cycle_id=cid)
            print(f"\nUser: {login}, Cycle: {cycle.name} (id {cid}):")
            print("  pipeline_totals:", data["pipeline_totals"])
            for sub in data["submission"]:
                if any(sub["counts"].values()):
                    print(f"  {sub['label']}: {sub['counts']}")
