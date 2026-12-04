# -*- coding: utf-8 -*-
from odoo import api, fields, models


class HelpdeskOLA(models.Model):
    """Operational Level Agreement (OLA) defining Service Delivery Time (SDT) between CC and 2nd Level Teams"""
    _name = "helpdesk.ola"
    _description = "Operational Level Agreement (OLA)"
    _order = "name"

    name = fields.Char(string="OLA Title / Agreement Name", required=True)
    active = fields.Boolean(default=True)
    service_id = fields.Many2one(
        comodel_name="helpdesk.service",
        string="Service",
        index=True,
    )
    sub_category_id = fields.Many2one(
        comodel_name="helpdesk.service.sub.category",
        string="Sub Service",
        domain="[('service_id', '=', service_id)] if service_id else []",
    )
    def _default_requesting_team_id(self):
        ou = self.env["operating.unit"].search([
            ("name", "ilike", "Contact Center"),
        ], limit=1)
        if not ou:
            ou = self.env["operating.unit"].search([
                ("name", "ilike", "Main Operating Unit"),
            ], limit=1)
        return ou

    requesting_team_id = fields.Many2one(
        comodel_name="operating.unit",
        string="First Level Team (e.g. Contact Center)",
        default=_default_requesting_team_id,
        help="The operating unit initiating or escalating the customer request (e.g. Contact Center).",
    )
    providing_team_id = fields.Many2one(
        comodel_name="operating.unit",
        string="Service Provider",
        help="The 2nd level work unit or directorate responsible for resolving the escalated case.",
    )
    operating_unit_id = fields.Many2one(
        comodel_name="operating.unit",
        string="Sub Service Provider",
        help="Internal sub-work unit or branch responsible for this OLA commitment.",
    )
    eligible_sub_service_provider_coach_ids = fields.Many2many(
        comodel_name="hr.employee.public",
        string="Eligible Sub-Service Providers (Coaches)",
        compute="_compute_eligible_sub_service_provider_coach_ids",
        compute_sudo=True,
        help="Authorized active Coach employees belonging to the selected Service Provider Operating Unit.",
    )
    sub_service_provider_coach_id = fields.Many2one(
        comodel_name="hr.employee.public",
        string="Sub-Service Provider (Coach)",
        domain="[('id', 'in', eligible_sub_service_provider_coach_ids)]",
        context={"show_sub_service_provider_position": True},
        index=True,
        help="Eligible Coach employee serving as Sub-Service Provider for this OLA.",
    )

    def _get_sub_service_provider_scope_ous(self):
        self.ensure_one()
        return self.operating_unit_id or self.providing_team_id

    @api.depends("operating_unit_id", "providing_team_id")
    def _compute_eligible_sub_service_provider_coach_ids(self):
        Emp = self.env["hr.employee"].sudo()
        scope_by_rec = {rec: tuple(sorted(rec._get_sub_service_provider_scope_ous().ids)) for rec in self}
        coaches_by_scope = Emp._get_eligible_coach_records_map(scope_by_rec.values())
        for rec, scope_key in scope_by_rec.items():
            rec.eligible_sub_service_provider_coach_ids = coaches_by_scope[scope_key]

    @api.onchange("sub_service_provider_coach_id")
    def _onchange_sub_service_provider_coach_id(self):
        if not self.sub_service_provider_coach_id:
            return
        Emp = self.env["hr.employee"].sudo()
        emp = Emp.browse(self.sub_service_provider_coach_id.id).exists()
        if not emp:
            return
        scope_ou = self._get_sub_service_provider_scope_ous()
        needs_fill = not self.operating_unit_id
        if not needs_fill and scope_ou:
            valid_ids = Emp._get_helpdesk_authorized_coach_ids(operating_unit_ids=scope_ou.ids)
            needs_fill = emp.id not in valid_ids
        if needs_fill:
            target_ou = emp._get_default_helpdesk_service_provider_ou(
                preferred_parent_ou=self.providing_team_id or None
            )
            if target_ou:
                self.operating_unit_id = target_ou
                if not self.providing_team_id:
                    self.providing_team_id = target_ou.parent_unit or target_ou
                self._compute_eligible_sub_service_provider_coach_ids()

    @api.constrains("sub_service_provider_coach_id", "operating_unit_id", "providing_team_id")
    def _check_sub_service_provider_coach_id(self):
        Emp = self.env["hr.employee"].sudo()
        for rec in self:
            if rec.sub_service_provider_coach_id:
                scope_ou = rec._get_sub_service_provider_scope_ous()
                Emp._validate_helpdesk_sub_service_provider(
                    rec.sub_service_provider_coach_id,
                    operating_units=scope_ou or None,
                )

    @api.onchange("sub_category_id")
    def _onchange_sub_category_id(self):
        if self.sub_category_id:
            sub = self.sub_category_id
            # 1. ALWAYS populate service_id automatically from selected subservice
            if sub.service_id:
                self.service_id = sub.service_id

            # 2. Populate Sub Service Provider (operating_unit_id)
            sub_ou = sub.operating_unit_id or (sub.service_id and sub.service_id.operating_unit_id)
            if sub_ou:
                self.operating_unit_id = sub_ou

            # 3. Populate Service Provider (providing_team_id)
            parent_ou = (
                sub.parent_operating_unit_id
                or (sub.service_id and getattr(sub.service_id, "parent_operating_unit_id", False))
                or (sub_ou and sub_ou.parent_unit)
                or sub_ou
            )
            if parent_ou:
                self.providing_team_id = parent_ou

            # 4. Populate SDT Target Hours if defined
            srv = sub.service_id or self.service_id
            if srv and srv.default_sdt_hours:
                self.delivery_time_value = srv.default_sdt_hours
                self.delivery_time_unit = "hours"

            # 5. Populate Sub-Service Provider (Coach) if configured on Service
            self._compute_eligible_sub_service_provider_coach_ids()
            svc_coach = sub.sub_service_provider_id or (srv and srv.sub_service_provider_id)
            if svc_coach and svc_coach.id in self.eligible_sub_service_provider_coach_ids.ids:
                self.sub_service_provider_coach_id = svc_coach
            elif self.sub_service_provider_coach_id and self.sub_service_provider_coach_id.id not in self.eligible_sub_service_provider_coach_ids.ids:
                self.sub_service_provider_coach_id = False

    @api.onchange("service_id")
    def _onchange_service_id(self):
        if self.service_id:
            if self.sub_category_id and self.sub_category_id.service_id != self.service_id:
                self.sub_category_id = False

            sub_ou = self.service_id.operating_unit_id
            parent_ou = (
                self.service_id.parent_operating_unit_id
                or (sub_ou and sub_ou.parent_unit)
                or sub_ou
            )
            if parent_ou:
                self.providing_team_id = parent_ou
            if sub_ou:
                self.operating_unit_id = sub_ou
            if self.service_id.default_sdt_hours:
                self.delivery_time_value = self.service_id.default_sdt_hours
                self.delivery_time_unit = "hours"

            self._compute_eligible_sub_service_provider_coach_ids()
            if self.service_id.sub_service_provider_id and self.service_id.sub_service_provider_id.id in self.eligible_sub_service_provider_coach_ids.ids:
                self.sub_service_provider_coach_id = self.service_id.sub_service_provider_id
            elif self.sub_service_provider_coach_id and self.sub_service_provider_coach_id.id not in self.eligible_sub_service_provider_coach_ids.ids:
                self.sub_service_provider_coach_id = False

    @api.onchange("providing_team_id")
    def _onchange_providing_team_id(self):
        if self.providing_team_id and not self.operating_unit_id:
            self.operating_unit_id = self.providing_team_id
        self._compute_eligible_sub_service_provider_coach_ids()
        if self.sub_service_provider_coach_id and self.sub_service_provider_coach_id.id not in self.eligible_sub_service_provider_coach_ids.ids:
            self.sub_service_provider_coach_id = False

    @api.onchange("operating_unit_id")
    def _onchange_operating_unit_id(self):
        if self.operating_unit_id and not self.providing_team_id:
            self.providing_team_id = self.operating_unit_id.parent_unit or self.operating_unit_id
        self._compute_eligible_sub_service_provider_coach_ids()
        if self.sub_service_provider_coach_id and self.sub_service_provider_coach_id.id not in self.eligible_sub_service_provider_coach_ids.ids:
            self.sub_service_provider_coach_id = False

    delivery_time_unit = fields.Selection(
        selection=[
            ("minutes", "Minutes"),
            ("hours", "Hours"),
            ("days", "Days"),
        ],
        string="Time Unit",
        default="hours",
        required=True,
    )
    delivery_time_value = fields.Float(
        string="Service Delivery Time (SDT)",
        default=24.0,
        required=True,
        help="Agreed response/resolution duration.",
    )
    target_hours = fields.Float(
        string="Target Hours",
        compute="_compute_target_hours",
        inverse="_inverse_target_hours",
        store=True,
        readonly=False,
    )
    ola_attachment_ids = fields.Many2many(
        comodel_name="ir.attachment",
        relation="helpdesk_ola_attachment_rel",
        column1="ola_id",
        column2="attachment_id",
        string="Signed OLA Document(s)",
        help="Upload the official signed OLA document or SOP.",
    )
    notes = fields.Text(string="Responsibilities & Terms")

    @api.depends("delivery_time_unit", "delivery_time_value")
    def _compute_target_hours(self):
        for rec in self:
            if rec.delivery_time_unit == "minutes":
                rec.target_hours = rec.delivery_time_value / 60.0
            elif rec.delivery_time_unit == "days":
                rec.target_hours = rec.delivery_time_value * 24.0
            else:
                rec.target_hours = rec.delivery_time_value

    def _inverse_target_hours(self):
        for rec in self:
            if rec.target_hours is not False and rec.target_hours is not None:
                rec.delivery_time_unit = "hours"
                rec.delivery_time_value = rec.target_hours

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get("sub_category_id"):
                sub = self.env["helpdesk.service.sub.category"].browse(vals["sub_category_id"])
                if sub.exists():
                    if not vals.get("service_id") and sub.service_id:
                        vals["service_id"] = sub.service_id.id
                    sub_ou = sub.operating_unit_id or (sub.service_id and sub.service_id.operating_unit_id)
                    if not vals.get("operating_unit_id") and sub_ou:
                        vals["operating_unit_id"] = sub_ou.id
                    parent_ou = (
                        sub.parent_operating_unit_id
                        or (sub.service_id and getattr(sub.service_id, "parent_operating_unit_id", False))
                        or (sub_ou and sub_ou.parent_unit)
                        or sub_ou
                    )
                    if not vals.get("providing_team_id") and parent_ou:
                        vals["providing_team_id"] = parent_ou.id
        return super().create(vals_list)

    def write(self, vals):
        if "sub_category_id" in vals and vals.get("sub_category_id"):
            sub = self.env["helpdesk.service.sub.category"].browse(vals["sub_category_id"])
            if sub.exists():
                if not vals.get("service_id") and not any(r.service_id for r in self) and sub.service_id:
                    vals["service_id"] = sub.service_id.id
                sub_ou = sub.operating_unit_id or (sub.service_id and sub.service_id.operating_unit_id)
                if "operating_unit_id" not in vals and not any(r.operating_unit_id for r in self) and sub_ou:
                    vals["operating_unit_id"] = sub_ou.id
                parent_ou = (
                    sub.parent_operating_unit_id
                    or (sub.service_id and getattr(sub.service_id, "parent_operating_unit_id", False))
                    or (sub_ou and sub_ou.parent_unit)
                    or sub_ou
                )
                if "providing_team_id" not in vals and not any(r.providing_team_id for r in self) and parent_ou:
                    vals["providing_team_id"] = parent_ou.id
        return super().write(vals)
