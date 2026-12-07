# -*- coding: utf-8 -*-
from odoo import api, models
from odoo.fields import Domain


class CompetencyActiveParentMixin(models.AbstractModel):
    """Automatically exclude records whose parent record is archived/deleted."""
    _name = 'competency.active.parent.mixin'
    _description = 'Competency Active Parent Filter Mixin'
    _active_parent_fields = ()

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, *, active_test=True, bypass_access=False):
        if active_test and self.env.context.get('active_test', True) and self._active_parent_fields:
            domain = Domain(domain)
            for field_path in self._active_parent_fields:
                if field_path.split('.')[0] in self._fields:
                    domain = domain & Domain(['|', (field_path, '=', False), (f'{field_path}.active', '=', True)])
        return super()._search(
            domain, offset=offset, limit=limit, order=order,
            active_test=active_test, bypass_access=bypass_access,
        )
