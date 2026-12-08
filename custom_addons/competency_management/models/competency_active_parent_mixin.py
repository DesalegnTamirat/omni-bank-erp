# -*- coding: utf-8 -*-
from odoo import api, models
from odoo.fields import Domain


class CompetencyActiveParentMixin(models.AbstractModel):
    """Automatically exclude records whose parent record is archived/deleted."""
    _name = 'competency.active.parent.mixin'
    _description = 'Competency Active Parent Filter Mixin'
    _active_parent_fields = ()

    @api.model
    def _inactive_parent_ids(self, field_path):
        model = self
        parts = field_path.split('.')
        for part in parts:
            field = model._fields.get(part)
            if not field or not getattr(field, 'comodel_name', None):
                return []
            model = self.env[field.comodel_name]
        if 'active' not in model._fields:
            return []
        first_field = parts[0]
        first_comodel = self._fields[first_field].comodel_name
        rest_path = '.'.join(parts[1:])
        active_expr = f'{rest_path}.active' if rest_path else 'active'
        return self.env[first_comodel].sudo().with_context(active_test=False).search(
            [(active_expr, '=', False)]
        ).ids

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, *, active_test=True, bypass_access=False):
        if active_test and self.env.context.get('active_test', True) and self._active_parent_fields:
            domain = Domain(domain)
            for field_path in self._active_parent_fields:
                bad_ids = self._inactive_parent_ids(field_path)
                if bad_ids:
                    first_field = field_path.split('.')[0]
                    domain = domain & Domain(['|', (first_field, '=', False), (first_field, 'not in', bad_ids)])
        return super()._search(
            domain, offset=offset, limit=limit, order=order,
            active_test=active_test, bypass_access=bypass_access,
        )
