# -*- coding: utf-8 -*-
"""The Job Positions list (also the "Search more..." dialog of the approver /
disbursor lines): only Job Position, Grade, Number of employees and
Department. The recruitment / website columns are removed whatever views
the installed modules add."""
from odoo import api, models

# columns to remove, matched by the label the user sees
_REMOVE_LABELS = {
    'website', 'total forecasted employees', 'hired', 'hired employees', 'alias',
    'open applications', 'published', 'target', 'responsible',
}
# ... and by technical name (hr_recruitment / website_hr_recruitment)
_REMOVE_NAMES = {
    'website_id', 'expected_employees', 'no_of_hired_employee', 'alias_id', 'alias_name',
    'alias_email', 'application_count', 'open_application_count', 'is_published',
    'website_published', 'no_of_recruitment', 'user_id', 'interviewer_ids',
}


class HrJobList(models.Model):
    _inherit = 'hr.job'

    @api.depends_context('resl_job_family')
    def _compute_display_name(self):
        """On the Approvers & Disbursors lines a district job position shows its
        generic name: "Director I - Bahir Dar District" -> "Director I"."""
        super()._compute_display_name()
        if self.env.context.get('resl_job_family'):
            rule_model = self.env['resl.routing.rule']
            for job in self:
                job.display_name = rule_model._job_label(job.name) or job.display_name

    @api.model
    def _get_view(self, view_id=None, view_type='form', **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type == 'list':
            self._resl_slim_list(arch)
        return arch, view

    @api.model
    def _resl_grade_field(self):
        """Stored grade field: by technical name first, then by label."""
        stored = [(n, f) for n, f in self._fields.items() if f.store]
        for name, _fld in stored:
            if 'grade' in name.lower():
                return name
        for name, fld in stored:
            if 'grade' in (fld.string or '').lower():
                return name
        return None

    def _resl_column_label(self, node):
        fld = self._fields.get(node.get('name'))
        return (node.get('string') or (fld.string if fld else '') or '').strip().lower()

    def _resl_remove_extra_columns(self, arch, keep):
        for node in list(arch.iter('field')):
            if node.get('name') in keep:
                continue
            if node.get('name') in _REMOVE_NAMES or self._resl_column_label(node) in _REMOVE_LABELS:
                node.getparent().remove(node)

    @staticmethod
    def _resl_move_columns_first(arch, wanted):
        """Put the wanted columns first, in the given order."""
        first = next(arch.iter('field'), None)
        if first is None:
            return
        parent = first.getparent()
        by_name = {n.get('name'): n for n in parent.findall('field')}
        position = 0
        for name in wanted:
            node = by_name.get(name)
            if node is None:
                continue
            for attr in ('optional', 'column_invisible', 'invisible'):
                node.attrib.pop(attr, None)
            parent.remove(node)
            parent.insert(position, node)
            position += 1

    @api.model
    def _resl_slim_list(self, arch):
        grade = self._resl_grade_field()
        count = next((n for n in ('no_of_employee', 'employee_count')
                      if n in self._fields), None)
        self._resl_remove_extra_columns(arch, (grade, count, 'name'))
        # first columns: Job Position, Grade, Number of employees
        self._resl_move_columns_first(arch, [n for n in ('name', grade, count) if n])
