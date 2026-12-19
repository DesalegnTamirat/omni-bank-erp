from odoo import _, api, fields, models, SUPERUSER_ID
import logging

_logger = logging.getLogger(__name__)

_HR_EMPLOYEE = 'hr.employee'
_RESL_LOAN_GUARANTEE = 'resl.loan.guarantee'
_LOAN_STATUS = 'loan_id.status'


class HrEmployee(models.Model):
    _inherit = _HR_EMPLOYEE

    # Remove the compute from field definition - let it be a regular field
    months_of_service = fields.Integer(
        string='Months of Service',
        compute='_compute_months_of_service',
        store=True,
        # Add depends to ensure it recomputes when needed
    )

    loan_ids = fields.One2many('resl.loan', 'employee_id', string='Loans')

    guarantee_count = fields.Integer(
        compute='_compute_guarantee_count',
        string='Active Guarantee Count',
        store=True
    )

    guaranteed_loan_ids = fields.One2many(
        _RESL_LOAN_GUARANTEE, 'guarantor_id',
        string='Loans Guaranteed',
        help='Loans for which this employee is a guarantor.'
    )

    # ------------------------------------------------------------------
    # Months of service
    # ------------------------------------------------------------------
    @staticmethod
    def _resl_oldest_date(records, date_field):
        """Oldest non-empty value of `date_field` on `records` (or False)."""
        dates = [d for d in records.mapped(date_field) if d]
        return min(dates) if dates else False

    def _resl_start_from_contract(self):
        """Method 1: current contract."""
        contract = self.contract_id
        return (contract and getattr(contract, 'date_start', False)) or False

    def _resl_start_from_contract_history(self):
        """Method 2: running contracts first, otherwise the oldest one."""
        contracts = self.contract_ids
        if not contracts:
            return False
        active = contracts.filtered(self._resl_contract_is_running)
        return self._resl_oldest_date(active or contracts, 'date_start')

    @staticmethod
    def _resl_contract_is_running(contract):
        if not hasattr(contract, 'state'):
            return True
        return contract.state in ('open', 'running')

    def _resl_start_from_versions(self):
        """Method 2b: Odoo 19 - hr.contract was merged into hr.version.

        contract_id/contract_ids may exist but be disconnected legacy fields;
        the real current data is on version_id/version_ids (confirmed field
        names: contract_date_start, date_start). getattr keeps this safe even
        if the field names differ on this build.
        """
        version = getattr(self, 'version_id', False) or getattr(self, 'current_version_id', False)
        if version:
            for date_fld in ('contract_date_start', 'date_start'):
                v_date = getattr(version, date_fld, False)
                if v_date:
                    return v_date
        versions = getattr(self, 'version_ids', False)
        if not versions:
            return False
        date_fld = next(
            (name for name in ('contract_date_start', 'date_start') if hasattr(versions, name)),
            None,
        )
        if not date_fld:
            return False
        try:
            return self._resl_oldest_date(versions, date_fld)
        except Exception:
            _logger.debug("Could not read version start dates for employee %s", self.id, exc_info=True)
            return False

    def _resl_start_from_employee_fields(self):
        """Methods 3 and 4: start_date, then hire_date (if they exist)."""
        for name in ('start_date', 'hire_date'):
            value = getattr(self, name, False)
            if value:
                return value
        return False

    def _resl_start_from_any_contract(self):
        """Method 5: any dated contract in the history."""
        return self._resl_oldest_date(self.contract_ids, 'date_start') if self.contract_ids else False

    def _resl_find_start_date(self):
        self.ensure_one()
        finders = (
            self._resl_start_from_contract,
            self._resl_start_from_contract_history,
            self._resl_start_from_versions,
            self._resl_start_from_employee_fields,
            self._resl_start_from_any_contract,
        )
        for finder in finders:
            start_date = finder()
            if start_date:
                return start_date
        return False

    @staticmethod
    def _resl_months_between(start_date, today):
        months = (today.year - start_date.year) * 12 + (today.month - start_date.month)
        if today.day < start_date.day:
            months -= 1
        return max(0, months)

    @api.depends('contract_id', 'contract_ids', 'contract_ids.date_start', 'start_date')
    def _compute_months_of_service(self):
        """Compute months of service based on available date fields."""
        today = fields.Date.context_today(self)
        if isinstance(today, str):
            today = fields.Date.from_string(today)
        for rec in self:
            start_date = rec._resl_find_start_date()
            if not start_date:
                rec.months_of_service = 0
                continue
            if isinstance(start_date, str):
                start_date = fields.Date.from_string(start_date)
            rec.months_of_service = self._resl_months_between(start_date, today)

    # ------------------------------------------------------------------
    # Guarantee count
    # ------------------------------------------------------------------
    def _resl_guaranteed_borrower_count(self, guarantee_model):
        """Unique borrowers whose approved loan this employee guarantees."""
        self.ensure_one()
        guarantees = guarantee_model.search([
            ('guarantor_id', '=', self.id),
            ('state', '=', 'accepted'),
            (_LOAN_STATUS, '=', 'approved'),
        ])
        return len(set(guarantees.mapped('loan_id.employee_id.id')))

    @api.depends('loan_ids')
    def _compute_guarantee_count(self):
        """Count unique borrowers where this employee is an accepted guarantor of an approved loan."""
        guarantee_model = self.env[_RESL_LOAN_GUARANTEE]
        for rec in self:
            try:
                rec.guarantee_count = rec._resl_guaranteed_borrower_count(guarantee_model)
            except Exception as e:
                _logger.warning("Could not compute guarantee_count for employee %s: %s", rec.id, e)
                rec.guarantee_count = 0

    # ------------------------------------------------------------------
    # Separation (FR-RESL-013 / FR-RESL-014)
    # ------------------------------------------------------------------
    def _resl_schedule_clearance_activities(self, loan, hr_group):
        """Notify POMD / HR users to recover the outstanding balance."""
        for user in hr_group.all_user_ids:
            try:
                loan.activity_schedule(
                    'mail.mail_activity_data_todo',
                    user_id=user.id,
                    note=_(
                        "Separation Clearance: Recover outstanding RSSA loan %s balance for %s."
                    ) % (loan.name, self.name)
                )
            except Exception:
                _logger.debug("Could not schedule clearance activity for user %s", user.id, exc_info=True)

    def _resl_flag_borrower_loans(self, loan_model):
        """FR-RESL-013: outstanding balances are recovered during clearance."""
        self.ensure_one()
        loans = loan_model.search([
            ('employee_id', '=', self.id),
            ('status', 'in', ['approved', 'manager_review']),
            ('settlement_status', '!=', 'settled'),
        ])
        hr_group = self.env.ref('resl.group_resl_hr', raise_if_not_found=False)
        for b_loan in loans:
            b_loan.write({'settlement_status': 'pending_clearance'})
            b_loan.message_post(
                body=_(
                    "⚠️ Employee %s is separating from the Bank. Outstanding loan balance must be "
                    "recovered during employee clearance (FR-RESL-013)."
                ) % self.name
            )
            if hr_group:
                self._resl_schedule_clearance_activities(b_loan, hr_group)

    def _resl_separate_guarantees(self, guarantee_model):
        """FR-RESL-014: mandatory guarantor replacement when a guarantor separates."""
        self.ensure_one()
        guarantees = guarantee_model.search([
            ('guarantor_id', '=', self.id),
            ('state', '=', 'accepted'),
            (_LOAN_STATUS, 'in', ['approved', 'manager_review'])
        ])
        for guarantee in guarantees:
            loan = guarantee.loan_id
            guarantee.write({
                'state': 'separated',
                'replaced_at': fields.Datetime.now(),
            })
            loan.write({'needs_guarantor_replacement': True})
            try:
                loan._notify_guarantor_separation(guarantee)
            except Exception:
                _logger.debug("Could not notify guarantor separation for loan %s", loan.id, exc_info=True)

    def _handle_employee_separation(self):
        """
        Handle employee separation (BRD FR-RESL-013 & FR-RESL-014):
        1. FR-RESL-013: Outstanding loan balances recovered during separation/clearance.
           Notify HR/POMD and flag loan for settlement.
        2. FR-RESL-014: Mandatory guarantor replacement when guarantor separates.
           Mark guarantee as separated and flag loan for replacement.
        """
        loan_model = self.env['resl.loan'].sudo()
        guarantee_model = self.env[_RESL_LOAN_GUARANTEE].sudo()

        for emp in self:
            emp._resl_flag_borrower_loans(loan_model)
            emp._resl_separate_guarantees(guarantee_model)

        try:
            emp_ids = [r.id for r in self]
            if emp_ids:
                self.env[_HR_EMPLOYEE].sudo().recompute_all_guarantee_counts(emp_ids)
        except Exception:
            _logger.exception('Failed to recompute guarantee_count after separation')

    # Fields that decide which work unit(s) a manager / approver may see loans
    # for. Odoo caches the evaluated record-rule domain per user, so when any
    # of these change the cache must be cleared or the old scope keeps applying.
    _RESL_SCOPE_FIELDS = {
        'user_id', 'job_id', 'job_title',
        'default_operating_unit_id', 'operating_unit_ids', 'operating_unit_id',
    }

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        if any(self._RESL_SCOPE_FIELDS & set(v) for v in vals_list):
            self.env.registry.clear_cache()
        return records

    def write(self, vals):
        res = super().write(vals)
        if self._RESL_SCOPE_FIELDS & set(vals):
            self.env.registry.clear_cache()
        # FR-RESL-013 & FR-RESL-014: Trigger separation handler on archive or departure
        if vals.get('active') is False or vals.get('departure_date') or vals.get('departure_reason_id'):
            try:
                self._handle_employee_separation()
            except Exception as e:
                _logger.exception("Error in RESL separation handler: %s", e)
        return res


    @api.model
    def recompute_all_guarantee_counts(self, employee_ids=None):
        """Recompute stored guarantee_count for hr.employee records."""
        guarantee_model = self.env[_RESL_LOAN_GUARANTEE].sudo()
        employee_model = self.env[_HR_EMPLOYEE].sudo()
        if employee_ids:
            employees = employee_model.search([('id', 'in', list(map(int, employee_ids)))])
        else:
            employees = employee_model.search([])
        for emp in employees:
            try:
                count = emp._resl_guaranteed_borrower_count(guarantee_model)
                emp.sudo().write({'guarantee_count': count})
            except Exception:
                _logger.exception('Failed to write guarantee_count for employee %s', emp.id)
        return True

    def _resl_exclude_current_guarantors(self, domain):
        """When the field context carries resl_exclude_loan_id, hide the
        guarantors still current on that loan (lines not rejected/replaced).
        Done server-side so it does not depend on client-side domain
        evaluation of x2many fields."""
        loan_id = self.env.context.get('resl_exclude_loan_id')
        if loan_id:
            lines = self.env[_RESL_LOAN_GUARANTEE].sudo().search([
                ('loan_id', '=', loan_id),
                ('state', 'not in', ('replaced', 'rejected')),
            ])
            ids = lines.mapped('guarantor_id').ids
            if ids:
                return list(domain or []) + [('id', 'not in', ids)]
        return domain

    @api.model
    def name_search(self, name='', domain=None, operator='ilike', limit=100):
        """sudo-backed name_search when context contains resl_sudo_search."""
        ctx = dict(self.env.context or {})
        domain = self._resl_exclude_current_guarantors(domain)
        if ctx.get('resl_sudo_search'):
            search_domain = list(domain or [])
            if name:
                search_domain = [('name', operator, name)] + search_domain
            recs = self.env[_HR_EMPLOYEE].with_user(SUPERUSER_ID).search(
                search_domain, limit=limit
            )
            return [(rec.id, rec.display_name) for rec in recs]
        return super().name_search(name, domain=domain, operator=operator, limit=limit)

    @api.model
    def web_name_search(self, name, specification, domain=None, operator='ilike', limit=100):
        domain = self._resl_exclude_current_guarantors(domain)
        if self.env.context.get('resl_sudo_search'):
            return super(HrEmployee, self.with_user(SUPERUSER_ID)).web_name_search(
                name, specification, domain=domain, operator=operator, limit=limit
            )
        return super().web_name_search(
            name, specification, domain=domain, operator=operator, limit=limit
        )

    @api.model
    def web_search_read(self, domain, specification, offset=0, limit=None, order=None, count_limit=None):
        """Same sudo bypass for the "Search More..." dialog of the guarantor
        fields (it does not go through name_search / web_name_search)."""
        domain = self._resl_exclude_current_guarantors(domain)
        if self.env.context.get('resl_sudo_search'):
            return super(HrEmployee, self.with_user(SUPERUSER_ID)).web_search_read(
                domain, specification, offset=offset, limit=limit,
                order=order, count_limit=count_limit,
            )
        return super().web_search_read(
            domain, specification, offset=offset, limit=limit,
            order=order, count_limit=count_limit,
        )

    def action_view_employee_guarantees(self):
        self.ensure_one()
        try:
            action_ref = self.env.ref(
                'resl.action_resl_employee_guarantee_lines',
                raise_if_not_found=False
            )
            if action_ref:
                action = action_ref.read()[0]
                action['domain'] = [('guarantor_id', '=', self.id)]
                action['context'] = dict(
                    self.env.context or {},
                    default_guarantor_id=self.id
                )
                return action
        except Exception:
            pass
        return {
            'type': 'ir.actions.act_window',
            'name': 'Guarantees for %s' % (self.name or ''),
            'res_model': _RESL_LOAN_GUARANTEE,
            'view_mode': 'list,form',
            'domain': [('guarantor_id', '=', self.id)],
            'context': dict(self.env.context or {}, default_guarantor_id=self.id),
            'target': 'current',
        }