"""A guarantor asks to be replaced.

1. An accepted guarantor presses "Request Replacement".
2. The requester is notified and presses "Accept and Replace", which opens the
   normal Replace Guarantor dialog for that guarantor.
3. The old guarantor stays on the request until the new guarantor has accepted
   AND signed the agreement.
4. Days are counted from the guarantor's request. At the limit set in
   Configuration > Settings the request turns red, and the requester and the
   Head Office replacers are notified (once, by a daily scheduled action).
"""
import logging

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)

_LIVE = ('draft', 'pending', 'accepted')
_DAYS_PARAM = 'resl.release_overdue_days'
_DEFAULT_DAYS = 7


class ReslLoanGuaranteeRelease(models.Model):
    _inherit = 'resl.loan.guarantee'

    release_requested = fields.Boolean(
        string="Asked to be Replaced", readonly=True, copy=False, tracking=True)
    release_requested_on = fields.Datetime(
        string="Asked On", readonly=True, copy=False)
    release_overdue_notified = fields.Boolean(readonly=True, copy=False)

    def write(self, vals):
        # A line that leaves "accepted" (replaced, rejected, revived ...) no
        # longer carries an open replacement request.
        if vals.get('state') and vals['state'] != 'accepted':
            vals = dict(vals, release_requested=False, release_requested_on=False,
                        release_overdue_notified=False)
        return super().write(vals)


