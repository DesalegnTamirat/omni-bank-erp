# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import UserError, ValidationError


class DisciplineSeverityLevel(models.Model):
    _name = 'discipline.severity.level'
    _description = 'Disciplinary Severity Level'
    _order = 'sequence, id'

    name = fields.Char(string='Severity Level Name', required=True)
    code = fields.Char(string='Level Code', required=True, help="Unique identifier, e.g. level_1, level_2")
    sequence = fields.Integer(string='Sequence / Rank', default=10, help="Lower number indicates higher severity")
    
    is_dismissal = fields.Boolean(string='Triggers Dismissal / Termination', default=False, help="Check if this severity level mandates dismissal")
    
    default_punishment_type = fields.Selection([
        ('dismissal', 'Dismissal / Separation'),
        ('demotion', 'Demotion to Lower Grade / Position'),
        ('final_warning_penalty', 'Final Warning + Penalty'),
        ('second_warning_penalty', 'Second Warning + Penalty'),
        ('first_warning_penalty', 'First Warning + Penalty'),
        ('verbal_warning', 'Recorded Verbal Warning'),
        ('custom', 'Custom Administrative Action'),
    ], string='Default Punishment Type', default='first_warning_penalty')

    default_penalty_percentage = fields.Float(string='Default Penalty Percentage (%)', default=0.0)
    default_fine_days = fields.Float(string='Default Salary Fine (Days)', default=0.0)

    default_non_managerial_penalty_pct = fields.Float(string='Default Non-Managerial Penalty (%)', default=0.0)
    default_non_managerial_fine_days = fields.Float(string='Default Non-Managerial Fine (Days)', default=0.0)
    
    default_managerial_penalty_pct = fields.Float(string='Default Managerial Penalty (%)', default=0.0)
    default_managerial_fine_days = fields.Float(string='Default Managerial Fine (Days)', default=0.0)

    default_reset_window_months = fields.Integer(string='Default Reset Window (Months)', default=3, help="Validity period in months before warning count resets")
    active_duration_days = fields.Integer(string='Active Duration (Days)', default=365, help="Number of days the penalty remains active for promotion/transfer ineligibility")

    default_approval_authority = fields.Selection([
        ('direct_manager', 'Direct Manager / Coach'),
        ('hr_manager', 'HR Manager / Directorate'),
        ('executive', 'Executive HR / Disciplinary Committee'),
        ('cpco', 'Chief People Officer (CPCO)'),
        ('ceo', 'Chief Executive Officer (CEO)'),
    ], string='Default Approval Authority', default='direct_manager')

    description = fields.Text(string='Description & Guidelines')
    active = fields.Boolean(default=True)

    _code_uniq = models.Constraint('unique(code)', 'The Severity Level Code must be unique!')

    def _auto_init(self):
        super()._auto_init()
        cr = self.env.cr
        for i in range(1, 6):
            code = f'level_{i}'
            xml_id = f'severity_level_{i}'
            cr.execute("SELECT id FROM discipline_severity_level WHERE code = %s LIMIT 1", (code,))
            row = cr.fetchone()
            if row:
                cr.execute("""
                    INSERT INTO ir_model_data (name, module, model, res_id, noupdate)
                    VALUES (%s, 'discipline_management', 'discipline.severity.level', %s, false)
                    ON CONFLICT (module, name) DO UPDATE SET res_id = EXCLUDED.res_id
                """, (xml_id, row[0]))

    @api.model
    def name_search(self, name='', domain=None, operator='ilike', limit=100):
        if name:
            domain = list(domain or []) + ['|', ('name', operator, name), ('code', operator, name)]
            records = self.search(domain, limit=limit)
            return [(rec.id, rec.name) for rec in records]
        return super().name_search(name=name, domain=domain, operator=operator, limit=limit)

    @api.model_create_multi
    def create(self, vals_list):
        if not (self.env.su or self.env.user.has_group('discipline_management.group_discipline_admin')):
            raise UserError(_('Unauthorized modification: Only HR Administrators can configure disciplinary severity levels.'))
        return super().create(vals_list)

    def write(self, vals):
        if not (self.env.su or self.env.user.has_group('discipline_management.group_discipline_admin')):
            raise UserError(_('Unauthorized modification: Only HR Administrators can edit disciplinary severity levels.'))
        return super().write(vals)
