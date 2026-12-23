# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class HelpdeskServiceFamily(models.Model):
    """Tier 1 of Service Catalogue: Service (e.g. CBS Services, Digital Products, Digital Dispute)"""
    _name = "helpdesk.service.family"
    _description = "Service"
    _order = "sequence, name"

    name = fields.Char(string="Service", required=True, translate=True)
    code = fields.Char(string="Code")
    sequence = fields.Integer(string="Sequence", default=10)
    operating_unit_id = fields.Many2one(
        comodel_name="operating.unit",
        string="Operating Unit / Directorate",
        help="Bank work unit or directorate owning this service.",
        index=True,
    )
    parent_operating_unit_id = fields.Many2one(
        comodel_name="operating.unit",
        string="Parent Operating Unit / Directorate",
        compute="_compute_parent_operating_unit",
        store=True,
    )
    operating_unit_hierarchy = fields.Char(
        string="Operating Unit Hierarchy (to CEO)",
        compute="_compute_parent_operating_unit",
        store=True,
    )
    description = fields.Text(string="Description")
    active = fields.Boolean(default=True)
    service_ids = fields.One2many(
        comodel_name="helpdesk.service",
        inverse_name="family_id",
        string="Sub Services",
    )
    service_count = fields.Integer(
        string="Sub Service Count",
        compute="_compute_service_count",
    )

    @api.depends("service_ids")
    def _compute_service_count(self):
        for rec in self:
            rec.service_count = len(rec.service_ids)

    @api.depends("operating_unit_id", "operating_unit_id.parent_unit")
    def _compute_parent_operating_unit(self):
        for rec in self:
            if rec.operating_unit_id:
                chain = []
                curr = rec.operating_unit_id
                visited = set()
                while curr and curr.id not in visited:
                    visited.add(curr.id)
                    chain.append(curr.name)
                    curr = curr.parent_unit if curr.parent_unit and curr.parent_unit != curr else False
                rec.parent_operating_unit_id = rec.operating_unit_id.parent_unit
                rec.operating_unit_hierarchy = " ➔ ".join(chain)
            else:
                rec.parent_operating_unit_id = False
                rec.operating_unit_hierarchy = False


