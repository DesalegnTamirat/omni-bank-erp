# -*- coding: utf-8 -*-
from odoo import http, fields
from odoo.http import request


class HelpdeskEscalationPopupController(http.Controller):

    @http.route("/bunna_helpdesk/get_pending_escalations", type="jsonrpc", auth="user")
    def get_pending_escalations(self):
        """Fetch unacknowledged escalation pop-up notifications for current logged-in user."""
        user = request.env.user
        popups = request.env["helpdesk.ticket.escalation.popup"].sudo().search([
            ("user_id", "=", user.id),
            ("is_acknowledged", "=", False),
        ], order="priority desc, escalation_date desc, id desc")

        data = []
        seen_ticket_ids = set()
        stale_popups = request.env["helpdesk.ticket.escalation.popup"].sudo()

        for p in popups:
            ticket = p.ticket_id
            if not ticket or not ticket.exists():
                stale_popups |= p
                continue

            # Deduplication: only one notification per ticket
            if ticket.id in seen_ticket_ids:
                stale_popups |= p
                continue

            seen_ticket_ids.add(ticket.id)
            priority_val = ticket.priority or "1"
            priority_sel = dict(ticket._fields["priority"].selection or [])
            data.append({
                "id": p.id,
                "ticket_id": ticket.id,
                "ticket_number": p.ticket_number or ticket.name,
                "ticket_name": p.ticket_name or "",
                "priority": priority_val,
                "priority_label": priority_sel.get(priority_val, "Medium"),
                "is_unread": not bool(p.is_acknowledged),
                "customer_name": p.customer_name or "N/A",
                "customer_phone": p.customer_phone or "N/A",
                "customer_account": p.customer_account or "",
                "issue_description": (p.issue_description or "")[:150],
                "escalation_level_name": p.escalation_level_name or "Escalation",
                "escalated_by_name": p.escalated_by_id.name if p.escalated_by_id else "System",
                "escalation_date": p.escalation_date.strftime("%Y-%m-%d %H:%M:%S") if p.escalation_date else "",
                "operating_unit_name": p.operating_unit_id.name if p.operating_unit_id else "",
            })

        # Automatically acknowledge duplicates/stale records so they never show again
        if stale_popups:
            stale_popups.action_acknowledge()

        return data

    @http.route("/bunna_helpdesk/acknowledge_escalation", type="jsonrpc", auth="user")
    def acknowledge_escalation(self, popup_id=None, ticket_id=None):
        """Mark escalation pop-up as acknowledged."""
        user = request.env.user
        Popup = request.env["helpdesk.ticket.escalation.popup"].sudo()
        domain = [("user_id", "=", user.id), ("is_acknowledged", "=", False)]

        popups_to_ack = Popup
        if popup_id:
            p = Popup.browse(int(popup_id))
            if p.exists() and p.user_id.id == user.id:
                if not ticket_id and p.ticket_id:
                    ticket_id = p.ticket_id.id
                popups_to_ack |= p
        if ticket_id:
            ticket_popups = Popup.search(domain + [("ticket_id", "=", ticket_id)])
            popups_to_ack |= ticket_popups

        if popups_to_ack:
            popups_to_ack.action_acknowledge()

        return {"status": "ok"}
