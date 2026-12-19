# -*- coding: utf-8 -*-
import re
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError
from .hr_wage_history import round_half_up_wage

ROMAN_VALUES = [
    (1000, 'M'), (900, 'CM'), (500, 'D'), (400, 'CD'),
    (100, 'C'), (90, 'XC'), (50, 'L'), (40, 'XL'),
    (10, 'X'), (9, 'IX'), (5, 'V'), (4, 'IV'), (1, 'I'),
]


def int_to_roman(num):
    result = []
    for value, symbol in ROMAN_VALUES:
        count, num = divmod(num, value)
        result.append(symbol * count)
    return ''.join(result)


def roman_to_int(s):
    values = {'I': 1, 'V': 5, 'X': 10, 'L': 50, 'C': 100, 'D': 500, 'M': 1000}
    total = 0
    prev = 0
    for ch in reversed(s.upper()):
        val = values.get(ch, 0)
        total += -val if val < prev else val
        prev = max(prev, val)
    return total


class HrEmployeeGrade(models.Model):
    _name = 'employee.grade'
    _description = 'Employee Grade'
    _rec_name = "grade_name"

    active = fields.Boolean(default=True)

    # grade_code = fields.Char("Grade Code")
    grade_code = fields.Char("Grade Code", default=lambda self: self._default_grade_code())

    grade_name = fields.Char("Grade Name", default=lambda self: self._default_grade_name())

    parent_grade = fields.Char("Parent Grade")

    grade_level = fields.Selection(
        [
            ('junior', 'Junior'),
            ('senior', 'Senior'),
        ],
        string="Grade Level",
        default='junior',
    )
    category = fields.Many2one('employee.category', string='Category'
                               )
    # manager=fields.Boolean(string='Manager')
    # non_manager=fields.Boolean(string='Non Manager')

    salary_structure = fields.Many2one('hr.payroll.structure', 'Salary Structure')
    base_salary = fields.Float("Base Salary", digits=(16, 0))
    salary_factor = fields.Float("Salary Factor", digits=(16, 3), default=1.000)
    # start_date = fields.Date("Start Date")
    start_date = fields.Date("Start Date", default=fields.Date.context_today)
    # end_date = fields.Date("End Date")
    end_date = fields.Date(
        "End Date",
        default=lambda self: fields.Date.from_string('2099-12-31'),
    )

    increment_id = fields.One2many(
        'employee.grade.increment', 'grade_id',
        string='Increments',
    )

    def get_grade_level_num(self):
        """Returns integer rank of the grade code (e.g. I->1, VI->6, VII->7, VIII->8, etc.)."""
        self.ensure_one()
        if not self.grade_code:
            return 0
        match = re.match(r'^([IVXLCDM]+)', self.grade_code.strip().upper())
        if match:
            return roman_to_int(match.group(1))
        return 0

    def is_eligible_acting_grade(self, target_grade):
        """Return True if target_grade is allowed by the configured Acting Sequence Rules."""
        self.ensure_one()
        if not target_grade:
            return False
        return target_grade in self.get_allowed_acting_grades()

    def get_allowed_acting_grades(self):
        """Return employee.grade recordset of grades this grade can act in from acting.sequence.rule."""
        self.ensure_one()
        if 'acting.sequence.rule' in self.env:
            Rule = self.env['acting.sequence.rule'].sudo()
            active_rule = Rule.search([
                ('source_grade_id', '=', self.id),
                ('active', '=', True),
            ], limit=1)
            if active_rule:
                return active_rule.target_grade_ids.filtered(lambda g: g.active)
            # Only fall back to legacy 1..4 rule when no rules have been configured at all
            if Rule.with_context(active_test=False).search_count([]) > 0:
                return self.browse()
        curr_lvl = self.get_grade_level_num()
        if curr_lvl <= 0:
            return self.browse()
        all_grades = self.search([])
        return all_grades.filtered(lambda g: 1 <= (g.get_grade_level_num() - curr_lvl) <= 4)

    def format_acting_sequence_message(self, target_grade, emp_name='', pos_name=''):
        """Build a dynamic policy violation message from the configured acting sequence rules."""
        self.ensure_one()
        curr_code = self.grade_name or self.grade_code or ''
        tgt_code = (target_grade.grade_name or target_grade.grade_code) if target_grade else ''
        curr_num = self.get_grade_level_num()
        tgt_num = target_grade.get_grade_level_num() if target_grade else 0
        allowed = self.get_allowed_acting_grades().sorted(
            key=lambda g: (g.get_grade_level_num(), g.id or 0)
        )
        if allowed:
            allowed_str = ', '.join((g.grade_name or g.grade_code or '') for g in allowed)
            rule_hint = _("Configured allowed acting grade(s) for %(curr)s: %(allowed)s.") % {
                'curr': curr_code,
                'allowed': allowed_str,
            }
        else:
            rule_hint = _("No acting target grades are currently configured for %(curr)s under Acting Sequence Rules.") % {
                'curr': curr_code,
            }
        pos_part = _(" '%s'") % pos_name if pos_name else ""
        return _(
            "Invalid Acting Assignment Sequence!\n\n"
            "Employee '%(emp)s' has substantive Grade %(curr)s (Level %(cl)s), "
            "which cannot act in vacant position%(pos_part)s Grade %(tgt)s (Level %(tl)s).\n\n"
            "%(rule_hint)s"
        ) % {
            'emp': emp_name or '',
            'curr': curr_code,
            'cl': curr_num,
            'pos_part': pos_part,
            'tgt': tgt_code,
            'tl': tgt_num,
            'rule_hint': rule_hint,
        }

    @api.constrains('base_salary')
    def _check_base_salary(self):
        for record in self:
            if record.base_salary <= 0:
                raise ValidationError(_("Base Salary must be greater than zero."))

    @api.constrains('salary_factor')
    def _check_salary_factor(self):
        for record in self:
            if record.salary_factor <= 1:
                raise ValidationError(_("Salary Factor must be greater than 1."))

    @api.model
    def _default_grade_name(self):
        code = self._default_grade_code()
        return f"Grade {code}"

    @api.constrains('grade_code')
    def _check_unique_code(self):
        for rec in self:
            if rec.grade_code:
                existing = self.search([
                    ('id', '!=', rec.id),
                    ('grade_code', '=ilike', rec.grade_code)
                ], limit=1)
                if existing:
                    raise ValidationError(f"The Grade Code '{rec.grade_code}' already exists.")

    @api.constrains('grade_name')
    def _check_name_is_alphabetic(self):
        for record in self:
            if record.grade_name and not re.search(r'[a-zA-Z]', record.grade_name):
                raise ValidationError("Grade Name must contain letters. Pure numbers are not allowed.")

    # @api.constrains('grade_code')
    # def _check_grade_code_length(self):
    #     for record in self:
    #         if record.grade_code and len(record.grade_code) < 2:
    #             raise ValidationError("Grade Code must be at least 2 characters long.")

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.context.get('in_generate_increments'):
            return super().create(vals_list)
        cleaned = []
        for vals in vals_list:
            v = dict(vals)
            if 'base_salary' in v and v['base_salary'] not in (None, False):
                v['base_salary'] = round_half_up_wage(v['base_salary'])
            cleaned.append(v)
        records = super().create(cleaned)
        records.with_context(in_generate_increments=True)._generate_increments()
        return records

    def write(self, vals):
        if self.env.context.get('in_generate_increments'):
            return super().write(vals)
        if 'base_salary' in vals and vals['base_salary'] not in (None, False):
            vals = dict(vals, base_salary=round_half_up_wage(vals['base_salary']))
        res = super().write(vals)
        if 'base_salary' in vals or 'salary_factor' in vals:
            self.with_context(in_generate_increments=True)._generate_increments()
        return res

    def _generate_increments(self):
        """(Re)builds the single increment row per grade, with all 10
        steps stored as columns instead of separate records.
        increment 1 = round_half_up(base_salary * salary_factor)
        increment n = round_half_up(increment (n-1) * salary_factor)
        """
        Increment = self.env['employee.grade.increment']
        for rec in self:
            rec.increment_id.unlink()
            if not rec.base_salary or not rec.salary_factor:
                continue
            amount = round_half_up_wage(rec.base_salary)
            vals = {'grade_id': rec.id}
            for seq in range(1, 11):
                amount = round_half_up_wage(amount * rec.salary_factor)
                vals[f'amount_{seq}'] = amount
            Increment.create(vals)

    def action_save_grade(self):
        self.ensure_one()
        self._generate_increments()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': 'Saved Successfully',
                'message': f"Employee Grade '{self.grade_name}' has been saved.",
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            }
        }

    def action_archive_grade(self):
        name = self.grade_name
        self.write({'active': False})
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': 'Archived',
                'message': f"Employee Grade '{name}' has been archived successfully.",
                'type': 'warning',
                'sticky': False,
                'next': {
                    'type': 'ir.actions.act_window',
                    'name': 'Employee Grades',
                    'res_model': 'employee.grade',
                    'view_mode': 'list,form',
                    'views': [(False, 'list'), (False, 'form')],
                    'target': 'current',
                },
            }
        }

    @api.model
    def _default_grade_code(self):
        """Finds the highest roman-numeral prefix currently in use
        (ignoring any postfix like '-A') and returns the next one up.
        e.g. existing codes III, IV, V-A -> next default is VI.
        """
        records = self.search([], order='id desc', limit=200)
        highest = 0
        roman_pattern = re.compile(r'^([IVXLCDM]+)')
        for rec in records:
            if not rec.grade_code:
                continue
            match = roman_pattern.match(rec.grade_code.upper())
            if match:
                try:
                    value = roman_to_int(match.group(1))
                    highest = max(highest, value)
                except Exception:
                    continue
        return int_to_roman(highest + 1)


