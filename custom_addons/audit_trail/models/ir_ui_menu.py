# -*- coding: utf-8 -*-
from odoo import api, models, tools, SUPERUSER_ID
from odoo.http import request


class IrUiMenu(models.Model):
    _inherit = 'ir.ui.menu'

    @api.model
    @tools.ormcache('frozenset(self.env.user._get_group_ids())', 'debug')
    def _visible_menu_ids(self, debug=False):
        """
        Extend Odoo's core menu visibility filter with:
          1. Downward ancestor group inheritance (child menus under restricted parents
             cannot leak into visible menus).
          2. Centralized audit.module.access.policy filtering (explicit deny wins;
             allowlist enforced).
        """
        visible_ids = super()._visible_menu_ids(debug=debug)
        if not visible_ids or self.env.su or self.env.uid == SUPERUSER_ID:
            return visible_ids
        if 'audit.module.access.policy' not in self.env:
            return visible_ids
        return self.env['audit.module.access.policy'].sudo().filter_visible_menu_ids(
            visible_ids, user=self.env.user
        )
