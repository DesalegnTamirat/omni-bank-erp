# -*- coding: utf-8 -*-
from odoo import api, models


class IrUiMenu(models.Model):
    _inherit = 'ir.ui.menu'

    @api.model
    def _load_menus_blacklist(self):
        res = super()._load_menus_blacklist()
        peer_config_menu = self.env.ref(
            'competency_management.menu_competency_my_peer_config', raise_if_not_found=False
        )
        if peer_config_menu:
            has_manageable = self.env['competency.director.peer.config'].user_has_manageable_peers()
            if not has_manageable:
                res.append(peer_config_menu.id)
        return res

    def _filter_visible_menus(self):
        visible = super()._filter_visible_menus()
        peer_config_menu = self.env.ref(
            'competency_management.menu_competency_my_peer_config', raise_if_not_found=False
        )
        if peer_config_menu and peer_config_menu in visible:
            has_manageable = self.env['competency.director.peer.config'].user_has_manageable_peers()
            if not has_manageable:
                visible = visible - peer_config_menu
        return visible