class ReslLoanGuarantorRelease(models.Model):
    _inherit = 'resl.loan'

    can_request_release = fields.Boolean(compute='_compute_release')
    can_accept_release = fields.Boolean(compute='_compute_release')
    release_notice = fields.Char(compute='_compute_release')

    release_asked_by = fields.Char(string="Asked By", compute='_compute_release_age')
    release_asked_on = fields.Datetime(string="Asked On", compute='_compute_release_age')
    release_days = fields.Integer(string="Days Waiting", compute='_compute_release_age')
    release_overdue = fields.Boolean(string="Overdue", compute='_compute_release_age')
    release_step = fields.Char(string="Waiting For", compute='_compute_release_age')

    # ── waiting time ──────────────────────────────────────────────────────

    @api.model
    def _release_day_limit(self):
        value = self.env['ir.config_parameter'].sudo().get_param(_DAYS_PARAM, _DEFAULT_DAYS)
        try:
            return max(int(value), 1)
        except (TypeError, ValueError):
            return _DEFAULT_DAYS

    def _waiting_release_lines(self):
        """Every guarantor who asked and has not been released yet, including
        those whose replacement has not signed."""
        self.ensure_one()
        loan = self.sudo()
        if loan.status == 'rejected' or loan.settlement_status == 'settled':
            return loan.guarantor_line_ids.browse()
        return loan.guarantor_line_ids.filtered(
            lambda l: l.active and l.state == 'accepted' and l.release_requested)

    def _days_since(self, moment):
        """Calendar days since `moment`, in the user's time zone."""
        if not moment:
            return 0
        asked = fields.Datetime.context_timestamp(self, moment).date()
        return max((fields.Date.context_today(self) - asked).days, 0)

    @api.depends_context('uid', 'tz')
    @api.depends('status', 'settlement_status', 'guarantor_line_ids.state',
                 'guarantor_line_ids.active', 'guarantor_line_ids.release_requested')
    def _compute_release_age(self):
        limit = self._release_day_limit()
        for loan in self:
            lines = loan._waiting_release_lines()
            dates = [d for d in lines.mapped('release_requested_on') if d]
            oldest = min(dates) if dates else False
            days = loan._days_since(oldest)
            loan.release_asked_by = ", ".join(lines.mapped('guarantor_id.name')) or False
            loan.release_asked_on = oldest
            loan.release_days = days
            loan.release_overdue = bool(oldest) and days >= limit
            if not lines:
                loan.release_step = False
            elif any(not l.is_superseded for l in lines):
                loan.release_step = _("Requester to choose a new guarantor")
            else:
                loan.release_step = _("New guarantor to accept and sign")

    # ── daily check ───────────────────────────────────────────────────────

    def _release_recipients(self):
        """The requester, plus HO / HR Approvers (who may replace a guarantor
        for any employee) and whoever they delegate to."""
        self.ensure_one()
        users = self.sudo().employee_id.user_id
        for xmlid in self._HO_REPLACEMENT_GROUPS:
            group = self.env.ref(xmlid, raise_if_not_found=False)
            if not group:
                continue
            for user in group.sudo().all_user_ids:
                users |= user._resl_notify_users()
        return users.sudo().filtered(lambda u: u.active and u.partner_id)

    @api.model
    def _cron_check_guarantor_release(self):
        limit = self._release_day_limit()
        lines = self.env['resl.loan.guarantee'].sudo().search([
            ('release_requested', '=', True),
            ('release_overdue_notified', '=', False),
            ('state', '=', 'accepted'),
        ])
        for line in lines:
            loan = line.loan_id.sudo()
            if not loan.active or line not in loan._waiting_release_lines():
                continue
            days = loan._days_since(line.release_requested_on)
            if days < limit:
                continue
            try:
                with self.env.cr.savepoint():
                    partners = loan._release_recipients().mapped('partner_id')
                    if not partners:
                        continue
                    loan.message_notify(
                        partner_ids=partners.ids,
                        subject=_("Overdue guarantor replacement: %s") % loan.name,
                        body=_(
                            "Guarantor %(g)s asked %(days)s days ago to be replaced on loan "
                            "%(loan)s of %(borrower)s, and the replacement is not finished."
                        ) % {'g': line.guarantor_id.name, 'days': days, 'loan': loan.name,
                             'borrower': loan.employee_id.name},
                    )
                    line.write({'release_overdue_notified': True})
            except Exception:
                _logger.exception("Overdue replacement notice failed for loan %s", loan.id)

    def _my_releasable_lines(self):
        """The current user's own guarantee lines that may ask to be replaced."""
        self.ensure_one()
        emp = self.env.user.employee_id
        loan = self.sudo()
        if not emp or loan.status == 'rejected' or loan.settlement_status == 'settled':
            return loan.guarantor_line_ids.browse()
        return loan.guarantor_line_ids.filtered(
            lambda l: l.active and l.state == 'accepted' and l.guarantor_id.id == emp.id
            and not l.release_requested and not l.is_superseded)

    def _open_release_lines(self):
        """Lines waiting for the requester to choose a new guarantor."""
        self.ensure_one()
        return self.sudo().guarantor_line_ids.filtered(
            lambda l: l.active and l.state == 'accepted'
            and l.release_requested and not l.is_superseded)

    @api.depends_context('uid')
    @api.depends('status', 'settlement_status', 'employee_id',
                 'guarantor_line_ids.state', 'guarantor_line_ids.active',
                 'guarantor_line_ids.release_requested')
    def _compute_release(self):
        emp = self.env.user.employee_id
        for loan in self:
            waiting = loan._open_release_lines()
            loan.can_request_release = bool(loan._my_releasable_lines())
            loan.can_accept_release = bool(
                waiting and emp and loan.sudo().employee_id.id == emp.id)
            loan.release_notice = _(
                "%s asked to be replaced and stays the guarantor until a new "
                "guarantor has signed the agreement."
            ) % ", ".join(waiting.mapped('guarantor_id.name')) if waiting else False

    def action_request_release(self):
        """Guarantor: ask the requester to find somebody else."""
        self.ensure_one()
        lines = self._my_releasable_lines()
        if not lines:
            raise ValidationError(_(
                "Only an accepted guarantor who has not already asked can request a replacement."))
        lines.write({
            'release_requested': True,
            'release_requested_on': fields.Datetime.now(),
        })
        loan = self.sudo()
        note = _(
            "Guarantor %(g)s asked to be replaced on loan %(loan)s. Open the request and "
            "press 'Accept and Replace'."
        ) % {'g': lines[:1].guarantor_id.name, 'loan': loan.name}
        loan.message_post(body=note)
        borrower = loan.employee_id.user_id
        if borrower:
            # the to-do also raises the inbox notification (resl_loan_notify)
            loan.activity_schedule(
                'mail.mail_activity_data_todo', user_id=borrower.id,
                summary=_("Guarantor asks to be replaced: %s") % loan.name, note=note)
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}

    def action_accept_release(self):
        """Requester: agree, and choose the new guarantor."""
        self.ensure_one()
        emp = self.env.user.employee_id
        if not emp or self.sudo().employee_id.id != emp.id:
            raise ValidationError(_("Only the requester can accept this."))
        lines = self._open_release_lines()
        if not lines:
            raise ValidationError(_("No guarantor is waiting to be replaced."))
        # With two requests, the first is preselected; the dialog allows the other.
        return self.with_context(
            default_old_guarantee_id=lines[:1].id,
            default_manual_request=True,
        ).action_request_replacement()

    # ── the old guarantor stays until the new one has SIGNED ──────────────

    def _has_unsigned_replacement(self):
        self.ensure_one()
        lines = self.sudo().guarantor_line_ids
        replaced = lines.filtered(
            lambda l: l.state in ('pending', 'accepted') and l.is_superseded)
        return any(
            l.active and l.state in _LIVE and l.replaces_id in replaced and not l.agr_signed_on
            for l in lines)

    def _finalize_guarantor_replacements(self):
        ready = self
        if self._agr_required():
            ready = self.filtered(lambda loan: not loan._has_unsigned_replacement())
        return super(ReslLoanGuarantorRelease, ready)._finalize_guarantor_replacements()

    def _agr_record_guarantor_agreement(self, loan, line):
        res = super()._agr_record_guarantor_agreement(loan, line)
        # Accepting happens just before signing, so finish the replacement now.
        loan._finalize_guarantor_replacements()
        return res


class ReslReleaseSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    resl_release_overdue_days = fields.Integer(
        string="Days to replace a guarantor",
        config_parameter=_DAYS_PARAM, default=_DEFAULT_DAYS,
        help="Counted from the day the guarantor asks to be replaced. From this "
             "number of days the request is shown in red and notifications are sent.")

    def set_values(self):
        if any(rec.resl_release_overdue_days < 1 for rec in self):
            raise ValidationError(_("Days to replace a guarantor must be at least 1."))
        return super().set_values()
