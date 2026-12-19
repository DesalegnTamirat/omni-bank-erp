# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
from odoo.tools.sql import table_exists


class ActingSequenceRule(models.Model):
    _name = 'acting.sequence.rule'
    _description = 'Acting Sequence Grade Rule'
    _order = 'sequence asc, source_grade_rank asc, id asc'
    _rec_name = 'name'

    sequence = fields.Integer(string='Sequence', default=10)
    active = fields.Boolean(string='Active', default=True)
    name = fields.Char(
        string='Rule Summary',
        compute='_compute_name',
        store=True,
    )
    source_grade_id = fields.Many2one(
        'employee.grade',
        string='Current / Substantive Grade',
        required=True,
        ondelete='cascade',
        index=True,
        help="Substantive job grade held by the acting candidate.",
    )
    source_grade_rank = fields.Integer(
        string='Grade Level',
        compute='_compute_source_grade_rank',
        store=True,
    )
    target_grade_ids = fields.Many2many(
        'employee.grade',
        'acting_sequence_rule_target_grade_rel',
        'rule_id',
        'target_grade_id',
        string='Allowed Acting Grades',
        help="Vacant / acting position grades that employees in the Current Grade are allowed to act in.",
    )
    notes = fields.Text(string='Policy Notes')

    @api.depends('source_grade_id', 'source_grade_id.grade_code')
    def _compute_source_grade_rank(self):
        for rec in self:
            rec.source_grade_rank = (
                rec.source_grade_id.get_grade_level_num()
                if rec.source_grade_id and hasattr(rec.source_grade_id, 'get_grade_level_num')
                else 0
            )

    @api.depends(
        'source_grade_id',
        'source_grade_id.grade_name',
        'source_grade_id.grade_code',
        'target_grade_ids',
        'target_grade_ids.grade_name',
        'target_grade_ids.grade_code',
    )
    def _compute_name(self):
        for rec in self:
            src_label = (
                rec.source_grade_id.grade_code or rec.source_grade_id.grade_name
                if rec.source_grade_id else _('Unassigned')
            )
            if rec.target_grade_ids:
                sorted_targets = rec.target_grade_ids.sorted(
                    key=lambda g: (g.get_grade_level_num() if hasattr(g, 'get_grade_level_num') else 0, g.id or 0)
                )
                tgt_labels = ', '.join((g.grade_code or g.grade_name or '') for g in sorted_targets)
            else:
                tgt_labels = _('None')
            rec.name = f"{src_label} -> {tgt_labels}"

    @api.constrains('source_grade_id', 'active')
    def _check_unique_active_source_grade(self):
        for rec in self:
            if not rec.active or not rec.source_grade_id:
                continue
            dup = self.search([
                ('id', '!=', rec.id),
                ('source_grade_id', '=', rec.source_grade_id.id),
                ('active', '=', True),
            ], limit=1)
            if dup:
                raise ValidationError(_(
                    "An active Acting Sequence Rule already exists for Current Grade '%s'."
                ) % (rec.source_grade_id.display_name or rec.source_grade_id.grade_name))

    @api.model
    def _register_hook(self):
        super()._register_hook()
        try:
            with self.env.cr.savepoint(flush=False):
                self.env.cr.execute("SELECT pg_try_advisory_xact_lock(hashtext('hr_emp_custom_acting_rules'))")
                if not self.env.cr.fetchone()[0]:
                    return
                self._seed_default_acting_sequence_rules_once()
        except Exception:
            pass

    @api.model
    def _seed_default_acting_sequence_rules_once(self):
        """Seed initial 1-to-4 grade progression rules once so existing behavior is preserved and editable."""
        if not table_exists(self.env.cr, 'acting_sequence_rule'):
            return
        if not table_exists(self.env.cr, 'acting_sequence_rule_target_grade_rel'):
            return
        ICP = self.env['ir.config_parameter'].sudo()
        flag_key = 'hr_employee_custom.acting_sequence_rules_seeded_v1'
        if ICP.get_param(flag_key):
            return
        if self.sudo().with_context(active_test=False).search_count([]) > 0:
            ICP.set_param(flag_key, '1')
            return

        grades = self.env['employee.grade'].sudo().search([('active', '=', True)])
        ranked = sorted(
            grades,
            key=lambda g: (g.get_grade_level_num() if hasattr(g, 'get_grade_level_num') else 0, g.id),
        )
        seq = 10
        for src in ranked:
            src_lvl = src.get_grade_level_num() if hasattr(src, 'get_grade_level_num') else 0
            if src_lvl <= 0:
                continue
            targets = [
                g.id for g in ranked
                if 1 <= ((g.get_grade_level_num() if hasattr(g, 'get_grade_level_num') else 0) - src_lvl) <= 4
            ]
            self.sudo().create({
                'sequence': seq,
                'source_grade_id': src.id,
                'target_grade_ids': [(6, 0, targets)],
            })
            seq += 10
        ICP.set_param(flag_key, '1')
