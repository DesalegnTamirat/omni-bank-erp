# -*- coding: utf-8 -*-
import sys
sys.path.insert(0, r"D:\projects\odoo19\source\odoo")
import odoo
from odoo import api, SUPERUSER_ID

from odoo.modules.registry import Registry

config_file = r"D:\projects\odoo19\config\odoo.conf"
odoo.tools.config.parse_config(["-c", config_file, "-d", "odoo_dev", "-u", "bunna_pbms"])
registry = Registry("odoo_dev")
with registry.cursor() as cr:
    env = api.Environment(cr, SUPERUSER_ID, {})
    mod = env['ir.module.module'].search([('name', '=', 'bunna_pbms')])
    print('Upgrading bunna_pbms...')
    mod.button_immediate_upgrade()
    print('UPGRADE SUCCESSFUL!')
