# -*- coding: utf-8 -*-

from odoo import api, fields, models


class OperatingUnitJobPosition(models.Model):
    _inherit = "operating.unit.job.position"

    exceptional_approved_count = fields.Integer(
        string="Exceptional Approved",
        compute="_compute_exceptional_approved_count",
        help="Approved mid-year Exceptional Workforce Request headcount from PBMS for this position and work unit.",
    )
    exceptional_vacant_count = fields.Integer(
        string="Vacant Positions",
        compute="_compute_exceptional_approved_count",
        help="Unfilled vacant posts from approved PBMS Exceptional Workforce Requests for this position and work unit.",
    )

    def _compute_exceptional_approved_count(self):
        """Compute approved and remaining vacant PBMS exceptional workforce headcount per (work unit, job position)."""
        ExcReq = self.env.get("pbms.exceptional.workforce.request")
        if ExcReq is None or not self:
            for rec in self:
                rec.exceptional_approved_count = 0
                rec.exceptional_vacant_count = 0
            return

        ou_ids = self.mapped("operating_unit_id").ids
        job_ids = self.mapped("job_position_id").ids
        counts = {}
        if ou_ids and job_ids:
            approved_reqs = ExcReq.sudo().search([
                ("state", "=", "approved"),
                ("operating_unit_id", "in", ou_ids),
                ("job_id", "in", job_ids),
            ])
            for req in approved_reqs:
                key = (req.operating_unit_id.id, req.job_id.id)
                counts[key] = counts.get(key, 0) + int(round(req.headcount or 0))

        for rec in self:
            key = (rec.operating_unit_id.id, rec.job_position_id.id)
            exc_approved = counts.get(key, 0)
            rec.exceptional_approved_count = exc_approved
            base_plus_plan = (rec.baseline_count or 0) + (rec.approved_plan_count or 0)
            surplus_active = max(0, (rec.active_employee_count or 0) - base_plus_plan)
            rec.exceptional_vacant_count = max(0, exc_approved - surplus_active)
