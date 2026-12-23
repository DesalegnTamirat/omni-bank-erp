import logging

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)

_GUARANTEE = 'resl.loan.guarantee'


class ReslLoanOdClosure(models.Model):
    """Closed OD account (Core Banking ACCT_CLS_DATE).

    When the OD account an employee has in hr_version is closed in Core
    Banking, the requests made with that account are archived (they are no
    longer the employee's requests, nor are their guarantees) and marked
    "OD account closed". The employee then starts again as a new requestor.
    """
    _inherit = 'resl.loan'

    od_account_closed = fields.Boolean(
        string="OD Account Closed", readonly=True, copy=False, index=True,
        help="The OD account of this request was closed in Core Banking; the request is archived.",
    )
    od_account_closed_date = fields.Date(
        string="OD Account Closed On", readonly=True, copy=False)

    @api.model
    def _hr_od_account(self, emp):
        """The employee's od_account from hr_version (current version first)."""
        self.env.cr.execute("""
            SELECT TRIM(v.od_account)
              FROM hr_version v
              JOIN hr_employee e ON e.id = v.employee_id
             WHERE v.employee_id = %s
               AND COALESCE(TRIM(v.od_account), '') <> ''
             ORDER BY (v.id = e.current_version_id) DESC,
                      v.date_version DESC NULLS LAST,
                      v.id DESC
             LIMIT 1
        """, (emp.id,))
        row = self.env.cr.fetchone()
        return (row[0] or '').strip() if row else ''

    @api.model
    def _closed_od_date(self, emp, hr_account):
        """Closing date of `hr_account` in Core Banking, or False when it is
        open or Core Banking cannot be reached (then nothing is changed)."""
        ident = (emp.employee_identification or '').strip() if 'employee_identification' in emp._fields else ''
        if not ident:
            return False
        client = self.env['resl.cbs.client'].sudo()
        try:
            with self.env.cr.savepoint():
                data = client.get_employee_accounts(ident)
        except Exception as e:
            _logger.warning("OD account check skipped for employee %s: %s", emp.id, e)
            return False
        return client.closed_od_accounts(data).get(hr_account, False)

    @api.model
    def _sync_closed_od_account(self, emp):
        """If the employee's hr_version OD account is closed in Core Banking,
        archive every request made with that account. -> archived requests."""
        emp = emp.sudo()
        hr_account = self._hr_od_account(emp) if emp else ''
        if not hr_account:
            return self.browse()
        closed_on = self._closed_od_date(emp, hr_account)
        if not closed_on:
            return self.browse()
        loans = self.sudo().search([
            ('employee_id', '=', emp.id),
            ('bank_account_number', '=', hr_account),
        ])
        if loans:
            loans._archive_for_closed_od_account(hr_account, closed_on)
        return loans

    def _archive_for_closed_od_account(self, account, closed_on):
        touched = set()
        for loan in self:
            lines = loan.guarantor_line_ids.filtered('active')
            guarantors = ', '.join(lines.mapped('guarantor_id.name'))
            touched.add(loan.employee_id.id)
            touched.update(lines.guarantor_id.ids)
            # the guarantees of this request are not guarantees any more
            lines.write({'active': False})
            loan.write({
                'active': False,
                'od_account_closed': True,
                'od_account_closed_date': closed_on,
            })
            try:
                loan.message_post(body=_(
                    "OD account %(account)s was closed on %(date)s in Core Banking. "
                    "This request and its guarantees (%(guarantors)s) were archived."
                ) % {'account': account, 'date': closed_on, 'guarantors': guarantors or '-'})
            except Exception:
                _logger.exception("Could not post the OD-closed note on loan %s", loan.id)
        try:
            self.env['hr.employee'].sudo().recompute_all_guarantee_counts(list(touched))
        except Exception:
            _logger.exception("Could not refresh the guarantee counts after archiving")