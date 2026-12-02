# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError


class EdsCompetencyGapImport(models.TransientModel):
    """Direct Competency Gap Ingestion Wizard for TNA Cycles.

    Pulls assessed gaps from finalized (closed) Competency Assessment Cycles
    in the Competency Management module directly into TNA entries without CSV uploads.
    """
    _name = 'eds.competency.gap.import'
    _description = 'Pull Competency Gaps from Closed Assessment Cycle'

    cycle_id = fields.Many2one('eds.tna.cycle', string='Target TNA Cycle', required=True)
    competency_cycle_id = fields.Many2one(
        'competency.assessment.cycle',
        string='Closed Competency Assessment Cycle',
        required=True,
        domain="[('state', '=', 'closed')]",
        help='Only finalized and closed competency assessment cycles can be ingested into TNA.'
    )
    min_gap = fields.Integer(
        string='Minimum Level Gap',
        default=1,
        required=True,
        help='Gap = required proficiency level minus current proficiency level. '
             'For example, current level 2 and required level 4 gives a gap of 2. '
             'Use 1 to include all positive gaps, or 2 to include gaps of at least two levels.'
    )

    @api.constrains('min_gap')
    def _check_min_gap(self):
        for wizard in self:
            if wizard.min_gap < 1:
                raise ValidationError(_('Minimum Level Gap must be at least 1. A zero or negative value is not a development gap.'))
    operating_unit_id = fields.Many2one(
        'operating.unit',
        string='Operating Unit (Optional Filter)',
        help='Optionally limit gap ingestion to employees in a specific operating unit.'
    )
    department_id = fields.Many2one(
        'hr.department',
        string='Department (Optional Filter)',
        help='Optionally limit gap ingestion to employees in a specific department.'
    )
    result_log = fields.Text(string='Ingestion Summary', readonly=True)
    ingestion_done = fields.Boolean(readonly=True)
    scanned_count = fields.Integer(string='Gaps Matched', readonly=True)
    created_count = fields.Integer(string='Needs Created', readonly=True)
    skipped_count = fields.Integer(string='Already Present', readonly=True)

    @api.onchange('operating_unit_id')
    def _onchange_operating_unit_id(self):
        if self.operating_unit_id and self.department_id and self.department_id.operating_unit_id != self.operating_unit_id:
            self.department_id = False
        dept_domain = self.env['eds.hr.compat'].get_department_domain(self.operating_unit_id)
        return {'domain': {'department_id': dept_domain}}

    @api.onchange('department_id')
    def _onchange_department_id(self):
        if self.department_id and self.department_id.operating_unit_id and not self.operating_unit_id:
            self.operating_unit_id = self.department_id.operating_unit_id

    def action_pull_competency_gaps(self):
        """Launch batched competency gap ingestion in a background thread."""
        self.ensure_one()
        self._check_min_gap()
        if self.ingestion_done:
            raise ValidationError(_("This ingestion has already been completed. Close this result and open a new pull to run again."))
        if self.cycle_id.state not in ('draft', 'collecting'):
            raise ValidationError(_("Competency gaps can only be pulled into a draft or collecting TNA cycle."))
        if not self.competency_cycle_id:
            raise ValidationError(_("Please select a closed Competency Assessment Cycle."))
        if self.competency_cycle_id.state != 'closed':
            raise ValidationError(_("Only closed competency cycles can be ingested into TNA."))

        comp_cycle_id = self.competency_cycle_id.id
        comp_cycle_name = self.competency_cycle_id.name
        min_gap = self.min_gap
        ou_id = self.operating_unit_id.id if self.operating_unit_id else False
        dept_id = self.department_id.id if self.department_id else False

        def _job(new_env, cycle_rec):
            comp_cycle = new_env['competency.assessment.cycle'].sudo().browse(comp_cycle_id)
            _scanned, created, _skipped = cycle_rec._ingest_competency_gaps(
                comp_cycle,
                min_gap=min_gap,
                operating_unit_id=ou_id,
                department_id=dept_id,
            )
            return _("%d competency gaps added.") % created

        return self.cycle_id._launch_gap_pull_async(
            'competency',
            _job,
            _('Competency Gap Pull Started'),
            _("Pulling competency gaps from '%s' in the background. You can continue working and refresh the cycle to see progress.") % comp_cycle_name,
        )

    def _return_view(self):
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'eds.competency.gap.import',
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
        }
