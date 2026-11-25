import sys
sys.path.insert(0, r"d:\projects\odoo19\source\odoo")
import odoo
from odoo.modules.registry import Registry
from odoo import api, SUPERUSER_ID

odoo.tools.config.parse_config(["-c", r"d:\projects\odoo19\config\odoo.conf"])
registry = Registry("odoo_dev")
with registry.cursor() as cr:
    cr.execute("SELECT id, model, res_id, body FROM mail_message WHERE model LIKE 'pbms%' ORDER BY id DESC LIMIT 20")
    for r in cr.fetchall():
        print(r)