class HelpdeskService(models.Model):
    """Service Catalogue: Service (e.g. Digital Financial Services, On-Us ATM Service)"""
    _name = "helpdesk.service"
    _description = "Service"
    _order = "sequence, name"

    name = fields.Char(string="Service Name", required=True, translate=True)
    code = fields.Char(string="Code")
    sequence = fields.Integer(string="Sequence", default=10)
    family_id = fields.Many2one(
        comodel_name="helpdesk.service.family",
        string="Service Family",
        required=False,
        ondelete="set null",
        index=True,
    )
    responsible_team_id = fields.Many2one(
        comodel_name="helpdesk.ticket.team",
        string="Responsible Team",
        help="Default operating unit responsible for handling escalated cases of this service.",
    )
    operating_unit_id = fields.Many2one(
        comodel_name="operating.unit",
        string="Service Provider",
        compute="_compute_operating_unit_id",
        store=True,
        readonly=False,
        help="Bank work unit or directorate owning this service.",
    )
    parent_operating_unit_id = fields.Many2one(
        comodel_name="operating.unit",
        string="Parent Service Provider",
        compute="_compute_parent_operating_unit",
        store=True,
    )
    eligible_sub_service_provider_ids = fields.Many2many(
        comodel_name="hr.employee.public",
        string="Eligible Sub-Service Providers",
        compute="_compute_eligible_sub_service_provider_ids",
        compute_sudo=True,
        help="Coach employees listed in the Divisions tab of the Service Provider Operating Unit.",
    )
    sub_service_provider_id = fields.Many2one(
        comodel_name="hr.employee.public",
        string="Sub-Service Provider",
        context={"show_sub_service_provider_position": True},
        index=True,
        help="Division Coach employee selected as Sub-Service Provider from the Service Provider Operating Unit's Divisions tab.",
    )
    operating_unit_hierarchy = fields.Char(
        string="Operating Unit Hierarchy (to CEO)",
        compute="_compute_parent_operating_unit",
        store=True,
    )
    default_sdt_hours = fields.Float(
        string="Default SDT (Hours)",
        default=24.0,
        help="Standard Service Delivery Time in hours under the OLA agreement.",
    )
    sub_category_ids = fields.One2many(
        comodel_name="helpdesk.service.sub.category",
        inverse_name="service_id",
        string="Sub Services",
    )
    sub_category_count = fields.Integer(
        string="Sub Service Count",
        compute="_compute_sub_category_count",
    )
    active = fields.Boolean(default=True)

    @api.depends("family_id.operating_unit_id")
    def _compute_operating_unit_id(self):
        for rec in self:
            if not rec.operating_unit_id and rec.family_id and rec.family_id.operating_unit_id:
                rec.operating_unit_id = rec.family_id.operating_unit_id

    @api.depends("operating_unit_id", "operating_unit_id.parent_unit", "family_id.operating_unit_id")
    def _compute_parent_operating_unit(self):
        for rec in self:
            ou = rec.operating_unit_id or (rec.family_id and rec.family_id.operating_unit_id)
            if ou:
                chain = []
                curr = ou
                visited = set()
                while curr and curr.id not in visited:
                    visited.add(curr.id)
                    chain.append(curr.name)
                    curr = curr.parent_unit if curr.parent_unit and curr.parent_unit != curr else False
                rec.parent_operating_unit_id = ou.parent_unit
                rec.operating_unit_hierarchy = " ➔ ".join(chain)
            else:
                rec.parent_operating_unit_id = False
                rec.operating_unit_hierarchy = False

    @api.depends("sub_category_ids")
    def _compute_sub_category_count(self):
        for rec in self:
            rec.sub_category_count = len(rec.sub_category_ids)

    @api.depends("operating_unit_id")
    def _compute_eligible_sub_service_provider_ids(self):
        Emp = self.env["hr.employee"].sudo()
        scope_by_rec = {rec: tuple(sorted(rec.operating_unit_id.ids)) for rec in self}
        coaches_by_scope = Emp._get_eligible_coach_records_map(scope_by_rec.values())
        for rec, scope_key in scope_by_rec.items():
            rec.eligible_sub_service_provider_ids = coaches_by_scope[scope_key]

    @api.onchange("operating_unit_id")
    def _onchange_operating_unit_id_sub_service_provider(self):
        self._compute_eligible_sub_service_provider_ids()
        # Do not clear an already-saved sub-service provider unless the user explicitly
        # switched to a different Operating Unit on the form.
        ou_changed = not self._origin.id or (self.operating_unit_id != self._origin.operating_unit_id)
        if ou_changed and self.sub_service_provider_id and self.sub_service_provider_id.id not in self.eligible_sub_service_provider_ids.ids:
            self.sub_service_provider_id = False

    @api.onchange("sub_service_provider_id")
    def _onchange_sub_service_provider_id(self):
        if not self.sub_service_provider_id:
            return
        Emp = self.env["hr.employee"].sudo()
        emp = Emp.browse(self.sub_service_provider_id.id).exists()
        if not emp:
            return
        needs_fill = not self.operating_unit_id
        if not needs_fill:
            valid_ids = Emp._get_helpdesk_authorized_coach_ids(operating_unit_ids=self.operating_unit_id.ids)
            needs_fill = emp.id not in valid_ids
        if needs_fill:
            target_ou = emp._get_default_helpdesk_service_provider_ou()
            if target_ou:
                self.operating_unit_id = target_ou
                self._compute_parent_operating_unit()
                self._compute_eligible_sub_service_provider_ids()

    @api.constrains("sub_service_provider_id", "operating_unit_id")
    def _check_sub_service_provider_id(self):
        Emp = self.env["hr.employee"].sudo()
        for rec in self:
            if rec.sub_service_provider_id:
                Emp._validate_helpdesk_sub_service_provider(
                    rec.sub_service_provider_id,
                    operating_units=rec.operating_unit_id or None,
                )

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        if any(v.get("sub_service_provider_id") for v in vals_list):
            self.env.registry.clear_cache()
        return records

    def write(self, vals):
        res = super().write(vals)
        if "sub_service_provider_id" in vals:
            self.env.registry.clear_cache()
        return res

    def name_get(self):
        return [(rec.id, rec.name) for rec in self]


