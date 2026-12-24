# -*- coding: utf-8 -*-
"""Knowledge Base hierarchy:
Service Provider > Sub-service Provider > Service > Sub-service,
plus duplicate-solution detection and ticket-to-article matching."""
import hashlib
import re

from odoo import api, fields, models, _


class HelpdeskKnowledgeArticleHierarchy(models.Model):
    _inherit = "helpdesk.knowledge.article"

    service_provider_id = fields.Many2one(
        "operating.unit", string="Service Provider",
        compute="_compute_provider_hierarchy", store=True, index=True,
        help="Directorate / top-level unit that provides the service.",
    )
    sub_service_provider_id = fields.Many2one(
        "operating.unit", string="Sub-Service Provider",
        compute="_compute_provider_hierarchy", store=True, index=True,
        help="Division / operation unit under the Service Provider.",
    )
    hierarchy_path = fields.Char(
        string="Hierarchy", compute="_compute_provider_hierarchy", store=True,
    )
    duplicate_key = fields.Char(
        compute="_compute_duplicate_key", store=True, index=True,
        help="Hash of the normalised solution text; equal keys mean the same solution.",
    )
    duplicate_count = fields.Integer(
        string="Same Solution Articles", compute="_compute_duplicate_count",
    )

    @api.depends("service_id", "service_id.operating_unit_id", "service_id.operating_unit_id.parent_unit", "operating_unit_id",
                 "sub_category_id", "service_family_id")
    def _compute_provider_hierarchy(self):
        for rec in self:
            ou = (rec.service_id.operating_unit_id
                  or rec.service_family_id.operating_unit_id
                  or rec.operating_unit_id)
            parent = ou.parent_unit if ou and ou.parent_unit and ou.parent_unit != ou else False
            rec.service_provider_id = parent or ou or False
            rec.sub_service_provider_id = ou if parent else False
            parts = [
                rec.service_provider_id.name,
                rec.sub_service_provider_id.name,
                rec.service_id.name,
                rec.sub_category_id.name,
            ]
            rec.hierarchy_path = " > ".join(p for p in parts if p)

    @api.depends("agent_response", "content")
    def _compute_duplicate_key(self):
        for rec in self:
            text = re.sub(r"\s+", " ", (rec.agent_response or "").strip().lower())
            rec.duplicate_key = hashlib.sha256(text.encode("utf-8")).hexdigest() if len(text) >= 20 else False

    def init(self):
        super().init()
        # Migrate any existing stored legacy hashes (e.g. 32-char MD5) to 64-char SHA-256
        legacy_articles = self.sudo().search([
            ("duplicate_key", "!=", False),
        ]).filtered(lambda a: len(a.duplicate_key or "") != 64)
        if legacy_articles:
            legacy_articles._compute_duplicate_key()
            legacy_articles.flush_recordset(["duplicate_key"])

    def _compute_duplicate_count(self):
        keys = [k for k in self.mapped("duplicate_key") if k]
        counts = {}
        if keys:
            for key, cnt in self._read_group(
                [("duplicate_key", "in", keys), ("state", "!=", "archived")],
                ["duplicate_key"], ["__count"],
            ):
                counts[key] = cnt
        for rec in self:
            rec.duplicate_count = max(counts.get(rec.duplicate_key, 1) - 1, 0) if rec.duplicate_key else 0

    def action_find_duplicates(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Articles with the same solution"),
            "res_model": self._name,
            "view_mode": "list,form",
            "domain": [("duplicate_key", "=", self.duplicate_key)],
        }

    @api.model
    def action_duplicate_report(self):
        """Groups of articles that share an identical solution (merge candidates)."""
        groups = self._read_group(
            [("duplicate_key", "!=", False), ("state", "!=", "archived")],
            ["duplicate_key"], ["__count"], having=[("__count", ">", 1)],
        )
        keys = [k for k, _cnt in groups]
        return {
            "type": "ir.actions.act_window",
            "name": _("Duplicate Knowledge Articles"),
            "res_model": self._name,
            "view_mode": "list,form",
            "domain": [("duplicate_key", "in", keys)],
            "context": {"group_by": ["duplicate_key"]},
        }

    @api.model
    def _find_for_ticket(self, ticket):
        """Best published article for a ticket: sub-service first, then service,
        then family, preferring the ticket's own service provider."""
        base = [("state", "=", "published")]
        provider = ticket.parent_operating_unit_id or ticket.operating_unit_id
        steps = []
        if ticket.service_sub_category_id:
            steps.append([("sub_category_id", "=", ticket.service_sub_category_id.id)])
        if ticket.service_id:
            steps.append([("service_id", "=", ticket.service_id.id)])
        if ticket.service_family_id:
            steps.append([("service_family_id", "=", ticket.service_family_id.id)])
        for step in steps:
            if provider:
                match = self.search(base + step + [("service_provider_id", "=", provider.id)], limit=1)
                if match:
                    return match
            match = self.search(base + step, limit=1)
            if match:
                return match
        return self.browse()
