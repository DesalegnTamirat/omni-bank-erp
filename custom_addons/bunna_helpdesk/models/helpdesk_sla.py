# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import api, fields, models


class HelpdeskSla(models.Model):
    """Service Level Agreement (SLA) defining Service Delivery Time (SDT) between different organizations or Operating Units reporting to different Chief Officers."""

    _name = "helpdesk.sla"
    _inherit = ["helpdesk.agreement.mixin"]
    _description = "Service Level Agreement (SLA)"
    _order = "name"

    _attachment_field_name = "sla_attachment_ids"

    name = fields.Char(string="SLA Policy Name", required=True)
    sla_attachment_ids = fields.Many2many(
        comodel_name="ir.attachment",
        relation="helpdesk_sla_attachment_rel",
        column1="sla_id",
        column2="attachment_id",
        string="Signed SLA Document(s)",
        help="Upload signed SLA document(s) (Image, PDF, Word, or Excel only; stored as base64).",
    )

    @api.constrains("sla_attachment_ids", "signed_document")
    def _check_sla_documents(self):
        self._validate_and_encode_documents()

    # Compatibility fields preserved for Helpdesk Team inline rules, legacy records, and reporting
    team_id = fields.Many2one(
        comodel_name="helpdesk.ticket.team",
        string="Team",
        required=False,
        ondelete="cascade",
    )
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        related="team_id.company_id",
        store=True,
    )
    stage_id = fields.Many2one(
        comodel_name="helpdesk.ticket.stage",
        string="Reach Stage",
        required=False,
        help="The SLA is satisfied when the ticket reaches this stage (or any Resolved/Closed stage).",
    )
    tag_ids = fields.Many2many(
        comodel_name="helpdesk.ticket.tag",
        string="Tags",
        help="SLA applies only to tickets that have ALL of these tags. Leave empty to match any ticket.",
    )
    time_days = fields.Integer(string="Days", default=0)
    time_hours = fields.Integer(string="Hours", default=24)
    time_minutes = fields.Integer(string="Minutes", default=0)

    def _auto_init(self):
        cr = self.env.cr
        cr.execute(
            "SELECT 1 FROM information_schema.columns WHERE table_name = 'helpdesk_sla' AND column_name = 'target_hours'"
        )
        had_target_hours = bool(cr.fetchone())
        res = super()._auto_init()
        if not had_target_hours:
            cr.execute("""
                UPDATE helpdesk_sla
                SET delivery_time_unit = 'hours',
                    delivery_time_value = GREATEST(
                        COALESCE(time_days, 0) * 24.0
                        + COALESCE(time_hours, 0)
                        + COALESCE(time_minutes, 0) / 60.0,
                        0.0
                    ),
                    target_hours = GREATEST(
                        COALESCE(time_days, 0) * 24.0
                        + COALESCE(time_hours, 0)
                        + COALESCE(time_minutes, 0) / 60.0,
                        0.0
                    )
                WHERE COALESCE(time_days, 0) != 0
                   OR COALESCE(time_hours, 0) != 0
                   OR COALESCE(time_minutes, 0) != 0
            """)
        return res

    @staticmethod
    def _hours_to_dhm(hours_val):
        total_minutes = max(int(round(float(hours_val or 0.0) * 60.0)), 0)
        days, rem = divmod(total_minutes, 1440)
        hours, minutes = divmod(rem, 60)
        return days, hours, minutes

    def _sync_dhm_from_target_hours(self):
        for rec in self:
            days, hours, minutes = self._hours_to_dhm(rec.target_hours)
            if rec.time_days != days or rec.time_hours != hours or rec.time_minutes != minutes:
                rec.with_context(skip_sla_time_sync=True).write({
                    "time_days": days,
                    "time_hours": hours,
                    "time_minutes": minutes,
                })

    @api.model_create_multi
    def create(self, vals_list):
        dhm_provided_flags = []
        for vals in vals_list:
            self._autofill_agreement_vals(vals)
            has_dhm = any(k in vals for k in ("time_days", "time_hours", "time_minutes"))
            has_sdt = any(k in vals for k in ("delivery_time_value", "delivery_time_unit", "target_hours"))
            dhm_provided_flags.append(has_dhm and not has_sdt)
            if has_dhm and not has_sdt:
                hours = max(
                    float(vals.get("time_days") or 0) * 24.0
                    + float(vals.get("time_hours") or 0)
                    + float(vals.get("time_minutes") or 0) / 60.0,
                    0.0,
                )
                vals["delivery_time_unit"] = "hours"
                vals["delivery_time_value"] = hours
                vals["target_hours"] = hours
        records = super().create(vals_list)
        to_sync = records.browse([rec.id for rec, from_dhm in zip(records, dhm_provided_flags) if not from_dhm])
        if to_sync:
            to_sync._sync_dhm_from_target_hours()
        records._validate_and_encode_documents()
        return records

    def write(self, vals):
        if self.env.context.get("skip_doc_sync"):
            return super().write(vals)
        if self.env.context.get("skip_sla_time_sync"):
            return super().write(vals)
        if vals.get("sub_category_id"):
            self._autofill_agreement_vals(vals, existing=self)
        has_dhm = any(k in vals for k in ("time_days", "time_hours", "time_minutes"))
        has_sdt = any(k in vals for k in ("delivery_time_value", "delivery_time_unit", "target_hours"))
        res = super().write(vals)
        if has_dhm and not has_sdt:
            for rec in self:
                hours = max(
                    float(rec.time_days or 0) * 24.0
                    + float(rec.time_hours or 0)
                    + float(rec.time_minutes or 0) / 60.0,
                    0.0,
                )
                rec.with_context(skip_sla_time_sync=True).write({
                    "delivery_time_unit": "hours",
                    "delivery_time_value": hours,
                    "target_hours": hours,
                })
        elif has_sdt and not has_dhm:
            self._sync_dhm_from_target_hours()
        if any(k in vals for k in ("sla_attachment_ids", "signed_document", "signed_document_filename")):
            self._validate_and_encode_documents()
        if any(k in vals for k in ("service_id", "sub_category_id", "providing_team_id", "operating_unit_id", "sub_service_provider_coach_id")):
            for rec in self:
                clean_vals = {}
                if "team_id" not in vals and rec.team_id:
                    if not rec.operating_unit_id or rec.team_id.operating_unit_id != rec.operating_unit_id:
                        clean_vals["team_id"] = False
                if "stage_id" not in vals and rec.stage_id and not rec.stage_id.closed:
                    st_low = (rec.stage_id.name or "").strip().lower()
                    if st_low in ("new", "reopen"):
                        clean_vals["stage_id"] = False
                if clean_vals:
                    rec.with_context(skip_sla_time_sync=True, skip_doc_sync=True).write(clean_vals)
        return res

    def _get_deadline(self, start_dt):
        """Compute the SLA deadline from a start datetime."""
        self.ensure_one()
        if self.target_hours and self.target_hours > 0:
            return start_dt + timedelta(hours=self.target_hours)
        return start_dt + timedelta(
            days=self.time_days,
            hours=self.time_hours,
            minutes=self.time_minutes,
        )

    def _is_applicable(self, ticket):
        """Return True if this SLA applies to the given ticket."""
        self.ensure_one()
        if not self.active:
            return False
        has_ola_routing = bool(
            self.service_id
            or self.sub_category_id
            or self.providing_team_id
            or self.operating_unit_id
            or self.sub_service_provider_coach_id
        )
        has_scope = bool(has_ola_routing or self.team_id or self.tag_ids)
        if not has_scope:
            return False
        if self.team_id and not has_ola_routing and self.team_id != ticket.team_id:
            return False
        if int(ticket.priority or 0) < int(self.priority or 0):
            return False
        if self.tag_ids and not (self.tag_ids <= ticket.tag_ids):
            return False
        if self.service_id and ticket.service_id != self.service_id:
            return False
        if self.sub_category_id and ticket.service_sub_category_id != self.sub_category_id:
            return False
        if self.sub_service_provider_coach_id and ticket.sub_service_provider_coach_id != self.sub_service_provider_coach_id:
            return False
        if self.operating_unit_id or self.providing_team_id:
            direct_ou_ids = {
                ou.id
                for ou in (
                    ticket.operating_unit_id,
                    ticket.escalated_to_team_id.operating_unit_id if ticket.escalated_to_team_id else False,
                )
                if ou
            }
            all_ou_ids = set(direct_ou_ids) | {
                ou.id
                for ou in (
                    ticket.parent_operating_unit_id,
                    ticket.directorate_operating_unit_id,
                    ticket.operating_unit_id.parent_unit if ticket.operating_unit_id else False,
                )
                if ou
            }
            if self.operating_unit_id:
                if self.operating_unit_id == self.providing_team_id:
                    if self.operating_unit_id.id not in all_ou_ids:
                        return False
                elif self.operating_unit_id.id not in direct_ou_ids:
                    return False
            elif self.providing_team_id and self.providing_team_id.id not in all_ou_ids:
                return False
        return True


class HelpdeskSlaStatus(models.Model):
    _name = "helpdesk.sla.status"
    _description = "Helpdesk SLA Status"
    _order = "deadline ASC, sla_id"

    ticket_id = fields.Many2one(
        comodel_name="helpdesk.ticket",
        string="Ticket",
        required=True,
        ondelete="cascade",
        index=True,
    )
    sla_id = fields.Many2one(
        comodel_name="helpdesk.sla",
        string="SLA Policy",
        required=True,
        ondelete="cascade",
        index=True,
    )
    deadline = fields.Datetime(string="Deadline", readonly=True, index=True)
    reached_datetime = fields.Datetime(string="Reached On", readonly=True)
    status = fields.Selection(
        selection=[
            ("in_progress", "In Progress"),
            ("reached", "Reached"),
            ("failed", "Failed"),
        ],
        string="Status",
        compute="_compute_status",
        store=True,
        index=True,
    )

    @api.depends("deadline", "reached_datetime")
    def _compute_status(self):
        now = fields.Datetime.now()
        for rec in self:
            if rec.reached_datetime:
                rec.status = "reached"
            elif rec.deadline and now > rec.deadline:
                rec.status = "failed"
            else:
                rec.status = "in_progress"