class HrEmployeeGradeIncrement(models.Model):
    _name = 'employee.grade.increment'
    _description = 'Employee Grade Increment Row'

    _unique_grade_increment = models.Constraint(
        'unique(grade_id)',
        'Each Employee Grade can only have one Increment row.',
    )

    grade_id = fields.Many2one(
        'employee.grade', string='Grade',
        required=True, ondelete='cascade',
    )
    amount_1 = fields.Float("Increment 1", digits=(16, 0))
    amount_2 = fields.Float("Increment 2", digits=(16, 0))
    amount_3 = fields.Float("Increment 3", digits=(16, 0))
    amount_4 = fields.Float("Increment 4", digits=(16, 0))
    amount_5 = fields.Float("Increment 5", digits=(16, 0))
    amount_6 = fields.Float("Increment 6", digits=(16, 0))
    amount_7 = fields.Float("Increment 7", digits=(16, 0))
    amount_8 = fields.Float("Increment 8", digits=(16, 0))
    amount_9 = fields.Float("Increment 9", digits=(16, 0))
    amount_10 = fields.Float("Increment 10", digits=(16, 0))


# Adds grade_id to hr.employee
class HrEmployeeGradeAssignment(models.Model):
    _inherit = 'hr.employee'

    grade_id = fields.Many2one(
        'employee.grade',
        string='Employee Grade',
        related='job_grade',
        store=True,
        readonly=False
    )


class HrEmployeePublicGradeAssignment(models.Model):
    _inherit = 'hr.employee.public'

    grade_id = fields.Many2one(
        'employee.grade',
        string='Employee Grade',
        readonly=True
    )
