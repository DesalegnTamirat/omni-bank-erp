# -*- coding: utf-8 -*-
import base64
import os

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

ALLOWED_AGREEMENT_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff",
    ".pdf",
    ".doc", ".docx",
    ".xls", ".xlsx",
}

BLOCKED_MIME_PREFIXES = ("text/",)
BLOCKED_MIMETYPES = {
    "image/svg+xml",
    "application/javascript",
    "application/x-javascript",
    "application/x-msdownload",
    "application/x-sh",
    "application/xml",
    "text/xml",
}
ACCEPTED_FILE_EXTENSIONS_STR = ".png,.jpg,.jpeg,.gif,.webp,.bmp,.tif,.tiff,.pdf,.doc,.docx,.xls,.xlsx"


class HelpdeskAgreementMixin(models.AbstractModel):
    """Shared Service Delivery Time (SDT) agreement fields and logic for SLA and OLA Policies.

    SLA (Service Level Agreements) and OLA (Operational Level Agreements) serve the same function:
    both define how services will be delivered. The difference lies in who the parties to the
    agreement are:
    - An SLA is an agreement between two different organizations (or operating units reporting
      to different Chief Officers, e.g. Branch Banking Directorate and Contact Center & Digital
      Customer Acquisition Directorate).
    - An OLA is an agreement between operating units within the same organization/Chief Officer
      group (e.g. Digital Banking Directorate and Contact Center & Digital Customer Acquisition
      Directorate).
    """

    _name = "helpdesk.agreement.mixin"
    _description = "Helpdesk SLA & OLA Agreement Mixin"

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
        string="Parent Service Provider",
        help="The 2nd level parent work unit or directorate responsible for resolving the escalated case.",
    )
    operating_unit_id = fields.Many2one(
        comodel_name="operating.unit",
        string="Service Provider",
        help="Internal work unit, division, or branch responsible for this agreement commitment.",
    )
    priority = fields.Selection(
        selection=[
            ("0", "Low"),
            ("1", "Medium"),
            ("2", "High"),
            ("3", "Very High"),
        ],
        string="Priority",
        default="0",
        help="Agreement applies to tickets with this priority or higher.",
    )
    eligible_sub_service_provider_coach_ids = fields.Many2many(
        comodel_name="hr.employee.public",
        string="Eligible Sub-Service Providers",
        compute="_compute_eligible_sub_service_provider_coach_ids",
        compute_sudo=True,
        help="Coach employees listed in the Divisions tab of the selected Service Provider Operating Unit.",
    )
    sub_service_provider_coach_id = fields.Many2one(
        comodel_name="hr.employee.public",
        string="Sub-Service Provider",
        context={"show_sub_service_provider_position": True},
        index=True,
        help="Division Coach employee serving as Sub-Service Provider for this policy.",
    )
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
    notes = fields.Text(string="Responsibilities & Terms")
    signed_document = fields.Binary(
        string="Signed Document (Base64)",
        attachment=False,
        help="Primary signed agreement document stored as base64 in database (Images, PDF, Word, Excel only).",
    )
    signed_document_filename = fields.Char(string="Signed Document Filename")
    document_base64 = fields.Text(
        string="Document Base64",
        compute="_compute_document_base64",
        help="Base64-encoded content of the attached signed agreement document(s).",
    )

    _attachment_field_name = None

    @staticmethod
    def _validate_agreement_file(filename, raw_bytes, mimetype=""):
        """Ensure uploaded agreement document is a valid Image, PDF, Word, or Excel file."""
        clean_name = (filename or "").strip()
        ext = os.path.splitext(clean_name)[1].lower()
        if ext not in ALLOWED_AGREEMENT_EXTENSIONS:
            raise ValidationError(_(
                "Invalid file '%s'. Only Image (.png, .jpg, .jpeg, .gif, .webp, .bmp, .tif), "
                "PDF (.pdf), Word (.doc, .docx), and Excel (.xls, .xlsx) files are allowed."
            ) % (clean_name or _("Unnamed")))

        mime_low = (mimetype or "").strip().lower()
        if mime_low and (any(mime_low.startswith(p) for p in BLOCKED_MIME_PREFIXES) or mime_low in BLOCKED_MIMETYPES):
            raise ValidationError(_(
                "Invalid file type (%s) for '%s'. Only Image, PDF, Word, and Excel files are allowed."
            ) % (mimetype, clean_name))

        if not raw_bytes:
            raise ValidationError(_("Uploaded document '%s' is empty.") % clean_name)

        valid_magic = True
        if ext == ".pdf":
            valid_magic = raw_bytes.lstrip()[:5] == b"%PDF-"
        elif ext in (".docx", ".xlsx"):
            valid_magic = raw_bytes[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
        elif ext in (".doc", ".xls"):
            valid_magic = (
                raw_bytes[:8] == b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
                or (ext == ".doc" and raw_bytes.lstrip()[:5] == b"{\\rtf")
            )
        elif ext == ".png":
            valid_magic = raw_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        elif ext in (".jpg", ".jpeg"):
            valid_magic = raw_bytes.startswith(b"\xff\xd8\xff")
        elif ext == ".gif":
            valid_magic = raw_bytes[:6] in (b"GIF87a", b"GIF89a")
        elif ext == ".bmp":
            valid_magic = raw_bytes.startswith(b"BM")
        elif ext == ".webp":
            valid_magic = len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP"
        elif ext in (".tif", ".tiff"):
            valid_magic = raw_bytes[:4] in (b"II*\x00", b"MM\x00*")

        if not valid_magic:
            raise ValidationError(_(
                "File content for '%s' does not match a valid Image, PDF, Word, or Excel format."
            ) % clean_name)

    def _compute_document_base64(self):
        att_field = self._attachment_field_name
        for rec in self:
            b64_val = False
            if att_field and rec[att_field]:
                first_att = rec[att_field][:1]
                datas = first_att.sudo().with_context(bin_size=False).datas
                if datas:
                    b64_val = datas.decode("ascii") if isinstance(datas, bytes) else str(datas)
            elif rec.signed_document:
                sd = rec.with_context(bin_size=False).signed_document
                b64_val = sd.decode("ascii") if isinstance(sd, bytes) else str(sd)
            rec.document_base64 = b64_val

    def _validate_and_encode_documents(self):
        """Validate attachment formats and persist binary content as base64 in database."""
        att_field = self._attachment_field_name
        for rec in self:
            if rec.signed_document:
                sd_b64 = rec.with_context(bin_size=False).signed_document
                try:
                    raw = base64.b64decode(sd_b64, validate=True)
                except Exception:
                    raise ValidationError(_("Signed document must be valid base64 data."))
                fname = rec.signed_document_filename or "signed_document.pdf"
                self._validate_agreement_file(fname, raw)

            if att_field and rec[att_field]:
                primary_raw = None
                primary_name = None
                for att in rec[att_field]:
                    att_sudo = att.sudo().with_context(bin_size=False)
                    raw = att_sudo.raw
                    if not raw and att_sudo.datas:
                        try:
                            raw = base64.b64decode(att_sudo.datas)
                        except Exception:
                            raw = b""
                    self._validate_agreement_file(att_sudo.name, raw, att_sudo.mimetype)
                    if att_sudo.store_fname or not att_sudo.db_datas:
                        att_sudo.write({
                            "type": "binary",
                            "db_datas": raw,
                            "store_fname": False,
                        })
                    if primary_raw is None:
                        primary_raw = raw
                        primary_name = att_sudo.name
                if primary_raw is not None:
                    primary_b64 = base64.b64encode(primary_raw)
                    if rec.with_context(bin_size=False).signed_document != primary_b64 or rec.signed_document_filename != primary_name:
                        rec.with_context(skip_doc_sync=True).write({
                            "signed_document": primary_b64,
                            "signed_document_filename": primary_name,
                        })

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
            if sub.service_id:
                self.service_id = sub.service_id

            sub_ou = sub.operating_unit_id or (sub.service_id and sub.service_id.operating_unit_id)
            if sub_ou:
                self.operating_unit_id = sub_ou

            parent_ou = (
                sub.parent_operating_unit_id
                or (sub.service_id and getattr(sub.service_id, "parent_operating_unit_id", False))
                or (sub_ou and sub_ou.parent_unit)
                or sub_ou
            )
            if parent_ou:
                self.providing_team_id = parent_ou

            srv = sub.service_id or self.service_id
            if srv and srv.default_sdt_hours:
                self.delivery_time_value = srv.default_sdt_hours
                self.delivery_time_unit = "hours"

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

    def _autofill_agreement_vals(self, vals, existing=None):
        """Auto-populate service and operating units from sub_category_id when missing."""
        sub_id = vals.get("sub_category_id")
        if not sub_id:
            return
        sub = self.env["helpdesk.service.sub.category"].browse(sub_id)
        if not sub.exists():
            return
        has_srv = any(r.service_id for r in existing) if existing else False
        has_ou = any(r.operating_unit_id for r in existing) if existing else False
        has_prov = any(r.providing_team_id for r in existing) if existing else False

        if not vals.get("service_id") and not has_srv and sub.service_id:
            vals["service_id"] = sub.service_id.id
        sub_ou = sub.operating_unit_id or (sub.service_id and sub.service_id.operating_unit_id)
        if "operating_unit_id" not in vals and not has_ou and sub_ou:
            vals["operating_unit_id"] = sub_ou.id
        elif not existing and not vals.get("operating_unit_id") and sub_ou:
            vals["operating_unit_id"] = sub_ou.id
        parent_ou = (
            sub.parent_operating_unit_id
            or (sub.service_id and getattr(sub.service_id, "parent_operating_unit_id", False))
            or (sub_ou and sub_ou.parent_unit)
            or sub_ou
        )
        if "providing_team_id" not in vals and not has_prov and parent_ou:
            vals["providing_team_id"] = parent_ou.id
        elif not existing and not vals.get("providing_team_id") and parent_ou:
            vals["providing_team_id"] = parent_ou.id


class HelpdeskOLA(models.Model):
    """Operational Level Agreement (OLA) defining Service Delivery Time (SDT) between Operating Units within the same Chief Officer group."""

    _name = "helpdesk.ola"
    _inherit = ["helpdesk.agreement.mixin"]
    _description = "Operational Level Agreement (OLA)"
    _order = "name"

    _attachment_field_name = "ola_attachment_ids"

    name = fields.Char(string="OLA Title / Agreement Name", required=True)
    ola_attachment_ids = fields.Many2many(
        comodel_name="ir.attachment",
        relation="helpdesk_ola_attachment_rel",
        column1="ola_id",
        column2="attachment_id",
        string="Signed OLA Document(s)",
        help="Upload signed OLA document(s) (Image, PDF, Word, or Excel only; stored as base64).",
    )

    @api.constrains("ola_attachment_ids", "signed_document")
    def _check_ola_documents(self):
        self._validate_and_encode_documents()

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._autofill_agreement_vals(vals)
        records = super().create(vals_list)
        records._validate_and_encode_documents()
        return records

    def write(self, vals):
        if self.env.context.get("skip_doc_sync"):
            return super().write(vals)
        if vals.get("sub_category_id"):
            self._autofill_agreement_vals(vals, existing=self)
        res = super().write(vals)
        if any(k in vals for k in ("ola_attachment_ids", "signed_document", "signed_document_filename")):
            self._validate_and_encode_documents()
        return res
