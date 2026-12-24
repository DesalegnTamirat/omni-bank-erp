import base64
import logging

import werkzeug

import odoo.http as http
from odoo.exceptions import AccessError
from odoo.http import request
from odoo.tools import plaintext2html

_logger = logging.getLogger(__name__)


class HelpdeskTicketController(http.Controller):
    @http.route("/ticket/close", type="http", auth="user", methods=["POST"], csrf=True)
    def support_ticket_close(self, **kw):
        """Close the support ticket"""
        values = {}
        for field_name, field_value in kw.items():
            if field_name.endswith("_id"):
                try:
                    values[field_name] = int(field_value)
                except (TypeError, ValueError):
                    values[field_name] = 0
            else:
                values[field_name] = field_value

        ticket_id = values.get("ticket_id") or 0
        ticket = http.request.env["helpdesk.ticket"].browse(ticket_id)
        if not ticket.exists():
            return werkzeug.utils.redirect("/my/tickets")

        try:
            ticket.check_access("read")
            if not request.env.user.has_group("base.group_portal"):
                ticket.check_access("write")
        except AccessError:
            return werkzeug.utils.redirect("/my/tickets")

        stage = http.request.env["helpdesk.ticket.stage"].browse(values.get("stage_id") or 0)
        applicable_stages = ticket.team_id._get_applicable_stages() if ticket.team_id else stage
        if stage.exists() and stage.close_from_portal and stage in applicable_stages:
            ticket.sudo().stage_id = stage.id

        return werkzeug.utils.redirect("/my/ticket/" + str(ticket.id))

    def _get_teams(self):
        return (
            http.request.env["helpdesk.ticket.team"]
            .with_company(request.env.company.id)
            .search([("active", "=", True), ("show_in_portal", "=", True)])
            if http.request.env.user.company_id.helpdesk_mgmt_portal_select_team
            else False
        )

    def _get_categories(self, **kw):
        company = request.env.company
        category_model = http.request.env["helpdesk.ticket.category"]
        domain = [("active", "=", True), ("show_in_portal", "=", True)]
        return (
            category_model.with_company(company.id).search(domain)
            if http.request.env.user.company_id.helpdesk_mgmt_portal_select_category
            else category_model
        )

    @http.route("/new/ticket", type="http", auth="user", website=True)
    def create_new_ticket(self, **kw):
        values = self._get_create_new_ticket_values(**kw)
        return http.request.render("bunna_helpdesk.portal_create_ticket", values)

    def _get_create_new_ticket_values(self, **kw):
        session_info = http.request.env["ir.http"].session_info()
        company = request.env.company
        email = http.request.env.user.email
        name = http.request.env.user.name
        company = request.env.company
        return {
            "categories": self._get_categories(**kw),
            "teams": self._get_teams(),
            "email": email,
            "name": name,
            "ticket_team_id_required": (company.helpdesk_mgmt_portal_team_id_required),
            "ticket_category_id_required": (
                company.helpdesk_mgmt_portal_category_id_required
            ),
            "max_upload_size": session_info["max_file_upload_size"],
        }

    def _prepare_submit_ticket_vals(self, **kw):
        category = http.request.env["helpdesk.ticket.category"].browse(
            int(kw.get("category") or 0)
        )
        company = category.company_id or http.request.env.company
        partner = request.env.user.partner_id
        emp = request.env["hr.employee"].sudo().search(
            [("user_id", "=", request.env.user.id)], limit=1
        )
        Ticket = request.env["helpdesk.ticket"].sudo()
        emp_phone, emp_phone_valid = Ticket._get_employee_cbs_phone(emp)
        partner_phone = (partner.phone or "").strip() if partner else ""
        resolved_phone = (
            partner_phone
            if Ticket._is_valid_ticket_phone(partner_phone)
            else (emp_phone if emp_phone_valid else False)
        )
        vals = {
            "company_id": company.id,
            "category_id": category.id,
            "description": plaintext2html(kw.get("description")),
            "name": kw.get("subject"),
            "attachment_ids": False,
            "channel_id": request.env.ref(
                "bunna_helpdesk.helpdesk_ticket_channel_web", False
            ).id,
            "channel_type": "web_portal",
            "contact_center_agent_id": False,
            "partner_id": partner.id,
            "partner_name": partner.name,
            "partner_email": partner.email,
            "user_id": False,
        }
        if resolved_phone:
            vals["partner_phone"] = resolved_phone
        if emp:
            vals["customer_type"] = "internal"
        team = http.request.env["helpdesk.ticket.team"]
        if company.helpdesk_mgmt_portal_select_team and kw.get("team"):
            team = (
                http.request.env["helpdesk.ticket.team"]
                .sudo()
                .search(
                    [("id", "=", int(kw.get("team"))), ("show_in_portal", "=", True)]
                )
            )
            vals["team_id"] = team.id
        else:
            # Fall back to the configured default team so auto-assignment can run
            default_team_id = (
                http.request.env["ir.config_parameter"].sudo().get_param("bunna_helpdesk.default_team_id")
            )
            if not default_team_id or not str(default_team_id).isdigit():
                fallback_team = http.request.env["helpdesk.ticket.team"].sudo().search(
                    [("name", "=ilike", "Contact Center")], limit=1
                )
                if not fallback_team:
                    fallback_team = http.request.env["helpdesk.ticket.team"].sudo().search(
                        [("active", "=", True)], order="id asc", limit=1
                    )
                if fallback_team:
                    default_team_id = str(fallback_team.id)
            if default_team_id and str(default_team_id).isdigit():
                team = http.request.env["helpdesk.ticket.team"].sudo().browse(int(default_team_id))
                if team.exists():
                    vals["team_id"] = team.id
        # Need to set stage_id so that the _track_template() method is called
        # and the mail is sent automatically if applicable
        vals["stage_id"] = team._get_applicable_stages()[:1].id
        return vals

    @http.route("/submitted/ticket", type="http", auth="user", methods=["POST"], website=True, csrf=True)
    def submit_ticket(self, **kw):
        vals = self._prepare_submit_ticket_vals(**kw)
        new_ticket = request.env["helpdesk.ticket"].sudo().with_context(
            bunna_allow_portal_without_cbs=True
        ).create(vals)
        new_ticket.message_subscribe(partner_ids=request.env.user.partner_id.ids)
        uploaded_files = request.httprequest.files.getlist("attachment")
        if uploaded_files:
            for c_file in uploaded_files:
                data = c_file.read()
                if c_file.filename:
                    att = request.env["ir.attachment"].sudo().create(
                        {
                            "name": c_file.filename,
                            "res_name": new_ticket.number or new_ticket.name,
                            "datas": base64.b64encode(data),
                            "res_model": "helpdesk.ticket",
                            "res_id": new_ticket.id,
                        }
                    )
                    att.generate_access_token()
        return request.render(
            "bunna_helpdesk.ticket_submitted_success",
            {
                "ticket": new_ticket,
                "is_internal": not request.env.user.share,
            },
        )


