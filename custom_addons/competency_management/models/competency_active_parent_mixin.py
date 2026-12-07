# -*- coding: utf-8 -*-
from odoo import api, models
from odoo.fields import Domain


class CompetencyActiveParentMixin(models.AbstractModel):
    """Automatically exclude records whose parent record is archived/deleted."""
    _name = 'competency.active.parent.mixin'
    _description = 'Competency Active Parent Filter Mixin'
    _active_parent_fields = ()

    @api.model
    def _has_active_target(self, field_path):
        model = self
        for part in field_path.split('.'):
            field = model._fields.get(part)
            if not field or not getattr(field, 'comodel_name', None):
                return False
            model = self.env[field.comodel_name]
        return 'active' in model._fields

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, *, active_test=True, bypass_access=False):
        if active_test and self.env.context.get('active_test', True) and self._active_parent_fields:
            domain = Domain(domain)
            for field_path in self._active_parent_fields:
                if self._has_active_target(field_path):
                    domain = domain & Domain(['|', (field_path, '=', False), (f'{field_path}.active', '=', True)])
        return super()._search(
            domain, offset=offset, limit=limit, order=order,
            active_test=active_test, bypass_access=bypass_access,
        )
