# -*- coding: utf-8 -*-
"""Hierarchical display of Responsible Operating Units (helpdesk.ticket.team).

Problem: the Responsible Operating Unit dropdown showed one flat list.
Fix: expose a unit level (Head Office / District / Branch), the depth in the
tree, parent-first ordering and an indented display name, enabled through the
context keys ``hierarchical_order`` and ``hierarchical_display``.
"""
from markupsafe import Markup, escape

from odoo import api, fields, models, _

INDENT = "\u00a0\u00a0\u00a0\u00a0"  # four non-breaking spaces per level


class HelpdeskTicketTeamHierarchy(models.Model):
    _inherit = "helpdesk.ticket.team"

    unit_level = fields.Selection(
        selection=[
            ("head_office", "Head Office"),
            ("district", "District"),
            ("branch", "Branch"),
        ],
        string="Unit Level",
        compute="_compute_unit_level",
        store=True,
        index=True,
    )
    hierarchy_depth = fields.Integer(
        string="Hierarchy Depth",
        compute="_compute_hierarchy_depth",
        store=True,
    )
    child_team_ids = fields.One2many(
        comodel_name="helpdesk.ticket.team",
        inverse_name="parent_id",
        string="Sub Units",
    )
    members_directory = fields.Html(
        string="Sub Units & Members",
        compute="_compute_members_directory",
        sanitize=False,
    )

    @api.depends("team_tier", "operating_unit_id", "name")
    def _compute_unit_level(self):
        for rec in self:
            work_type = getattr(rec.operating_unit_id, "work_unit_type", False)
            name = (rec.name or "").lower()
            if work_type in ("branch", "sub_branch"):
                rec.unit_level = "branch"
            elif work_type == "district" or "district" in name:
                rec.unit_level = "district"
            elif rec.team_tier == "district_branch":
                rec.unit_level = "branch"
            else:
                rec.unit_level = "head_office"

    @api.depends("parent_path")
    def _compute_hierarchy_depth(self):
        for rec in self:
            parts = [p for p in (rec.parent_path or "").split("/") if p]
            rec.hierarchy_depth = max(len(parts) - 1, 0)

    @api.depends("parent_id", "operating_unit_id")
    def _compute_members_directory(self):
        """Children of this unit with each member's name, position and phone."""
        Employee = self.env["hr.employee"].sudo()
        for rec in self:
            children = rec.child_team_ids
            if not children:
                rec.members_directory = Markup(
                    "<p class='text-muted'>%s</p>" % escape(_("No sub units."))
                )
                continue
            rows = []
            for child in children:
                ou = child.operating_unit_id
                employees = Employee.browse()
                if ou and "default_operating_unit_id" in Employee._fields:
                    employees = Employee.search(
                        [("default_operating_unit_id", "=", ou.id)], limit=50
                    )
                if not employees:
                    rows.append(
                        Markup("<tr><td>%s</td><td colspan='3' class='text-muted'>-</td></tr>")
                        % child.name
                    )
                for emp in employees:
                    rows.append(
                        Markup("<tr><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>")
                        % (
                            child.name,
                            emp.name or "",
                            emp.job_title or (emp.job_id.name if emp.job_id else ""),
                            emp.work_phone or emp.mobile_phone or "",
                        )
                    )
            head = Markup(
                "<table class='table table-sm'><thead><tr><th>%s</th><th>%s</th>"
                "<th>%s</th><th>%s</th></tr></thead><tbody>"
            ) % (_("Unit"), _("Member"), _("Position"), _("Phone"))
            rec.members_directory = head + Markup("").join(rows) + Markup("</tbody></table>")

    @api.depends("complete_name", "hierarchy_depth")
    @api.depends_context("hierarchical_display")
    def _compute_display_name(self):
        super()._compute_display_name()
        if self.env.context.get("hierarchical_display"):
            for rec in self:
                rec.display_name = f"{INDENT * rec.hierarchy_depth}{rec.name or ''}"

    @api.model
    def _search(self, domain, offset=0, limit=None, order=None, **kwargs):
        # Parents first, each followed by its children, when asked by the view.
        if self.env.context.get("hierarchical_order") and (not order or order == self._order):
            order = "parent_path, sequence, id"
        return super()._search(domain, offset=offset, limit=limit, order=order, **kwargs)
