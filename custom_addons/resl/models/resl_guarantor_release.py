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
from datetime import timedelta

from markupsafe import Markup
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools import format_date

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
    # the requester's to-do, removed once the request is finished or cancelled
    release_activity_id = fields.Many2one(
        'mail.activity', readonly=True, copy=False, ondelete='set null')

    def write(self, vals):
        # A line that leaves "accepted" (replaced, rejected, revived ...) no
        # longer carries an open replacement request.
        if vals.get('state') and vals['state'] != 'accepted':
            self.sudo().mapped('release_activity_id').unlink()
            vals = dict(vals, release_requested=False, release_requested_on=False,
                        release_overdue_notified=False)
        return super().write(vals)


class ReslLoanGuarantorRelease(models.Model):
    _inherit = 'resl.loan'

    can_request_release = fields.Boolean(compute='_compute_release')
    can_accept_release = fields.Boolean(compute='_compute_release')
    can_cancel_release = fields.Boolean(compute='_compute_release')
    release_notice = fields.Char(compute='_compute_release')

    release_asked_by = fields.Char(string="Asked By", compute='_compute_release_age')
    release_asked_on = fields.Datetime(string="Asked On", compute='_compute_release_age')
    release_days = fields.Integer(string="Days Waiting", compute='_compute_release_age')
    release_overdue = fields.Boolean(string="Overdue", compute='_compute_release_age')
    release_deadline = fields.Date(string="Replace Before", compute='_compute_release_age')
    account_closed_label = fields.Char(string="Account", compute='_compute_account_closed_label')
    status_display = fields.Char(string="Status Shown", compute='_compute_status_display')
    release_step = fields.Char(string="Waiting For", compute='_compute_release_age')

    # ── waiting time ──────────────────────────────────────────────────────

    @api.model
    def _release_day_limit(self):
        value = self.env['ir.config_parameter'].sudo().get_param(_DAYS_PARAM, _DEFAULT_DAYS)
        try:
            return max(int(value), 0)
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

    # Display only: 'status' stays 'guarantor_pending' until the requester submits.
    @api.depends_context('lang')
    @api.depends('status', 'all_guarantors_accepted')
    def _compute_status_display(self):
        labels = dict(self._fields['status']._description_selection(self.env))
        for loan in self:
            if loan.status == 'guarantor_pending' and loan.all_guarantors_accepted:
                loan.status_display = _("Guarantor Accepted")
            else:
                loan.status_display = labels.get(loan.status, '')

    @api.depends('od_account_closed')
    def _compute_account_closed_label(self):
        for loan in self:
            loan.account_closed_label = _("Account Closed") if loan.od_account_closed else False

    def _deadline_for(self, moment):
        """Day of the guarantor's request + the configured number of days."""
        if not moment:
            return False
        asked = fields.Datetime.context_timestamp(self, moment).date()
        return asked + timedelta(days=self._release_day_limit())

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
            loan.release_deadline = loan._deadline_for(oldest)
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
        lines = self.env['resl.loan.guarantee'].sudo().search([
            ('release_requested', '=', True),
            ('release_overdue_notified', '=', False),
            ('state', '=', 'accepted'),
        ])
        for line in lines:
            loan = line.loan_id.sudo()
            if not loan.active or line not in loan._waiting_release_lines():
                continue
            loan._notify_release_due(line)

    def _notify_release_due(self, line):
        """Deadline reached: notify the requester and the HO replacers, once."""
        self.ensure_one()
        loan = self.sudo()
        if (line.release_overdue_notified
                or loan._days_since(line.release_requested_on) < self._release_day_limit()):
            return
        # sent as OdooBot, so an approver who caused it is notified as well
        author = self.env.ref('base.partner_root').id
        try:
            with self.env.cr.savepoint():
                users = loan._release_recipients()
                if not users:
                    return
                borrower = loan.employee_id.user_id
                values = {
                    'g': line.guarantor_id.name, 'loan': loan.name,
                    'borrower': loan.employee_id.name,
                    'date': format_date(self.env, loan._deadline_for(line.release_requested_on)),
                }
                subject = _("%(g)s requested a replacement - deadline %(date)s (%(loan)s)") % values
                if borrower in users:
                    loan.message_notify(
                        partner_ids=borrower.partner_id.ids, subject=subject, author_id=author,
                        body=_(
                            "Guarantor %(g)s requested a replacement on your loan %(loan)s. "
                            "The deadline is %(date)s. After that day your OD account will be "
                            "debit frozen. Replace the guarantor before then."
                        ) % values)
                others = users - borrower
                if others:
                    loan.message_notify(
                        partner_ids=others.mapped('partner_id').ids, subject=subject,
                        author_id=author,
                        body=_(
                            "Guarantor %(g)s requested a replacement on loan %(loan)s of "
                            "%(borrower)s. The deadline is %(date)s. After that day the "
                            "requester's OD account will be debit frozen."
                        ) % values)
                line.sudo().write({'release_overdue_notified': True})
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
            loan.can_cancel_release = bool(
                emp and loan._waiting_release_lines().filtered(
                    lambda l: l.guarantor_id.id == emp.id))
            loan.can_accept_release = bool(
                waiting and emp and loan.sudo().employee_id.id == emp.id)
            if not waiting:
                loan.release_notice = False
                continue
            dates = [d for d in waiting.mapped('release_requested_on') if d]
            loan.release_notice = _(
                "%(names)s requested a replacement and stays the guarantor until a new "
                "guarantor has signed the agreement. Replace before %(date)s; after that day "
                "the requester's OD account will be debit frozen."
            ) % {'names': ", ".join(waiting.mapped('guarantor_id.name')),
                 'date': format_date(self.env, loan._deadline_for(min(dates))) if dates else '-'}

    def action_request_release(self):
        """Guarantor: ask the requester to find somebody else."""
        self.ensure_one()
        lines = self._my_releasable_lines()
        if not lines:
            raise ValidationError(_(
                "Only an accepted guarantor who has not already asked can request a replacement."))
        now = fields.Datetime.now()
        lines.write({'release_requested': True, 'release_requested_on': now})
        loan = self.sudo()
        deadline = self._deadline_for(now)
        values = {'g': lines[:1].guarantor_id.name, 'loan': loan.name,
                  'date': format_date(self.env, deadline)}
        loan.message_post(body=_(
            "Guarantor %(g)s requested a replacement. Deadline: %(date)s.") % values)
        borrower = loan.employee_id.user_id
        if borrower:
            warning = _(
                "Guarantor %(g)s requested a replacement on your loan %(loan)s. Replace the "
                "guarantor before %(date)s. After that day your OD account will be debit "
                "frozen. Open the request and press 'Accept and Replace'.") % values
            # the flag makes the "assigned to you" e-mail show the note too
            activity = loan.with_context(resl_show_activity_note=True).activity_schedule(
                'mail.mail_activity_data_todo', user_id=borrower.id,
                date_deadline=deadline,
                summary=_("%(g)s requested a replacement - replace before %(date)s") % values,
                note=Markup("<p>%s</p>") % warning)
            lines.write({'release_activity_id': activity[:1].id})
        # confirmation for the guarantor; sent as OdooBot, otherwise Odoo does
        # not notify people about their own actions
        loan.message_notify(
            partner_ids=self.env.user.partner_id.ids,
            author_id=self.env.ref('base.partner_root').id,
            subject=_("You requested a replacement (%(loan)s)") % values,
            body=_(
                "You (%(g)s) requested a replacement as guarantor of loan %(loan)s. The "
                "requester has until %(date)s. You remain the guarantor until the new "
                "guarantor has signed the agreement.") % values)
        for line in lines:
            loan._notify_release_due(line)
        return {'type': 'ir.actions.client', 'tag': 'soft_reload'}

    def action_cancel_release(self):
        """Guarantor: withdraw the request while the replacement is not finished.
        A new guarantor who was already chosen is withdrawn too."""
        self.ensure_one()
        emp = self.env.user.employee_id
        loan = self.sudo()
        line = loan._waiting_release_lines().filtered(
            lambda l: emp and l.guarantor_id.id == emp.id)[:1]
        if not line:
            raise ValidationError(_("You have no open replacement request on this loan."))

        nominated = line.replacement_line_ids.filtered(
            lambda l: l.active and l.state in _LIVE)
        names = ", ".join(nominated.mapped('guarantor_id.name'))
        affected = (nominated.guarantor_id | line.guarantor_id).ids
        for new_line in nominated:
            loan._cleanup_replaced_guarantor(new_line)
            partner = new_line.guarantor_id.user_id.partner_id
            if new_line.state != 'draft' and partner:
                loan.message_notify(
                    partner_ids=partner.ids,
                    subject=_("Guarantee request withdrawn: %s") % loan.name,
                    body=_("The replacement on loan %s was cancelled. You do not "
                           "need to accept or sign it.") % loan.name)
        nominated.write({'state': 'rejected', 'active': False})

        line.release_activity_id.unlink()
        line.write({
            'release_requested': False,
            'release_requested_on': False,
            'release_overdue_notified': False,
        })

        note = _("Guarantor %(g)s cancelled the replacement request and remains the "
                 "guarantor of loan %(loan)s.") % {'g': line.guarantor_id.name, 'loan': loan.name}
        if names:
            note += " " + _("The nomination of %s was withdrawn.") % names
        loan.message_post(body=note)
        partner = loan.employee_id.user_id.partner_id
        if partner:
            loan.message_notify(
                partner_ids=partner.ids,
                subject=_("Replacement request cancelled: %s") % loan.name,
                body=note)
        self.env['hr.employee'].sudo().recompute_all_guarantee_counts(affected)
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
        help="Counted from the day the guarantor asks to be replaced (0 = the same "
             "day). From this number of days the request is shown in red and notifications are sent.")

    def set_values(self):
        if any(rec.resl_release_overdue_days < 0 for rec in self):
            raise ValidationError(_("Days to replace a guarantor cannot be negative."))
        res = super().set_values()
        # Odoo removes a parameter whose number is 0 (the default would come back),
        # so the value is stored as text.
        for rec in self:
            self.env['ir.config_parameter'].sudo().set_param(
                _DAYS_PARAM, str(rec.resl_release_overdue_days))
        return res

    # Odoo titles every settings page with the FIRST res.config.settings action
    # it finds ("Attendance Settings"), and Discard reopens that one.
    @api.depends_context('resl_settings')
    def _compute_display_name(self):
        if not self.env.context.get('resl_settings'):
            return super()._compute_display_name()
        for rec in self:
            rec.display_name = _("RESL Settings")

    def cancel(self):
        if not self.env.context.get('resl_settings'):
            return super().cancel()
        return self.env['ir.actions.act_window']._for_xml_id('resl.action_resl_config_settings')