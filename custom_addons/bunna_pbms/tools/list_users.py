# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, r"D:\projects\odoo19\source\odoo")
import odoo
from odoo import api
from odoo.modules.registry import Registry

def list_users():
    config_file = r"D:\projects\odoo19\config\odoo.conf"
    odoo.tools.config.parse_config(["-c", config_file, "-d", "odoo_dev"])
    registry = Registry("odoo_dev")
    with registry.cursor() as cr:
        env = api.Environment(cr, odoo.SUPERUSER_ID, {})
        for u in env['res.users'].search([('active', '=', True)]):
            groups = [g.name for g in u.group_ids]
            print(f"User {u.id}: login={u.login}, name={u.name}, groups={groups}")

list_users()
