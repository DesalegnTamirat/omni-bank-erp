import sys
sys.path.insert(0, r"D:\projects\odoo19\source\odoo")
import odoo
from odoo.modules.registry import Registry

odoo.tools.config.parse_config(["-c", r"D:\projects\odoo19\config\odoo.conf", "-d", "odoo_dev"])
with Registry("odoo_dev").cursor() as cr:
    env = odoo.api.Environment(cr, odoo.SUPERUSER_ID, {})
    for u in env['res.users'].search([]):
        try:
            dash = env['pbms.dashboard'].with_user(u).get_dashboard_data(19)
            print(f"ID {u.id}: {u.login} ({u.name})")
            print(f"   Dashboard: total={dash['pipeline_totals']['total']}, totals={dash['pipeline_totals']}")
            for s in dash['submission']:
                if s['counts']:
                    print(f"      {s['model']}: {s['counts']}")
        except Exception as e:
            pass