class HelpdeskServiceSubCategory(models.Model):
    """Service Catalogue: Sub Service (e.g. ATM Dispute, Telebirr Case, A2A Dispute)"""
    _name = "helpdesk.service.sub.category"
    _description = "Sub Service"
    _order = "sequence, name"

    name = fields.Char(string="Sub Service Name", required=True, translate=True)
    code = fields.Char(string="Code")
    sequence = fields.Integer(string="Sequence", default=10)
    service_id = fields.Many2one(
        comodel_name="helpdesk.service",
        string="Service",
        required=True,
        ondelete="cascade",
        index=True,
    )
    family_id = fields.Many2one(
        comodel_name="helpdesk.service.family",
        string="Service Family",
        related="service_id.family_id",
        store=True,
        readonly=True,
    )
    operating_unit_id = fields.Many2one(
        comodel_name="operating.unit",
        string="Service Provider",
        related="service_id.operating_unit_id",
        store=True,
        readonly=True,
    )
    parent_operating_unit_id = fields.Many2one(
        comodel_name="operating.unit",
        string="Parent Service Provider",
        related="service_id.parent_operating_unit_id",
        store=True,
        readonly=True,
    )
    sub_service_provider_id = fields.Many2one(
        comodel_name="hr.employee.public",
        string="Sub-Service Provider",
        related="service_id.sub_service_provider_id",
        context={"show_sub_service_provider_position": True},
        store=True,
        readonly=True,
    )
    operating_unit_hierarchy = fields.Char(
        string="Operating Unit Hierarchy (to CEO)",
        related="service_id.operating_unit_hierarchy",
        store=True,
        readonly=True,
    )
    responsible_team_id = fields.Many2one(
        comodel_name="helpdesk.ticket.team",
        string="Responsible Team",
        related="service_id.responsible_team_id",
        store=True,
        readonly=True,
    )
    default_priority = fields.Selection(
        selection=[
            ("0", "Low"),
            ("1", "Medium"),
            ("2", "High"),
            ("3", "Critical"),
        ],
        string="Default Priority",
        default="1",
    )
    resolution_sop = fields.Html(
        string="Resolution SOP / Standard Guide",
        help="Step-by-step guidance for CC agents and support staff to troubleshoot and resolve this issue.",
    )
    active = fields.Boolean(default=True)

    _NO_PARENT_MSG = "A Sub Service must have a parent Service. Select one before you save."

    @api.model_create_multi
    def create(self, vals_list):
        """Do not allow a sub service without a parent Service."""
        for vals in vals_list:
            if not vals.get("service_id"):
                raise ValidationError(_(self._NO_PARENT_MSG))
        return super().create(vals_list)

    def write(self, vals):
        if "service_id" in vals and not vals.get("service_id"):
            raise ValidationError(_(self._NO_PARENT_MSG))
        return super().write(vals)

    @api.constrains("name", "service_id")
    def _check_unique_name_per_service(self):
        """Do not allow two sub services with the same name under one Service."""
        for rec in self:
            if not rec.service_id or not rec.name:
                continue
            wanted = rec.name.strip().casefold()
            siblings = self.sudo().search([
                ("service_id", "=", rec.service_id.id),
                ("id", "!=", rec.id),
            ])
            if any((other.name or "").strip().casefold() == wanted for other in siblings):
                raise ValidationError(
                    _("Sub Service '%(name)s' already exists under '%(service)s'. Use a different name.")
                    % {"name": rec.name.strip(), "service": rec.service_id.name}
                )

    def name_get(self):
        return [(rec.id, f"{rec.service_id.name} → {rec.name}" if rec.service_id else rec.name) for rec in self]
