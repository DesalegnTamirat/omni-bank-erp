import logging
_logger = logging.getLogger(__name__)
# -*- coding: utf-8 -*-
from odoo import api, fields, models, _


class OperatingUnit(models.Model):
    _inherit = "operating.unit"

    helpdesk_team_id = fields.Many2one(
        comodel_name="helpdesk.ticket.team",
        string="Helpdesk Team / Service Provider",
        compute="_compute_helpdesk_team_id",
        store=False,
        help="Helpdesk team automatically created and maintained for this Operating Unit.",
    )
    helpdesk_team_count = fields.Integer(
        string="Helpdesk Teams Count",
        compute="_compute_helpdesk_team_count",
    )
    child_unit_ids = fields.One2many(
        comodel_name="operating.unit",
        inverse_name="parent_unit",
        string="Child Operating Units",
        help="Subordinate divisions, districts, or branch units under this Operating Unit.",
    )

    @api.depends("name")
    def _compute_helpdesk_team_id(self):
        Team = self.env["helpdesk.ticket.team"].sudo()
        if not self.ids:
            for ou in self:
                ou.helpdesk_team_id = False
            return
        team_by_ou = {}
        for team in Team.search([("operating_unit_id", "in", self.ids)], order="id asc"):
            if team.operating_unit_id.id not in team_by_ou:
                team_by_ou[team.operating_unit_id.id] = team.id
        for ou in self:
            ou.helpdesk_team_id = team_by_ou.get(ou.id, False)

    def _compute_helpdesk_team_count(self):
        Team = self.env["helpdesk.ticket.team"].sudo()
        if not self.ids:
            for ou in self:
                ou.helpdesk_team_count = 0
            return
        grouped = Team._read_group(
            [("operating_unit_id", "in", self.ids)],
            groupby=["operating_unit_id"],
            aggregates=["__count"],
        )
        counts_by_ou = {ou_rec.id: cnt for ou_rec, cnt in grouped if ou_rec}
        for ou in self:
            ou.helpdesk_team_count = counts_by_ou.get(ou.id, 0)

    def init(self):
        super().init()
        from odoo.tools.sql import column_exists
        if not column_exists(self.env.cr, "operating_unit", "helpdesk_team_id"):
            try:
                with self.env.cr.savepoint(flush=False):
                    self.env.cr.execute("SET LOCAL lock_timeout = '3s';")
                    self.env.cr.execute("ALTER TABLE operating_unit ADD COLUMN helpdesk_team_id integer;")
            except Exception as e:
                _logger.warning("operating_unit: could not add helpdesk_team_id column: %s", e)
    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        try:
            records._sync_helpdesk_teams()
        except Exception as e:
            _logger.warning("Bunna Helpdesk: operating.unit create team sync skipped: %s", e)
        self.env.registry.clear_cache()
        if "helpdesk.ticket.team" in self.env:
            self.env["helpdesk.ticket.team"]._invalidate_dashboard_cache()
        return records

    def write(self, vals):
        res = super().write(vals)
        if any(f in vals for f in ("name", "active", "company_id", "work_unit_type", "user_ids", "parent_unit")):
            try:
                self._sync_helpdesk_teams()
            except Exception as e:
                _logger.warning("Bunna Helpdesk: operating.unit write team sync skipped: %s", e)
        if any(f in vals for f in ("manager_id", "parent_unit", "work_unit_type", "active", "user_ids", "company_id")):
            self.env.registry.clear_cache()
            if "helpdesk.ticket.team" in self.env:
                self.env["helpdesk.ticket.team"]._invalidate_dashboard_cache()
        return res

    def unlink(self):
        res = super().unlink()
        self.env.registry.clear_cache()
        if "helpdesk.ticket.team" in self.env:
            self.env["helpdesk.ticket.team"]._invalidate_dashboard_cache()
        return res

    def _sync_helpdesk_teams(self):
        """Automatically create or update a corresponding helpdesk.ticket.team for each Operating Unit and link parent hierarchy."""
        try:
            Team = self.env["helpdesk.ticket.team"].sudo()

            # Pass 1: Collect units in self and their parent units
            all_units_to_sync = self.env["operating.unit"]
            for ou in self:
                curr = ou
                visited = set()
                while curr and curr.id not in visited:
                    visited.add(curr.id)
                    all_units_to_sync |= curr
                    curr = curr.parent_unit if curr.parent_unit and curr.parent_unit != curr else False

            valid_units = all_units_to_sync.filtered(lambda o: bool(o.name))
            if not valid_units:
                return

            # Prefetch all linked and name-matching unlinked teams in two bulk queries
            team_by_ou = {}
            for t in Team.search([("operating_unit_id", "in", valid_units.ids)], order="id asc"):
                team_by_ou.setdefault(t.operating_unit_id.id, t)

            missing_names = [ou.name for ou in valid_units if ou.id not in team_by_ou]
            unlinked_by_name = {}
            if missing_names:
                for t in Team.search([("operating_unit_id", "=", False), ("name", "in", missing_names)], order="id asc"):
                    unlinked_by_name.setdefault(t.name, t)

            synced_teams = Team.browse()
            to_create_vals = []
            to_create_ous = []
            default_company_id = self.env.company.id

            for ou in valid_units:
                team = team_by_ou.get(ou.id)
                if not team:
                    team = unlinked_by_name.pop(ou.name, False)
                    if team:
                        team.operating_unit_id = ou.id
                        team_by_ou[ou.id] = team

                tier = "level_2_backoffice"
                work_type = getattr(ou, "work_unit_type", False)
                ou_name_low = ou.name.lower()
                if work_type in ("branch", "sub_branch"):
                    tier = "district_branch"
                elif any(kw in ou_name_low for kw in ("contact center", "call center", "cc")):
                    tier = "level_1_cc"
                elif any(kw in ou_name_low for kw in ("ethics", "compliance", "nbe")):
                    tier = "ethics_compliance"
                elif any(kw in ou_name_low for kw in ("ceo", "president", "vp", "executive")):
                    tier = "level_3_executive"

                target_company_id = ou.company_id.id if ou.company_id else default_company_id

                if not team:
                    to_create_vals.append({
                        "name": ou.name,
                        "operating_unit_id": ou.id,
                        "company_id": target_company_id,
                        "active": ou.active,
                        "team_tier": tier,
                    })
                    to_create_ous.append(ou.id)
                else:
                    vals = {}
                    if team.name != ou.name:
                        vals["name"] = ou.name
                    if target_company_id and team.company_id.id != target_company_id:
                        vals["company_id"] = target_company_id
                    if team.active != ou.active:
                        vals["active"] = ou.active
                    if vals:
                        team.write(vals)
                    synced_teams |= team

            if to_create_vals:
                created_teams = Team.create(to_create_vals)
                for ou_id, team in zip(to_create_ous, created_teams):
                    team_by_ou[ou_id] = team
                synced_teams |= created_teams

            if synced_teams:
                synced_teams._compute_user_ids()

            # Pass 2: Link parent_id for each team matching ou.parent_unit using prefetched map
            missing_parent_ous = [
                ou.parent_unit for ou in valid_units
                if ou.parent_unit and ou.parent_unit.id not in team_by_ou
            ]
            if missing_parent_ous:
                missing_parent_ids = list({p.id for p in missing_parent_ous})
                for pt in Team.search([("operating_unit_id", "in", missing_parent_ids)], order="id asc"):
                    team_by_ou.setdefault(pt.operating_unit_id.id, pt)
                still_missing = {
                    p.id: p for p in missing_parent_ous if p.id not in team_by_ou
                }
                if still_missing:
                    parent_create_vals = [
                        {
                            "name": p.name,
                            "operating_unit_id": p.id,
                            "company_id": p.company_id.id if p.company_id else default_company_id,
                            "active": p.active,
                        }
                        for p in still_missing.values()
                    ]
                    created_parents = Team.create(parent_create_vals)
                    for p, pt in zip(still_missing.values(), created_parents):
                        team_by_ou[p.id] = pt

            for ou in valid_units:
                team = team_by_ou.get(ou.id)
                if not team:
                    continue
                if ou.parent_unit:
                    parent_team = team_by_ou.get(ou.parent_unit.id)
                    if parent_team and team.parent_id != parent_team:
                        team.parent_id = parent_team
                elif team.parent_id and team.parent_id.operating_unit_id:
                    team.parent_id = False

        except Exception as e:
            _logger.warning('Bunna Helpdesk: _sync_helpdesk_teams error (isolated): %s', e)

    @api.model
    def sync_all_employee_operating_units(self):
        """Ensure all operating units assigned to HR employees, plus all their parent units, exist and have linked teams."""
        emp_model = self.env["hr.employee"].sudo()
        emps = emp_model.search([])
        emp_ous = emps.mapped("default_operating_unit_id")
        if hasattr(emp_model, "operating_unit_ids"):
            emp_ous |= emps.mapped("operating_unit_ids")
        if hasattr(emp_model, "operating_unit_id"):
            emp_ous |= emps.mapped("operating_unit_id")

        all_units = self.env["operating.unit"]
        for ou in emp_ous.filtered(lambda o: o.active):
            curr = ou
            visited = set()
            while curr and curr.id not in visited:
                visited.add(curr.id)
                all_units |= curr
                curr = curr.parent_unit if curr.parent_unit and curr.parent_unit != curr else False

        if all_units:
            all_units._sync_helpdesk_teams()
        return True
