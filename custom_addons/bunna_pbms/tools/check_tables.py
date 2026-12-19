import sys
sys.path.insert(0, r"d:\projects\odoo19\source\odoo")
import odoo
from odoo.modules.registry import Registry
from odoo import api, SUPERUSER_ID
from odoo.tools import SQL

odoo.tools.config.parse_config(["-c", r"d:\projects\odoo19\config\odoo.conf"])
registry = Registry("odoo_dev")
with registry.cursor() as cr:
    env = api.Environment(cr, SUPERUSER_ID, {})
    cr.execute("SELECT table_name FROM information_schema.tables WHERE table_name LIKE 'pbms_%'")
    for r in cr.fetchall():
        tbl = r[0]
        cr.execute(SQL("SELECT COUNT(*) FROM %s", SQL.identifier(tbl)))
        cnt = cr.fetchone()[0]
        if cnt > 0:
            print(f"{tbl}: {cnt}")
