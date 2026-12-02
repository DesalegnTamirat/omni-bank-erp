# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import UserError, ValidationError


class EdsPmsGapImport(models.TransientModel):
    """Direct PMS Performance Appraisal Gap Ingestion Wizard for TNA Cycles.

    Pulls low performance scores and developmental recommendations directly
    from confirmed/accepted Tier 3 Appraisals in the Performance Management
    module into TNA entries without manual data entry or CSV uploads.
    """
    _name = 'eds.pms.gap.import'
    _description = 'Pull Performance Appraisal Gaps from PMS'

    cycle_id = fields.Many2one('eds.tna.cycle', string='Target TNA Cycle', required=True)
    fiscal_year_id = fields.Many2one(
        'performance.fiscal.year',
        string='Fiscal Year (Optional Filter)',
        help='Optionally limit PMS gap ingestion to appraisals within a specific fiscal year.'
    )
    appraisal_period_id = fields.Many2one(
        'appraisal.period',
        string='Appraisal Period (Optional Filter)',
        help='Optionally limit PMS gap ingestion to a specific appraisal period (e.g. Q1, Q2, Semi-Annual, Annual).'
    )
    max_score_threshold = fields.Float(
        string='Default Measurement Gap Threshold (%)',
        default=75.0,
        required=True,
        help='Include an individual measurement below this threshold even when no course mapping exists. '
             'Mapped courses use their configured gap threshold.'
    )
    state_filter = fields.Selection([
        ('confirmed', 'Confirmed Appraisals Only'),
        ('all_evaluated', 'All Evaluated (Notified / Accepted / Confirmed)'),
    ], string='Appraisal State', default='all_evaluated', required=True)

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
    scanned_count = fields.Integer(string='Appraisals Scanned', readonly=True)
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

    def action_pull_pms_gaps(self):
        """Launch batched PMS gap ingestion in a background thread."""
        self.ensure_one()
        if self.ingestion_done:
            raise ValidationError(_("This ingestion has already been completed. Close this result and open a new pull to run again."))
        if self.cycle_id.state not in ('draft', 'collecting'):
            raise ValidationError(_("PMS gaps can only be pulled into a draft or collecting TNA cycle."))
        if 't3.appraisal' not in self.env:
            raise UserError(_("Performance Management (PMS) module is not installed."))

        fy_id = self.fiscal_year_id.id if self.fiscal_year_id else False
        period_id = self.appraisal_period_id.id if self.appraisal_period_id else False
        threshold = self.max_score_threshold
        state_filter = self.state_filter
        ou_id = self.operating_unit_id.id if self.operating_unit_id else False
        dept_id = self.department_id.id if self.department_id else False

        def _job(new_env, cycle_rec):
            _scanned, created, _skipped = cycle_rec._ingest_pms_gaps(
                fiscal_year_id=fy_id,
                appraisal_period_id=period_id,
                max_score_threshold=threshold,
                state_filter=state_filter,
                operating_unit_id=ou_id,
                department_id=dept_id,
            )
            return _("%d PMS gaps added.") % created

        return self.cycle_id._launch_gap_pull_async(
            'pms',
            _job,
            _('PMS Gap Pull Started'),
            _("Pulling PMS performance gaps in the background. You can continue working and refresh the cycle to see progress."),
        )

    def _return_view(self):
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'eds.pms.gap.import',
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
        }
