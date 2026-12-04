# -*- coding: utf-8 -*-

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class EmployeeTransferRejectWizard(models.TransientModel):
    _name = "employee.transfer.reject.wizard"
    _description = "Reject Transfer Request Wizard"

    transfer_request_id = fields.Many2one(
        "employee.transfer.request",
        string="Transfer Request",
        required=True,
        readonly=True,
    )
    employee_id = fields.Many2one(
        related="transfer_request_id.employee_id",
        string="Requesting Employee",
        readonly=True,
    )
    requested_operating_unit_id = fields.Many2one(
        related="transfer_request_id.requested_operating_unit_id",
        string="Requested Branch/Unit",
        readonly=True,
    )
    rejection_reason = fields.Text(
        string="Reason for Rejection",
        required=True,
        help="Detailed explanation of why this transfer request is being rejected. This reason will be visible to the requesting employee.",
    )

    def action_confirm_reject(self):
        self.ensure_one()
        req = self.transfer_request_id
        if not req:
            raise ValidationError(_("No transfer request found to reject."))

        if not self.rejection_reason or not self.rejection_reason.strip():
            raise ValidationError(_("Please provide a reason for rejecting this transfer request."))

        current_user = self.env.user
        today = fields.Date.context_today(self)

        req.with_context(bypass_submit_lock=True, skip_lock_check=True).sudo().write({
            "state": "rejected",
            "rejection_reason": self.rejection_reason.strip(),
            "rejected_date": today,
            "rejected_by_user_id": current_user.id,
        })
        if hasattr(req, "_clear_preliminary_assignment_on_emp"):
            req._clear_preliminary_assignment_on_emp()

        # Post message in chatter
        msg_body = _(
            "<b>Transfer Request Rejected by HR (%s)</b><br/><b>Rejection Reason:</b> %s"
        ) % (current_user.name, self.rejection_reason.strip())
        req.message_post(body=msg_body)

        # Notify employee if user account exists
        if req.employee_id and req.employee_id.user_id:
            try:
                req.activity_schedule(
                    "mail.mail_activity_data_todo",
                    summary=_("Transfer Request Rejected"),
                    note=_("Your transfer request (%s) has been rejected by HR.<br/><b>Reason:</b> %s") % (req.name, self.rejection_reason.strip()),
                    user_id=req.employee_id.user_id.id,
                )
            except Exception:
                pass

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Transfer Request Rejected"),
                "message": _("The transfer request has been rejected."),
                "type": "warning",
                "sticky": False,
                "next": {"type": "ir.actions.act_window_close"},
            },
        }
