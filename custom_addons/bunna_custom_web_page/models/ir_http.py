# -*- coding: utf-8 -*-
from odoo import models


class IrHttp(models.AbstractModel):
    _inherit = 'ir.http'

    @classmethod
    def _post_dispatch(cls, response):
        super()._post_dispatch(response)
        if response is None or not hasattr(response, 'headers'):
            return
        headers = response.headers
        headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
        existing_csp = (headers.get('Content-Security-Policy') or '').strip()
        if existing_csp:
            if 'frame-ancestors' not in existing_csp.lower():
                sep = '' if existing_csp.endswith(';') else ';'
                headers['Content-Security-Policy'] = f"{existing_csp}{sep} frame-ancestors 'self'"
        else:
            headers['Content-Security-Policy'] = "frame-ancestors 'self'"
        headers.setdefault('X-Content-Type-Options', 'nosniff')
