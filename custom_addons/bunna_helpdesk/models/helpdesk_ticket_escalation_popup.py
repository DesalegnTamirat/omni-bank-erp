# -*- coding: utf-8 -*-
from odoo import api, fields, models, tools, _


class HelpdeskTicketEscalationPopup(models.Model):
    _name = "helpdesk.ticket.escalation.popup"
    _description = "Escalated Ticket Pop-Up Notification"
    _order = "is_acknowledged asc, priority desc, escalation_date desc, id desc"

    ticket_id = fields.Many2one(
        "helpdesk.ticket",
        string="Ticket",
        required=True,
        ondelete="cascade",
        index=True,
    )
    user_id = fields.Many2one(
        "res.users",
        string="Concerned Person / Assignee",
        required=True,
        ondelete="cascade",
        index=True,
    )
    ticket_number = fields.Char(related="ticket_id.number", readonly=True, store=True, string="Ticket Number")
    priority = fields.Selection(related="ticket_id.priority", readonly=True, store=True, string="Priority", index=True)
    ticket_name = fields.Char(related="ticket_id.name", readonly=True, string="Sub Service")
    customer_name = fields.Char(related="ticket_id.customer_name", readonly=True, store=True, string="Customer Name")
    customer_phone = fields.Char(related="ticket_id.partner_phone", readonly=True, store=True, string="Customer Phone")
    customer_account = fields.Char(related="ticket_id.account_number", readonly=True, store=True, string="Account Number")
    issue_description = fields.Text(related="ticket_id.customer_request_details", readonly=True, store=True, string="Issue Description")
    escalation_level_name = fields.Char(string="Escalation Stage")
    escalated_by_id = fields.Many2one("res.users", string="Escalated By")
    escalation_date = fields.Datetime(string="Escalation Date & Time", default=fields.Datetime.now)
    operating_unit_id = fields.Many2one(related="ticket_id.operating_unit_id", readonly=True, store=True, string="Responsible Operating Unit")
    is_acknowledged = fields.Boolean(string="Acknowledged", default=False, index=True)
    acknowledged_at = fields.Datetime(string="Acknowledged At")

    @tools.ormcache("user_id")
    def _get_pending_ticket_ids_for_user(self, user_id):
        if not user_id:
            return frozenset()
        return frozenset(
            self.sudo()
            .search([("user_id", "=", user_id), ("is_acknowledged", "=", False)])
            .mapped("ticket_id")
            .ids
        )

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        self.env.registry.clear_cache()
        return records

    def write(self, vals):
        res = super().write(vals)
        if any(k in vals for k in ("is_acknowledged", "user_id", "ticket_id")):
            self.env.registry.clear_cache()
        return res

    def unlink(self):
        res = super().unlink()
        self.env.registry.clear_cache()
        return res

    def action_view_ticket(self):
        """Acknowledge notification and open the escalated ticket in form view."""
        self.ensure_one()
        self.action_acknowledge()
        return {
            "name": _("Escalated Ticket %s") % (self.ticket_number or self.ticket_name),
            "type": "ir.actions.act_window",
            "res_model": "helpdesk.ticket",
            "res_id": self.ticket_id.id,
            "view_mode": "form",
            "target": "current",
        }

    def action_acknowledge(self):
        """Mark notifications as acknowledged and batch-deduplicate any siblings."""
        if not self:
            return True
        now = fields.Datetime.now()
        vals = {"is_acknowledged": True, "acknowledged_at": now}
        self.write(vals)

        pairs = {(rec.ticket_id.id, rec.user_id.id) for rec in self if rec.ticket_id and rec.user_id}
        if pairs:
            ticket_ids = list({tid for tid, _uid in pairs})
            user_ids = list({uid for _tid, uid in pairs})
            candidates = self.sudo().search([
                ("ticket_id", "in", ticket_ids),
                ("user_id", "in", user_ids),
                ("is_acknowledged", "=", False),
                ("id", "not in", self.ids),
            ])
            siblings = candidates.filtered(lambda p: (p.ticket_id.id, p.user_id.id) in pairs)
            if siblings:
                siblings.write(vals)
        return True
