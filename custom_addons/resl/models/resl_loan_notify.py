# -*- coding: utf-8 -*-
"""Every to-do that RESL raises for somebody (guarantor request, approval,
disbursement, agreement ...) is also shown in that person's notifications
(the bell / inbox), not only as a to-do.

Done in one place: when a to-do is scheduled on a loan, an inbox notification
is sent to the same person at the end of the transaction - unless the code
already sent that person a notification for the loan in the same transaction
(so nobody gets it twice).
"""
import logging

from odoo import _, models

_logger = logging.getLogger(__name__)

_KEY_TODO = 'resl_todo_notify'
_KEY_SENT = 'resl_inbox_sent'


_RESL_LOAN = 'resl.loan'


class ReslLoanNotify(models.Model):
    _inherit = _RESL_LOAN

    def activity_schedule(self, act_type_xmlid='', date_deadline=None, summary='', note='', **act_values):
        activities = super().activity_schedule(
            act_type_xmlid=act_type_xmlid, date_deadline=date_deadline,
            summary=summary, note=note, **act_values)
        try:
            self._resl_queue_todo_notifications(activities, summary, note)
        except Exception:
            _logger.exception("Could not queue the inbox notification for a RESL to-do")
        return activities

    def message_notify(self, *args, **kwargs):
        try:
            data = self.env.cr.precommit.data.setdefault(_KEY_SENT, set())
            partner_ids = kwargs.get('partner_ids') or []
            for loan in self:
                for pid in partner_ids:
                    data.add((loan.id, pid if isinstance(pid, int) else getattr(pid, 'id', pid)))
        except Exception:
            _logger.exception("Could not record a RESL inbox notification")
        return super().message_notify(*args, **kwargs)

    def _notify_get_recipients(self, message, msg_vals=False, **kwargs):
        """Every RESL notification goes to the person's inbox (the bell and the
        Discuss inbox), whatever their "Handle by Emails" preference is: this is
        Odoo's own mechanism (the recipient's 'notif' type), so the message is
        also pushed to the browser at once. Without it, a user set to "Handle by
        Emails" gets an e-mail only - and nothing at all when no outgoing mail
        server is configured."""
        recipients = super()._notify_get_recipients(message, msg_vals=msg_vals, **kwargs)
        for rec in recipients:
            if rec.get('uid') and rec.get('notif') == 'email':
                rec['notif'] = 'inbox'
        return recipients

    def _resl_queue_todo_notifications(self, activities, summary, note):
        todo = self.env.cr.precommit.data.setdefault(_KEY_TODO, [])
        first = not todo
        for act in activities:
            if act.res_model != _RESL_LOAN or not act.user_id or not act.res_id:
                continue
            todo.append((act.res_id, act.user_id.id, summary or act.summary or '', note or ''))
        if todo and first:
            self.env.cr.precommit.add(self._resl_flush_todo_notifications)

    def _resl_flush_todo_notifications(self):
        data = self.env.cr.precommit.data
        todo = data.pop(_KEY_TODO, [])
        sent = data.setdefault(_KEY_SENT, set())
        done = set()
        for loan_id, user_id, summary, note in todo:
            try:
                user = self.env['res.users'].sudo().browse(user_id)
                loan = self.env[_RESL_LOAN].sudo().browse(loan_id).exists()
                if not (loan and user.exists() and user.partner_id) or user.id == self.env.user.id:
                    continue
                key = (loan.id, user.partner_id.id)
                if key in sent or key in done:
                    continue
                done.add(key)
                loan.message_notify(
                    partner_ids=[user.partner_id.id],
                    subject=summary or _("Loan %s") % loan.name,
                    body=note or summary or _("Loan %s needs your attention.") % loan.name,
                )
            except Exception:
                _logger.exception("Could not send the inbox notification for loan %s", loan_id)