from odoo.tools.translate import _
from odoo.tools.misc import get_lang
from odoo.addons.rating.controllers.main import Rating


class BunnaRatingController(Rating):
    """Extend core Odoo rating controller to support full 1-5 CSAT scale and public feedback for Bunna Helpdesk."""

    _RATE_OPTIONS = (
        {"value": 5, "stars": "★★★★★", "label": "5 - Excellent"},
        {"value": 4, "stars": "★★★★", "label": "4 - Good"},
        {"value": 3, "stars": "★★★", "label": "3 - Fair"},
        {"value": 2, "stars": "★★", "label": "2 - Poor"},
        {"value": 1, "stars": "★", "label": "1 - Very Poor"},
    )

    @http.route(['/rate/<string:token>', '/rate/<string:token>/<int:rate>'], type='http', auth="public", website=True)
    def action_open_rating(self, token, rate=5, **kwargs):
        if rate in (1, 2, 3, 4, 5):
            rating, record_sudo = self._get_rating_and_record(token)
            if not request.env.user._is_public() and rating.partner_id and \
                    request.env.user.partner_id.commercial_partner_id != rating.partner_id.commercial_partner_id:
                return request.render('rating.rating_external_page_invalid_partner', {
                    'model_name': request.env['ir.model']._get(rating.res_model).display_name,
                    'name': record_sudo.display_name,
                    'web_base_url': rating.get_base_url(),
                })
            lang = (rating.partner_id.lang if rating.partner_id else False) or get_lang(request.env).code
            if record_sudo._name == 'helpdesk.ticket':
                return request.env['ir.ui.view'].with_context(lang=lang)._render_template('bunna_helpdesk.public_rating_form', {
                    'rating': rating,
                    'ticket': record_sudo,
                    'token': token,
                    'rate': int(rating.rating) if rating.consumed and rating.rating else rate,
                    'existing_feedback': rating.feedback or '',
                    'rate_options': self._RATE_OPTIONS,
                })
            display_rate = 5 if rate in (4, 5) else (1 if rate in (1, 2) else 3)
            return request.env['ir.ui.view'].with_context(lang=lang)._render_template('rating.rating_external_page_submit', {
                'rating': rating,
                'token': token,
                'rate_names': {
                    5: _("Happy / Satisfied"),
                    3: _("Neutral / Fair"),
                    1: _("Unhappy / Poor"),
                },
                'rate': display_rate,
            })
        return super().action_open_rating(token, rate, **kwargs)

    @http.route(['/rate/<string:token>/submit_feedback'], type="http", auth="public", methods=['POST', 'GET'], website=True, csrf=True)
    def action_submit_rating(self, token, rate=0, **kwargs):
        rating, record_sudo = self._get_rating_and_record(token)
        if request.httprequest.method == "POST":
            try:
                rate_val = float(rate)
            except (ValueError, TypeError):
                rate_val = 5.0
            if rate_val < 1.0 or rate_val > 5.0:
                rate_val = max(1.0, min(5.0, rate_val))
            clean_feedback = (kwargs.get('feedback') or '').strip()
            record_sudo.rating_apply(
                rate_val,
                rating=rating,
                feedback=clean_feedback,
                subtype_xmlid=None,
            )
        lang = (rating.partner_id.lang if rating.partner_id else False) or get_lang(request.env).code
        if record_sudo._name == 'helpdesk.ticket':
            return request.env['ir.ui.view'].with_context(lang=lang)._render_template('bunna_helpdesk.public_rating_thank_you', {
                'web_base_url': rating.get_base_url(),
                'rating': rating,
                'ticket': record_sudo,
            })
        return request.env['ir.ui.view'].with_context(lang=lang)._render_template('rating.rating_external_page_view', {
            'web_base_url': rating.get_base_url(),
            'rating': rating,
        })
