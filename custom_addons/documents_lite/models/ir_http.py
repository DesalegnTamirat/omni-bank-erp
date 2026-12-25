# -*- coding: utf-8 -*-
from odoo import models


class IrHttp(models.AbstractModel):
    _inherit = 'ir.http'

    def session_info(self):
        info = super().session_info()
        if self.env.user and not self.env.user._is_public():
            try:
                with self.env.cr.savepoint():
                    info['dms_universal_preview_enabled'] = (
                        self.env['dms.config.settings'].is_universal_preview_enabled()
                    )
            except Exception:
                info['dms_universal_preview_enabled'] = True
        return info
