# -*- coding: utf-8 -*-
"""Reporting support: resolution KPIs, resolution time, 5-level ratings."""
from odoo import api, fields, models

DONE_STAGE_NAMES = ("resolved", "closed", "done")
VOID_STAGE_NAMES = ("cancelled", "rejected")


class HelpdeskTicketReporting(models.Model):
    _inherit = "helpdesk.ticket"

    resolution_type = fields.Selection(
        selection=[
            ("first", "First Resolution"),
            ("second", "Second Resolution"),
            ("pending", "Pending"),
        ],
        string="Resolution Type",
        compute="_compute_resolution_type",
        store=True,
        index=True,
        help="First: resolved by the work unit that first received it (no escalation). "
        "Second: escalated to another work unit which resolved it. "
        "Pending: still In Progress or Escalated.",
    )
    resolution_hours = fields.Float(
        string="Resolution Time (hours)",
        compute="_compute_resolution_hours",
        store=True,
        aggregator="sum",
    )
    resolution_hours_avg = fields.Float(
        string="Avg Resolution Time (hours)",
        compute="_compute_resolution_hours",
        store=True,
        aggregator="avg",
    )
    report_reopened = fields.Integer(
        string="Reopened Cases", compute="_compute_report_counters", store=True
    )
    report_escalated = fields.Integer(
        string="Escalated Cases", compute="_compute_report_counters", store=True
    )

    @api.depends("is_reopened", "is_escalated", "escalation_level", "escalated_to_team_id")
    def _compute_report_counters(self):
        for t in self:
            t.report_reopened = 1 if t.is_reopened else 0
            t.report_escalated = 1 if (
                t.is_escalated or t.escalation_level or t.escalated_to_team_id
            ) else 0

    @api.depends("stage_id", "stage_id.name", "stage_id.closed", "is_escalated",
                 "escalation_level", "escalated_to_team_id", "escalation_date")
    def _compute_resolution_type(self):
        for t in self:
            stage = (t.stage_id.name or "").strip().lower()
            if stage in VOID_STAGE_NAMES:
                t.resolution_type = False
                continue
            done = t.stage_id.closed or stage in DONE_STAGE_NAMES
            if not done:
                t.resolution_type = "pending"
                continue
            escalated = bool(
                t.escalation_date or t.escalated_to_team_id or t.escalation_level
            )
            t.resolution_type = "second" if escalated else "first"

    @api.depends("closed_date", "create_date")
    def _compute_resolution_hours(self):
        for t in self:
            if t.closed_date and t.create_date:
                hours = max((t.closed_date - t.create_date).total_seconds() / 3600.0, 0.0)
            else:
                hours = 0.0
            t.resolution_hours = hours
            t.resolution_hours_avg = hours

    @api.model
    def get_resolution_kpis(self, date_from=None, date_to=None, domain=None):
        """KPI cards for the dashboard: totals and first/second/pending %."""
        domain = list(domain or [])
        if date_from:
            domain.append(("create_date", ">=", f"{date_from} 00:00:00"))
        if date_to:
            domain.append(("create_date", "<=", f"{date_to} 23:59:59"))
        groups = self._read_group(domain, ["resolution_type"], ["__count"])
        counts = {rtype or "none": cnt for rtype, cnt in groups}
        total = sum(counts.values())

        def pct(key):
            return round(counts.get(key, 0) * 100.0 / total, 1) if total else 0.0

        return {
            "total": total,
            "first": counts.get("first", 0),
            "second": counts.get("second", 0),
            "pending": counts.get("pending", 0),
            "first_pct": pct("first"),
            "second_pct": pct("second"),
            "pending_pct": pct("pending"),
        }

    def write(self, vals):
        res = super().write(vals)
        if "stage_id" in vals:
            # Once a ticket is resolved/closed, link the best matching KB article.
            Article = self.env["helpdesk.knowledge.article"]
            for t in self.filtered(lambda r: not r.kb_article_id and r.resolution_type in ("first", "second")):
                article = Article._find_for_ticket(t)
                if article:
                    t.kb_article_id = article.id
        return res


class RatingRating(models.Model):
    _inherit = "rating.rating"

    rating_level = fields.Selection(
        selection=[
            ("excellent", "Excellent"),
            ("good", "Good"),
            ("average", "Average"),
            ("poor", "Poor"),
            ("very_poor", "Very Poor"),
        ],
        string="Rating Level",
        compute="_compute_helpdesk_rating_fields",
        store=True,
        index=True,
    )
    rating_score = fields.Float(
        string="Avg Rating (1-5)",
        compute="_compute_helpdesk_rating_fields",
        store=True,
        aggregator="avg",
    )
    helpdesk_service_id = fields.Many2one(
        "helpdesk.service", string="Service",
        compute="_compute_helpdesk_rating_fields", store=True, index=True,
    )
    helpdesk_channel_type = fields.Selection(
        selection=lambda self: self.env["helpdesk.ticket"]._fields["channel_type"].selection,
        string="Channel",
        compute="_compute_helpdesk_rating_fields", store=True, index=True,
    )
    helpdesk_provider_id = fields.Many2one(
        "operating.unit", string="Service Provider",
        compute="_compute_helpdesk_rating_fields", store=True, index=True,
    )

    @api.depends("rating", "res_model", "res_id")
    def _compute_helpdesk_rating_fields(self):
        ids = [r.res_id for r in self if r.res_model == "helpdesk.ticket" and r.res_id]
        tickets = {t.id: t for t in self.env["helpdesk.ticket"].sudo().browse(ids).exists()}
        levels = {5: "excellent", 4: "good", 3: "average", 2: "poor", 1: "very_poor"}
        for r in self:
            score = int(round(r.rating or 0))
            r.rating_level = levels.get(score)
            r.rating_score = float(score) if score else 0.0
            t = tickets.get(r.res_id) if r.res_model == "helpdesk.ticket" else None
            r.helpdesk_service_id = t.service_id if t else False
            r.helpdesk_channel_type = t.channel_type if t else False
            r.helpdesk_provider_id = t.operating_unit_id if t else False
