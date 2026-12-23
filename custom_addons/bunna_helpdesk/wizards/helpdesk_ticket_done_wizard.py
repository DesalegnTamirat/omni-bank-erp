# -*- coding: utf-8 -*-
import logging
import threading

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
import odoo.tools as tools

_logger = logging.getLogger(__name__)


class HelpdeskTicketDoneWizard(models.TransientModel):
    _name = "helpdesk.ticket.done.wizard"
    _description = "Helpdesk Ticket Completion & Agent Response Wizard"

    ticket_id = fields.Many2one(
        "helpdesk.ticket",
        string="Ticket",
        required=True,
        readonly=True,
    )
    ticket_number = fields.Char(related="ticket_id.number", string="Ticket Number", readonly=True)
    ticket_name = fields.Char(related="ticket_id.name", string="Sub Service", readonly=True)
    current_stage_id = fields.Many2one(related="ticket_id.stage_id", string="Current Stage", readonly=True)
    customer_request_details = fields.Text(related="ticket_id.customer_request_details", string="Customer Inquiry", readonly=True)
    target_stage_id = fields.Many2one("helpdesk.ticket.stage", string="Target Stage")

    root_case = fields.Char(
        string="Root Case",
        required=True,
        help="Identified root cause or core category for this customer issue.",
    )

    is_escalated = fields.Boolean(
        string="Is Escalated Ticket",
        compute="_compute_is_escalated",
        store=True,
        readonly=False,
    )
    resolution = fields.Text(
        string="Case Resolution",
        help="Mandatory: Document the reason for resolving the issue, actions taken, and final solution.",
    )
    agent_response = fields.Text(
        string="Agent Response",
        help="Initial response / notes provided by the agent.",
    )
    escalated_agent_response = fields.Text(
        string="Escalated Resolution / Response",
        help="Detail the resolution steps and guidance provided by the escalated specialist/operating unit.",
    )
    save_to_kb = fields.Boolean(
        string="Save to Knowledge Base",
        default=True,
        help="If checked, this resolution will be published to the Helpdesk Knowledge Base for future agent guidance.",
    )
    kb_title = fields.Char(
        string="Knowledge Base Article Title",
        help="Optional title for the KB article. Defaults to inquiry summary or ticket title.",
    )
    notify_customer = fields.Boolean(
        string="Notify Customer",
        default=False,
        help="Button ON/OFF: If enabled, dispatches an SMS or Email notification to the customer informing them that their issue has been resolved.",
    )
    notification_channel = fields.Selection(
        selection=[
            ("sms", "SMS"),
            ("email", "Email"),
        ],
        string="Notification Channel",
        default="sms",
        help="Drop-down SMS and email: Select whether to dispatch notification via SMS or Email.",
    )

    @api.depends("ticket_id", "ticket_id.is_escalated", "ticket_id.is_reopened", "ticket_id.stage_id", "ticket_id.escalation_level", "ticket_id.agent_action_taken")
    def _compute_is_escalated(self):
        for wiz in self:
            ticket = wiz.ticket_id
            if ticket:
                stage_name = (ticket.stage_id.name or "").lower() if ticket.stage_id else ""
                has_initial = bool(ticket.agent_action_taken and ticket.agent_action_taken.strip())
                wiz.is_escalated = bool(
                    ticket.is_escalated
                    or ticket.is_reopened
                    or has_initial
                    or "escalat" in stage_name
                    or (ticket.escalation_level and ticket.escalation_level > 1)
                    or self.env.context.get("default_is_escalated")
                )
            else:
                wiz.is_escalated = bool(self.env.context.get("default_is_escalated", False))

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        ticket_id = self.env.context.get("default_ticket_id") or self.env.context.get("active_id")
        if ticket_id:
            ticket = self.env["helpdesk.ticket"].browse(ticket_id)
            if ticket.exists():
                res["ticket_id"] = ticket.id
                stage_name = (ticket.stage_id.name or "").lower() if ticket.stage_id else ""
                has_initial = bool(ticket.agent_action_taken and ticket.agent_action_taken.strip())
                is_esc = bool(
                    ticket.is_escalated
                    or ticket.is_reopened
                    or has_initial
                    or "escalat" in stage_name
                    or (ticket.escalation_level and ticket.escalation_level > 1)
                    or self.env.context.get("default_is_escalated")
                )
                res["is_escalated"] = is_esc
                res["root_case"] = ticket.inquiry_summary or ""
                res["agent_response"] = ticket.agent_action_taken or ""
                res["escalated_agent_response"] = ""
                res["resolution"] = ticket.resolution or ticket.escalated_agent_response or ticket.agent_action_taken or ""
                if not res.get("kb_title"):
                    sub_title = ticket.service_sub_category_id.name if ticket.service_sub_category_id else (ticket.service_id.name if ticket.service_id else (ticket.inquiry_summary or ticket.name or ticket.number))
                    res["kb_title"] = sub_title
        return res

    def action_confirm_done(self):
        self.ensure_one()
        ticket = self.ticket_id
        if ticket:
            ticket._check_escalation_action_allowed(_("resolve"))
        stage_name = (ticket.stage_id.name or "").lower() if ticket and ticket.stage_id else ""
        if ticket and (ticket.closed or (ticket.stage_id and ticket.stage_id.closed) or any(w in stage_name for w in ("close", "reject"))):
            raise ValidationError(_("Ticket '%s' is %s. You must first Reopen the ticket before resolving it.") % (ticket.number or ticket.name, ticket.stage_id.name or "terminal"))
        has_initial = bool(ticket and ticket.agent_action_taken and ticket.agent_action_taken.strip())
        is_esc = bool(
            self.is_escalated
            or (ticket and ticket.is_escalated)
            or (ticket and ticket.is_reopened)
            or has_initial
            or "escalat" in stage_name
            or (ticket and ticket.escalation_level and ticket.escalation_level > 1)
        )

        if not self.root_case or not self.root_case.strip():
            raise ValidationError(_("Please enter the Root Case before completing the ticket."))
        root_case_val = self.root_case.strip()

        response_text = (self.resolution or self.escalated_agent_response or self.agent_response or "").strip()
        if not response_text:
            raise ValidationError(_("Please enter the Case Resolution before completing the ticket."))

        if is_esc:
            vals = {
                "inquiry_summary": root_case_val,
                "escalated_agent_response": response_text,
                "resolution": response_text,
            }
        else:
            vals = {
                "inquiry_summary": root_case_val,
                "agent_action_taken": response_text,
                "resolution": response_text,
            }

        user = self.env.user
        is_frontline = (
            user.has_group("bunna_helpdesk.group_helpdesk_front_line")
            or user.has_group("bunna_helpdesk.group_helpdesk_contact_center_front_line")
            or user.has_group("bunna_helpdesk.group_helpdesk_contact_center")
            or getattr(user, "helpdesk_role", "") in ("contact_center", "contact_center_front_line", "front_line", "support")
        )
        is_backline = (
            user.has_group("bunna_helpdesk.group_helpdesk_back_line")
            or user.has_group("bunna_helpdesk.group_helpdesk_contact_center_back_line")
            or user.has_group("bunna_helpdesk.group_helpdesk_team_leader")
            or user.has_group("bunna_helpdesk.group_helpdesk_contact_center_team_leader")
            or user.has_group("bunna_helpdesk.group_helpdesk_manager")
            or user.has_group("bunna_helpdesk.group_helpdesk_contact_center_director")
            or user.has_group("base.group_erp_manager")
            or getattr(user, "helpdesk_role", "") in ("back_line", "contact_center_back_line", "team_leader", "contact_center_team_leader", "contact_center_director", "manager", "admin")
        )

        # A user has exactly one Helpdesk role. The role decides the route, so a Front-line
        # agent who also holds a Back-line group still sends the ticket to Review.
        role = getattr(user, "helpdesk_role", "") or ""
        routes_to_review = (
            role in ("contact_center", "contact_center_front_line", "front_line")
            if role
            else (is_frontline and not is_backline)
        )

        if routes_to_review and not ticket.is_audit_approved:
            # Once Front-line Agent initiates resolution (fresolve), it moves to Review Stage
            # where Contact Center Back-line Team (Getaye) audits and approves the registered case.
            review_stage = self.env["helpdesk.ticket.stage"].search(
                ["|", ("name", "=ilike", "Review"), ("name", "=ilike", "Under Review")], limit=1
            )
            if not review_stage:
                review_stage = self.env["helpdesk.ticket.stage"].create({
                    "name": "Review",
                    "sequence": 4,
                    "closed": False,
                    "company_id": ticket.company_id.id or self.env.company.id or 1,
                })
            vals["stage_id"] = review_stage.id
            vals["is_under_review"] = True
            vals["is_audit_approved"] = False
            vals["review_submitted_by_id"] = user.id
            vals["review_submitted_at"] = fields.Datetime.now()

            # Route ticket to Contact Center Back-line agent for audit review
            bl_user = ticket._find_target_backline_user()
            if bl_user:
                vals["user_id"] = bl_user.id

            ticket.sudo().with_context(from_done_wizard=True, skip_ou_user_constraint=True).write(vals)

            bl_info = f"<br/>• <strong>Assigned Back-line Auditor:</strong> {bl_user.name}" if bl_user else ""
            ticket.sudo().message_post(
                body=_(
                    "<div><strong>📋 Front-line Resolution (fresolve) ➔ Sent to Contact Center Back-line for Review</strong><br/>"
                    "• <strong>Front-line Agent:</strong> %s<br/>"
                    "• <strong>Root Case:</strong> %s<br/>"
                    "• <strong>Resolution / Response:</strong> %s%s<br/>"
                    "• <strong>Status:</strong> Case moved to <strong>Review Stage</strong> awaiting Back-line audit &amp; approval "
                    "to verify documentation and confirm resolution reason accuracy.</div>"
                ) % (user.name, root_case_val, response_text, bl_info),
                author_id=user.partner_id.id,
                subtype_xmlid="mail.mt_note",
                body_is_html=True,
            )

            if bl_user:
                try:
                    ticket.sudo().activity_schedule(
                        "mail.mail_activity_data_todo",
                        summary=_("Audit & Review Front-Line Resolved Ticket"),
                        note=_(
                            "Front-line agent %s submitted this ticket for resolution review. Please audit and verify case registration, root cause, and resolution."
                        ) % user.name,
                        user_id=bl_user.id,
                    )
                except Exception:
                    pass

            return {"type": "ir.actions.act_window_close"}
        else:
            # Audit has been approved by Back-line OR resolver is Back-line/Manager:
            # Complete the final resolution!
            done_stage = self.target_stage_id
            if not done_stage:
                done_stage = self.env["helpdesk.ticket.stage"].search(
                    ["|", ("name", "ilike", "resolve"), ("name", "ilike", "resolved")], limit=1
                )
            if not done_stage:
                done_stage = self.env["helpdesk.ticket.stage"].search(
                    [("name", "ilike", "done")], limit=1
                )
            if not done_stage:
                done_stage = self.env["helpdesk.ticket.stage"].search(
                    [("closed", "=", True)], limit=1
                )

            fl_submitter = ticket.review_submitted_by_id
            if not fl_submitter and ticket.is_under_review:
                fl_submitter = (
                    (
                        ticket.contact_center_agent_id.user_id
                        if ticket.contact_center_agent_id and ticket.contact_center_agent_id.user_id
                        else False
                    )
                    or (
                        ticket.create_uid
                        if ticket.create_uid and not ticket.create_uid.share and ticket.create_uid.id not in (1, 2)
                        else False
                    )
                )

            if done_stage:
                vals["stage_id"] = done_stage.id
            vals["is_resolved"] = True
            vals["is_under_review"] = False
            vals["closed_date"] = fields.Datetime.now()

            is_backline_confirming_fl = bool(
                is_backline
                and fl_submitter
                and fl_submitter.id != user.id
                and not ticket.is_escalated
                and ticket.escalation_level <= 1
            )
            if is_backline_confirming_fl:
                # Back-line auditing/confirming a Front-line resolution:
                # Back-line gets reviewed_by_id credit; Front-line keeps resolved_by_id and assignee.
                vals["reviewed_by_id"] = user.id
                vals["reviewed_at"] = fields.Datetime.now()
                vals["review_decision"] = "approved"
                vals["is_audit_approved"] = True
                vals["resolved_by_id"] = fl_submitter.id
                vals["user_id"] = fl_submitter.id
                resolver_user = fl_submitter
            else:
                resolver_user = fl_submitter if (is_frontline and fl_submitter) else user
                vals["resolved_by_id"] = resolver_user.id
                if fl_submitter and (is_frontline or not ticket.is_escalated):
                    vals["user_id"] = fl_submitter.id

            ticket.sudo().with_context(from_done_wizard=True, skip_ou_user_constraint=True).write(vals)

            auditor_user = user if is_backline_confirming_fl else ticket.reviewed_by_id
            auditor_info = f"<br/>• <strong>Audit Verified By:</strong> {auditor_user.name}" if auditor_user else ""
            ticket.with_context(mail_notify_force_send=False).sudo().message_post(
                body=_(
                    "<div><strong>🎉 Ticket Officially Resolved by Agent %s</strong><br/>"
                    "• <strong>Resolved By:</strong> %s%s<br/>"
                    "• <strong>Root Case:</strong> %s<br/>"
                    "• <strong>Resolution:</strong> %s<br/>"
                    "• <strong>Status:</strong> Case transitioned to <strong>Resolved</strong>.</div>"
                ) % (resolver_user.name, resolver_user.name, auditor_info, root_case_val, response_text),
                author_id=user.partner_id.id,
                subtype_xmlid="mail.mt_comment",
                body_is_html=True,
            )

        # Save to Knowledge Base if checked
        kb_article = False
        if self.save_to_kb:
            kb_title = (self.kb_title or ticket.inquiry_summary or ticket.name or ticket.number).strip()
            content_parts = []
            if ticket.customer_request_details:
                details_html = tools.html_escape(ticket.customer_request_details).replace("\n", "<br/>")
                content_parts.append(f"<h3>Customer Inquiry / Issue Context</h3><p>{details_html}</p>")

            if is_esc and ticket.agent_action_taken:
                escalater_html = tools.html_escape(ticket.agent_action_taken.strip()).replace("\n", "<br/>")
                content_parts.append(f"<h3>Initial Agent Response (Escalater)</h3><p>{escalater_html}</p>")
                action_html = tools.html_escape(response_text).replace("\n", "<br/>")
                content_parts.append(f"<h3>Escalated Specialist Resolution</h3><p>{action_html}</p>")
            else:
                action_html = tools.html_escape(response_text).replace("\n", "<br/>")
                content_parts.append(f"<h3>Standard Resolution Steps / Guidance</h3><p>{action_html}</p>")

            meta_info = f"<hr/><p><small><em>Authored from Ticket {ticket.display_name} on {fields.Datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</em></small></p>"
            full_content = "".join(content_parts) + meta_info

            author_user = ticket.user_id or self.env.user
            emp = self.env["hr.employee"].sudo().search([("user_id", "=", author_user.id)], limit=1)
            authoring_ou = ticket.operating_unit_id or (emp.default_operating_unit_id if emp else False)

            kb_article = self.env["helpdesk.knowledge.article"].create({
                "name": kb_title,
                "agent_response": response_text,
                "service_family_id": ticket.service_family_id.id if ticket.service_family_id else False,
                "service_id": ticket.service_id.id if ticket.service_id else False,
                "sub_category_id": ticket.service_sub_category_id.id if ticket.service_sub_category_id else False,
                "operating_unit_id": authoring_ou.id if authoring_ou else False,
                "tag_ids": [(6, 0, ticket.tag_ids.ids)] if ticket.tag_ids else False,
                "author_id": author_user.id,
                "content": full_content,
                "state": "published",
            })
            ticket.with_context(mail_notrack=True, skip_ou_user_constraint=True).sudo().write({"kb_article_id": kb_article.id})

        # Post chatter note
        kb_note = f"<br/>• <strong>Knowledge Base Article:</strong> {kb_article.name} (Published)" if kb_article else ""
        if is_esc:
            escalater_note = f"<br/>• <strong>Initial Escalater Response:</strong> {ticket.agent_action_taken}" if ticket.agent_action_taken else ""
            ticket.with_context(bunna_suppress_follower_notify=True, mail_notify_force_send=False).sudo().message_post(
                body=f"<div><strong>✅ Ticket Resolved</strong><br/>"
                     f"• <strong>Resolved By (Escalated Specialist):</strong> {self.env.user.name}"
                     f"{escalater_note}<br/>"
                     f"• <strong>Case Resolution:</strong> {response_text}"
                     f"{kb_note}</div>",
                author_id=user.partner_id.id,
                subtype_xmlid="mail.mt_note",
                body_is_html=True,
            )
        else:
            ticket.with_context(bunna_suppress_follower_notify=True, mail_notify_force_send=False).sudo().message_post(
                body=f"<div><strong>✅ Ticket Resolved</strong><br/>"
                     f"• <strong>Resolved By:</strong> {self.env.user.name}<br/>"
                     f"• <strong>Agent Response:</strong> {response_text}"
                     f"{kb_note}</div>",
                author_id=user.partner_id.id,
                subtype_xmlid="mail.mt_note",
                body_is_html=True,
            )

        if self.notify_customer:
            channel = self.notification_channel or "sms"
            ticket._bunna_dispatch_after_commit("completion", channels=(channel,), reset_flags=True)

        return {"type": "ir.actions.act_window_close"}
