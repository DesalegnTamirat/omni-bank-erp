# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError
import logging
import re

_logger = logging.getLogger(__name__)

# Words that mark a contract-type name as "permanent" (FR-RESL-007) ...
_PERMANENT_TERMS = {'permanent', 'regular', 'indefinite', 'confirmed'}
# ... unless the same name also carries a negation / non-permanent marker,
# e.g. "Non-Permanent", "Not Permanent", "Temporary (Regular Hours)".
_NON_PERMANENT_TERMS = {
    'non', 'not', 'un', 'temporary', 'temp', 'probation', 'probationary', 'fixed',
}


def _no_employee_message():
    return _("No employee specified.")


class ReslValidations(models.AbstractModel):
    _name = 'resl.validations'
    _description = 'Shared validations for RESL Staff Loan flows (BRD 18.2 & 18.3)'

    # Recognised public.operating_unit.work_unit_type values. Approver
    # routing (FR-RESL-012 v2, see resl.loan._compute_designated_approver)
    # only knows how to handle these; anything else must not be allowed to
    # request, since it could never be routed to an approver.
    _VALID_WORK_UNIT_TYPES = {
        'branch', 'sub_branch', 'service_center',
        'district_office', 'regional_office',
        'head_office', 'other',
    }

    @api.model
    def get_employee_operating_unit(self, employee):
        """Return the employee's Operating Unit, or a falsy value.

        Odoo 19 keeps HR data on versioned records (hr.version), and the
        employee-level default_operating_unit_id can be empty/stale even
        though the version row has operating_unit_id set. Try the employee
        fields first, then fall back to the latest hr.version that has one.
        """
        if not employee:
            return False
        emp = employee.sudo()
        for fname in ('default_operating_unit_id', 'operating_unit_id'):
            ou = getattr(emp, fname, False)
            if ou:
                return ou
        version_model = self.env.get('hr.version')
        if version_model is not None and 'operating_unit_id' in version_model._fields \
                and 'employee_id' in version_model._fields:
            order = 'date_version desc, id desc' if 'date_version' in version_model._fields else 'id desc'
            version = version_model.sudo().search(
                [('employee_id', '=', emp.id), ('operating_unit_id', '!=', False)],
                order=order, limit=1,
            )
            if version:
                return version.operating_unit_id
        return False

    @api.model
    def check_work_unit_type(self, employee):
        """
        FR-RESL-012 (v2): every RSSA request is routed strictly by the
        borrower's OWN operating unit's work_unit_type (public.operating_
        unit.work_unit_type — Branch/Sub-branch/Service Center, District/
        Regional Office, or Head Office). A borrower cannot request "out
        of" their work unit: if their operating unit is missing, or its
        work_unit_type is blank/unrecognised, there is no way to route the
        request to an approver, so it must be blocked here rather than
        silently left without one.

        Returns (is_eligible: bool, reason: str or None).
        """
        if not employee:
            return False, _no_employee_message()
        emp = employee.sudo()
        ou = self.get_employee_operating_unit(emp)
        if not ou:
            return False, _(
                "%(name)s has no Operating Unit (work location) set on their "
                "employee record. An Operating Unit with a Work Unit Type "
                "(Branch, District/Regional Office, or Head Office) must be "
                "set before a loan request can be routed to an approver."
            ) % {'name': emp.name}
        work_unit_type = getattr(ou, 'work_unit_type', False)
        if not work_unit_type or work_unit_type not in self._VALID_WORK_UNIT_TYPES:
            return False, _(
                "%(name)s's Operating Unit (%(ou)s) has no recognised Work "
                "Unit Type set. Ask HR/Admin to set it to Branch, District "
                "(or Regional) Office, or Head Office before a loan request "
                "can be made."
            ) % {'name': emp.name, 'ou': ou.name}
        return True, None

    @api.model
    def check_employee_disciplinary_status(self, employee):
        """
        FR-RESL-003 & 18.2: Employees under probation, suspension, investigation,
        or active disciplinary actions shall not be eligible.
        Returns (is_eligible: bool, reason: str).
        """
        if not employee:
            return False, _no_employee_message()

        emp_id = employee.id

        # 1. Check disciplinary.action model
        try:
            disciplinary_model = self.env['disciplinary.action'].sudo()
            active_actions = disciplinary_model.search([
                ('employee_name', '=', emp_id),
                ('state', 'in', ['explain', 'submitted', 'action'])
            ], limit=1)
            if active_actions:
                return False, _(
                    "Employee has an active disciplinary action (%s) under review or validated."
                ) % (active_actions.name or active_actions.id)
        except Exception as e:
            _logger.debug("Could not check disciplinary.action: %s", e)

        # 2. Check discipline.action model
        try:
            discipline_model = self.env['discipline.action'].sudo()
            today = fields.Date.context_today(self)
            domain = [
                ('employee_name', '=', emp_id),
                '|',
                ('status', 'in', ['in_progress', 'appeal']),
                '&',
                ('status', '=', 'approved'),
                ('end_date', '>=', today)
            ]
            active_penalties = discipline_model.search(domain, limit=1)
            if active_penalties:
                return False, _(
                    "Employee has an active or unexpired disciplinary penalty/investigation (%s)."
                ) % (active_penalties.reference or active_penalties.id)
        except Exception as e:
            _logger.debug("Could not check discipline.action: %s", e)

        return True, ""

    @api.model
    def check_employee_suspension_leave(self, employee):
        """
        FR-RESL-003 & 18.2: An employee currently on an approved "Suspense" /
        "Suspension" leave (administrative suspension recorded via Time Off,
        as opposed to a disciplinary.action/discipline.action record) shall
        not be eligible to request an RSSA loan.
        Returns (is_eligible: bool, reason: str).
        """
        if not employee:
            return False, _no_employee_message()

        emp_id = employee.id
        today = fields.Date.context_today(self)

        try:
            leave_model = self.env['hr.leave'].sudo()
        except KeyError:
            # hr_holidays (Time Off) not installed on this database.
            return True, ""

        try:
            domain = [
                ('employee_id', '=', emp_id),
                ('date_from', '<=', today),
                '|', ('date_to', '=', False), ('date_to', '>=', today),
                ('holiday_status_id.name', 'ilike', 'suspen'),
            ]
            state_field = 'state' if 'state' in leave_model._fields else None
            if state_field:
                domain.append(('state', 'in', ['validate', 'validate1']))
            active_suspension = leave_model.search(domain, limit=1)
            if active_suspension:
                return False, _(
                    "Employee is currently on an active suspension (%s)."
                ) % (active_suspension.holiday_status_id.name or _("Suspense Leave"))
        except Exception as e:
            _logger.debug("Could not check hr.leave for suspension: %s", e)

        return True, ""

    @api.model
    def _is_contract_active(self, contract):
        """
        Odoo 19: hr.contract was merged into hr.version, which exposes a
        purpose-built 'is_in_contract' boolean (True when contract_date_start
        is set and today falls within [date_start, date_end or open-ended]).
        That is the authoritative *date* check on this version. Older Odoo
        (or a plain hr.contract-like record) falls back to 'state', then
        'active'.

        IMPORTANT: the 'active' boolean — not the human-workflow 'state'
        selection — is the authoritative signal of whether a contract/
        version record is the current, valid one. 'state' has been
        observed to be unreliable here: a record can be left in 'draft'
        while still being the one actually in force, and 'state' values
        like 'active' can appear on records that have since been archived
        (superseded). 'active' is therefore checked FIRST, as a hard gate:
        an archived (active=False) contract/version is never treated as
        active/in force, no matter what its state or dates say.
        """
        if not contract:
            return False

        if hasattr(contract, 'active') and not contract.active:
            return False

        if hasattr(contract, 'is_in_contract'):
            return bool(contract.is_in_contract)
        if hasattr(contract, 'state'):
            return contract.state in ('open', 'running', 'active')
        if hasattr(contract, 'active'):
            return bool(contract.active)
        end_field = next(
            (name for name in ('contract_date_end', 'date_end') if hasattr(contract, name)),
            None,
        )
        if end_field:
            end_date = getattr(contract, end_field, False)
            if end_date:
                today = fields.Date.context_today(self)
                return end_date >= today
        return True

    @api.model
    def _describe_contract_type(self, employee, loan=None):
        """Best-effort human-readable summary of what is_permanent_employee
        actually saw for this employee, purely for error messages so an
        admin can see exactly which value caused a rejection.
        """
        if not employee:
            return _("no employee")
        emp = employee.sudo()
        if 'is_permanent' in emp._fields:
            return _("is_permanent=%s") % bool(emp.is_permanent)
        not_set = _("not set")
        type_desc = (emp.employee_type if 'employee_type' in emp._fields else None) or not_set
        contract = False
        if loan and hasattr(loan, '_get_latest_contract'):
            contract = loan._get_latest_contract(emp, sudo=True)
        if not contract:
            return _("employee_type=%s, no contract on file") % type_desc
        contract_type = getattr(contract, 'contract_type_id', False)
        if contract_type:
            contract_type_name = "%s (code: %s)" % (contract_type.name, getattr(contract_type, 'code', False) or '-')
        else:
            contract_type_name = not_set
        desc = _("employee_type=%s, contract type=%s") % (type_desc, contract_type_name)
        if self._in_trial_period(contract):
            trial_end = getattr(contract, 'trial_date_end', False) or getattr(contract, 'probation_end_date', False)
            desc += _(", still in trial/probation until %s") % trial_end
        return desc

    @api.model
    def _in_trial_period(self, contract):
        """Odoo 19: hr.version uses 'trial_date_end'; older hr.contract used
        'probation_end_date'. True while today is on/before that date."""
        trial_end = getattr(contract, 'trial_date_end', False) or getattr(contract, 'probation_end_date', False)
        return bool(trial_end) and trial_end >= fields.Date.context_today(self)

    @api.model
    def _resolve_latest_contract(self, emp, loan=None):
        """The employee's current/latest contract (or hr.version in Odoo 19)."""
        if loan and hasattr(loan, '_get_latest_contract'):
            return loan._get_latest_contract(emp, sudo=True)
        # Fallback when called without a loan record: mirror
        # loan._get_latest_contract's Odoo 19 (hr.version) logic.
        for fld in ('version_id', 'current_version_id'):
            version = getattr(emp, fld, False)
            if version:
                return version
        for fld in ('version_ids', 'contract_ids'):
            versions = getattr(emp, fld, False)
            if versions:
                if hasattr(versions, 'date_start'):
                    return versions.sorted('date_start', reverse=True)[:1]
                return versions[:1]
        return emp.contract_id if getattr(emp, 'contract_id', False) else False

    @api.model
    def _label_says_permanent(self, label):
        """True only when a contract-type name explicitly says permanent.

        Matches WHOLE WORDS, not substrings. The old `term in name` test
        wrongly treated "Non-Permanent", "Not Permanent", "Unconfirmed" and
        "Irregular" as permanent (they literally contain 'permanent',
        'confirmed' and 'regular'), so those guarantors were never rejected.
        """
        tokens = set(re.findall(r'[a-z]+', (label or '').lower()))
        return bool(tokens & _PERMANENT_TERMS) and not (tokens & _NON_PERMANENT_TERMS)

    @api.model
    def _contract_type_says_permanent(self, contract_type):
        """Judge a hr.contract.type record by its `name` ONLY.

        The `code` field is deliberately ignored: the type counts as
        permanent when its name says permanent (Permanent / Regular /
        Indefinite / Confirmed) AND carries no non-permanent / negating word
        (e.g. 'Non-Permanent', 'Probation').
        """
        if not contract_type:
            return False
        return self._label_says_permanent(str(contract_type.name or ''))

    @api.model
    def _permanent_problem(self, g_emp, loan=None):
        """Return the error text when the employee is NOT permanent staff,
        otherwise None. Read entirely through sudo (see
        ensure_guarantor_is_permanent)."""
        g_emp = g_emp.sudo()
        if self.is_permanent_employee(g_emp, loan):
            return None
        return (
            _("⚠️ Guarantor Ineligible:\n\n"
              "• Employment Status: Guarantor '%(name)s' must be permanent staff. "
              "Employees under probation, contract employment, or any other "
              "non-permanent terms cannot serve as guarantors "
              "(detected: %(detail)s).")
            % {'name': g_emp.name, 'detail': self._describe_contract_type(g_emp, loan)}
        )

    @api.model
    def ensure_guarantor_is_permanent(self, guarantor_employee, loan=None):
        """FR-RESL-007: raise a ValidationError unless the guarantor is
        permanent staff. Single source of truth used by every guarantor entry
        point (guarantee create/write constraint, Find Guarantor wizard,
        replacement flows, request/submit/approve actions).

        Everything is read through sudo(), so the check gives the same result
        for HR and for an ordinary employee — group-restricted fields such as
        employee_type / contract_type_id / trial_date_end must not make the
        check (or its error message) fail for the borrower.
        """
        if not guarantor_employee:
            raise ValidationError(_("Invalid guarantor specified."))
        message = self._permanent_problem(guarantor_employee, loan)
        if message:
            raise ValidationError(message)
        return True

    @api.model
    def is_permanent_employee(self, employee, loan=None):
        """
        FR-RESL-002, FR-RESL-003, FR-RESL-007:
        RSSA loans and guarantees are for PERMANENT staff ONLY. This is a
        strict ALLOW-LIST: an employee only passes when there is an
        explicit "permanent" signal (an is_permanent flag, or a contract
        type whose name says permanent/regular/indefinite/confirmed).
        EVERY other contract type — recognised as non-permanent (probation,
        contract, temporary, casual, intern, fixed-term, trainee) or simply
        unrecognised/blank — is rejected. Nothing falls through to a
        default "assume permanent". Employees under probation, contract
        employment, temporary, casual, internship, freelance, trainee, or
        student status must not pass.

        This check is intentionally independent of whether the contract is
        currently active/in force (that is FR-RESL-009, checked separately
        via _is_contract_active in check_borrower_eligibility /
        ensure_guarantor_is_eligible). An employee's contract TYPE can say
        "Permanent" even while that specific contract record fails the
        active/in-force check (e.g. an expired or not-yet-effective
        record); that must surface as a contract-status problem only, not
        also as a false "not permanent staff" rejection.
        """
        if not employee:
            return False

        emp = employee.sudo()

        # 1. Most authoritative: an explicit is_permanent boolean, if the
        # employee model provides one. Trust it either way.
        if 'is_permanent' in emp._fields:
            return bool(emp.is_permanent)

        # 2. Standard Odoo employee_type: anything other than 'employee'
        # (student, trainee, contractor, freelance) disqualifies outright,
        # before even looking at the contract.
        has_employee_type = 'employee_type' in emp._fields and bool(emp.employee_type)
        if has_employee_type and emp.employee_type != 'employee':
            return False

        # No contract on file at all -> cannot confirm permanence.
        contract = self._resolve_latest_contract(emp, loan)
        if not contract:
            return False

        # 3. Currently within a probation/trial period -> not eligible, no
        # matter what the contract type or employee_type says.
        if self._in_trial_period(contract):
            return False

        # NOTE: whether the contract is currently active/in force is
        # deliberately NOT re-checked here (FR-RESL-009 is enforced
        # independently in check_borrower_eligibility /
        # ensure_guarantor_is_eligible via _is_contract_active), so one root
        # cause never produces two misleading errors.

        # 4. Contract type name, if set, is the ONLY thing consulted from
        # here on - a strict allow-list: the type must explicitly say
        # "permanent" (or an accepted equivalent) to pass. There is
        # deliberately no fallback to employee_type once a type is on file.
        if hasattr(contract, 'contract_type_id') and contract.contract_type_id:
            return self._contract_type_says_permanent(contract.contract_type_id)

        # 5. No contract type recorded at all: there is no explicit
        # "permanent" signal left, so per the strict allow-list an absent
        # signal must reject, not default to permanent.
        return False

    @api.model
    @api.model
    def _loan_contract_active(self, loan, emp):
        contract = loan._get_latest_contract(emp, sudo=True) if hasattr(loan, '_get_latest_contract') else False
        return self._is_contract_active(contract)

    @staticmethod
    def _loan_months_of_service(loan, emp):
        return loan._months_of_service(emp) if hasattr(loan, '_months_of_service') else 0

    @api.model
    def _status_reasons(self, emp):
        """Disciplinary status and suspension leave (FR-RESL-003)."""
        reasons = []
        ok, reason = self.check_employee_disciplinary_status(emp)
        if not ok:
            reasons.append(_("Disciplinary Status: %s") % reason)
        ok, reason = self.check_employee_suspension_leave(emp)
        if not ok:
            reasons.append(_("Suspension: %s") % reason)
        return reasons

    @api.model
    def _retirement_reasons(self, loan, emp):
        """Retirement eligibility (18.2, FR-RESL-004)."""
        years_left = loan._years_to_retirement(emp, retirement_age=60) if hasattr(loan, '_years_to_retirement') else None
        if years_left is None or years_left > 2:
            return []
        reasons = [
            _("Retirement Eligibility: Employee is within two years of mandatory retirement "
              "(age 58 or older) and is not eligible to apply for a new RSSA loan.")
        ]
        # Existing outstanding balance
        outstanding_loans = self.env['resl.loan'].sudo().search([
            ('employee_id', '=', emp.id),
            ('status', '=', 'approved'),
            ('id', '!=', loan.id if loan else 0),
        ])
        total_unsettled = sum(float(rec.approved_amount or 0.0) for rec in outstanding_loans)
        if total_unsettled > 0:
            reasons.append(
                _("Retirement Eligibility: Employees aged 58 or older with an outstanding RSSA "
                  "balance cannot be granted a new loan until existing loans are fully settled.")
            )
        return reasons

    @api.model
    def check_borrower_eligibility(self, loan, employee=None, raise_exception=True):
        """
        Full Business Rules (18.2) & Functional Requirements (18.3) Borrower Validation:
        - FR-RESL-002: Permanent employment status & minimum 3 months continuous service.
        - FR-RESL-003: Not under probation, contract employment, suspension (disciplinary
          record or active "Suspense" leave), or investigation.
        - FR-RESL-004: Retirement eligibility (Age < 58 / > 2 years to retirement; no outstanding balance if >= 58).
        - FR-RESL-009: Active employment contract verified from Employee Module.
        - FR-RESL-010: Returns descriptive reasons for any failure.
        """
        emp = (employee or loan.employee_id).sudo()
        if not emp:
            if raise_exception:
                raise ValidationError(_("Borrower employee record is missing."))
            return False, [_("Borrower employee record is missing.")]

        reasons = []

        # 1. Employment Contract: Must be Active (18.2, FR-RESL-009)
        if not self._loan_contract_active(loan, emp):
            reasons.append(
                _("Employment Contract: Borrower does not have an active employment contract.")
            )

        # 2. Employment Status: Must be Permanent (18.2, FR-RESL-002, FR-RESL-003)
        if not self.is_permanent_employee(emp, loan):
            reasons.append(
                _("Employment Status: Borrower must be permanent staff. Employees under probation, "
                  "contract employment, or any other non-permanent terms are not eligible "
                  "(detected contract type: %s).")
                % self._describe_contract_type(emp, loan)
            )

        # 3. Minimum Service: At least 3 months continuous service (18.2, FR-RESL-002)
        months_service = self._loan_months_of_service(loan, emp)
        min_months = loan._term_config()[0]
        if months_service < min_months:
            reasons.append(
                _("Minimum Service: Borrower has %(months)s month(s) of continuous service. "
                  "At least %(min)s months continuous service is required before applying.")
                % {'months': months_service, 'min': min_months}
            )

        # 4. Retirement Eligibility (18.2, FR-RESL-004) incl. outstanding balance
        reasons += self._retirement_reasons(loan, emp)

        # 5 + 6. Disciplinary status and suspension leave (18.2, FR-RESL-003)
        reasons += self._status_reasons(emp)

        if reasons:
            if raise_exception:
                formatted_reasons = "\n• " + "\n• ".join(reasons)
                raise ValidationError(
                    _("Ineligible RSSA Request:\n%s") % formatted_reasons
                )
            return False, reasons

        return True, []

    @api.model
    def _actor_reasons(self, loan, emp, role):
        """Why a linked employee may not act on a request as `role`."""
        reasons = []
        if not self._loan_contract_active(loan, emp):
            reasons.append(_("Employment Contract: %s does not have an active employment contract.") % role)

        if not self.is_permanent_employee(emp, loan):
            reasons.append(
                _("Employment Status: %(role)s must be permanent staff. Employees under probation, "
                  "contract employment, or any other non-permanent terms are not eligible "
                  "(detected contract type: %(detail)s).")
                % {'role': role, 'detail': self._describe_contract_type(emp, loan)}
            )

        months = self._loan_months_of_service(loan, emp)
        if months < 3:
            reasons.append(
                _("Minimum Service: %(role)s has %(months)s month(s) of continuous service. "
                  "At least 3 months continuous service is required.")
                % {'role': role, 'months': months}
            )
        return reasons + self._status_reasons(emp)

    @api.model
    def check_actor_eligibility(self, loan, user=None, role=None, raise_exception=True):
        """Validate the person ACTING on a request (approver / disburser)
        with the same employment rules the requester must pass, so e.g. an
        HR Accountant or Branch Manager whose own contract is inactive, who is
        not permanent staff, has < 3 months service, or is under a
        disciplinary action / suspension cannot approve or disburse.

        Rules (same helpers as check_borrower_eligibility):
          - active employment contract            (FR-RESL-009)
          - permanent staff                       (FR-RESL-002/003)
          - at least 3 months continuous service  (18.2)
          - no active disciplinary action          (FR-RESL-003)
          - not on an active suspension leave      (FR-RESL-003)
        Borrowing-only rules (retirement window, outstanding balance) are
        deliberately NOT applied: they concern taking a loan, not acting on one.

        System administrators are exempt (they usually have no HR record).
        Returns (True, []) / (False, reasons); raises ValidationError when
        raise_exception is True.
        """
        user = (user or self.env.user).sudo()
        role = role or _("Approver")

        if user.has_group('base.group_system') or user._resl_is_admin():
            return True, []

        emp = self.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1)
        if emp:
            reasons = self._actor_reasons(loan, emp, role)
        else:
            reasons = [_("%(role)s: user '%(user)s' is not linked to an employee record, "
                         "so their eligibility cannot be verified.")
                       % {'role': role, 'user': user.name}]

        if reasons:
            if raise_exception:
                raise ValidationError(
                    _("Ineligible %(role)s (%(user)s):\n%(reasons)s") % {
                        'role': role, 'user': user.name,
                        'reasons': "\n• " + "\n• ".join(reasons),
                    }
                )
            return False, reasons
        return True, []

    @api.model
    def borrower_guarantor_employees(self, loan, exclude_loan_id=None):
        """Distinct guarantors the borrower of `loan` already has on their
        OTHER requests (the request being edited is excluded, so changing or
        replacing its guarantor is judged against the remaining history).

        Not counted: lines that are rejected / replaced / separated, and
        requests that were rejected.
        """
        borrower = loan.employee_id
        if not borrower:
            return self.env['hr.employee']
        exclude = set()
        if loan.id and isinstance(loan.id, int):
            exclude.add(loan.id)
        if exclude_loan_id:
            exclude.add(int(exclude_loan_id))
        domain = [
            ('loan_id.employee_id', '=', borrower.id),
            ('loan_id.status', '!=', 'rejected'),
            ('state', 'not in', ('replaced', 'separated', 'rejected')),
            ('guarantor_id', '!=', False),
        ]
        if exclude:
            domain.append(('loan_id', 'not in', list(exclude)))
        lines = self.env['resl.loan.guarantee'].sudo().search(domain)
        return lines.mapped('guarantor_id')

    @api.model
    def _guarantor_problems(self, loan, guarantor_employee, exclude_loan_id=None):
        """Lazily yield (short_reason, full_message) for the FIRST rule the
        guarantor fails, in the fixed rule order below, then stop. Yields
        nothing when the guarantor is eligible.

        This is the single place the guarantor rules live. It feeds both:
          - ensure_guarantor_is_eligible(): raises the full message, and
          - guarantor_eligibility(): returns the short reason without raising
            (used by the Find Guarantor list to flag people BEFORE selection).
        Rules (BRD 18.2 / 18.3): not the borrower, permanent staff (FR-RESL-007),
        active contract (FR-RESL-009), >= 3 months service, not within 2 years
        of retirement (FR-RESL-004), no active disciplinary action or suspension
        (FR-RESL-003), salary not lower than the borrower's (FR-RESL-007),
        at most 2 active guarantees (FR-RESL-008), and the
        borrower may have at most 2 DISTINCT guarantors across all of their
        requests (each request itself has a single guarantor).
        """
        if not guarantor_employee:
            yield (_("Invalid guarantor"), _("Invalid guarantor specified."))
            return

        g_emp = guarantor_employee.sudo()
        rules = (
            self._rule_not_borrower,          # 0
            self._rule_permanent,             # 1 (FIRST: no misleading contract message)
            self._rule_active_contract,       # 2
            self._rule_minimum_service,       # 3
            self._rule_retirement,            # 4
            self._rule_disciplinary,          # 5
            self._rule_suspension,            # 5b
            self._rule_salary,                # 5c
            self._rule_guarantee_limit,       # 6
            self._rule_borrower_limit,        # 7
        )
        for rule in rules:
            problem = rule(loan, g_emp, exclude_loan_id)
            if problem:
                yield problem
                return

    # Each _rule_* returns (short_reason, full_message) or None.

    @api.model
    def _rule_not_borrower(self, loan, g_emp, exclude_loan_id=None):
        # 0. Cannot guarantee oneself
        if loan.employee_id and loan.employee_id.id == g_emp.id:
            return (_("This is the borrower"),
                    _("Borrower cannot act as their own guarantor."))
        return None

    @api.model
    def _rule_permanent(self, loan, g_emp, exclude_loan_id=None):
        # 1. Permanent staff (FR-RESL-007)
        message = self._permanent_problem(g_emp, loan)
        if message:
            return (_("Not permanent staff (%s)") % self._describe_contract_type(g_emp, loan), message)
        return None

    @api.model
    def _rule_active_contract(self, loan, g_emp, exclude_loan_id=None):
        # 2. Active employment contract (FR-RESL-007, FR-RESL-009)
        if self._loan_contract_active(loan, g_emp):
            return None
        return (_("No active employment contract"),
                _("Guarantor '%s' does not have an active employment contract.") % g_emp.name)

    @api.model
    def _rule_minimum_service(self, loan, g_emp, exclude_loan_id=None):
        # 3. Minimum service: 3 months continuous (18.2)
        months = self._loan_months_of_service(loan, g_emp)
        if months >= 3:
            return None
        return (_("Only %s month(s) of service (3 required)") % months,
                _("Guarantor '%s' has only %s month(s) of continuous service. "
                  "At least 3 months continuous service is required (18.2).") % (g_emp.name, months))

    @api.model
    def _rule_retirement(self, loan, g_emp, exclude_loan_id=None):
        # 4. Retirement (FR-RESL-004)
        years_left = loan._years_to_retirement(g_emp, retirement_age=60) if hasattr(loan, '_years_to_retirement') else None
        if years_left is None or years_left > 2:
            return None
        return (_("Within 2 years of retirement"),
                _("Guarantor '%s' is within two years of mandatory retirement (age 58 or older) "
                  "and is not eligible to serve as a guarantor.") % g_emp.name)

    @api.model
    def _rule_disciplinary(self, loan, g_emp, exclude_loan_id=None):
        # 5. Disciplinary status (FR-RESL-003)
        disp_eligible, disp_reason = self.check_employee_disciplinary_status(g_emp)
        if disp_eligible:
            return None
        return (_("Disciplinary: %s") % disp_reason,
                _("Guarantor '%s' is not eligible due to disciplinary status: %s.")
                % (g_emp.name, disp_reason))

    @api.model
    def _rule_suspension(self, loan, g_emp, exclude_loan_id=None):
        # 5b. Suspension leave (FR-RESL-003)
        susp_eligible, susp_reason = self.check_employee_suspension_leave(g_emp)
        if susp_eligible:
            return None
        return (susp_reason,
                _("Guarantor '%s' is not eligible: %s.") % (g_emp.name, susp_reason))

    @api.model
    def _rule_salary(self, loan, g_emp, exclude_loan_id=None):
        """5c. Salary (FR-RESL-007): the guarantor's basic salary must be equal
        to or greater than the borrower's, OR - when it is lower - the request
        needs a SECOND guarantor and the combined salaries of the two must be
        equal to or greater than the borrower's.
          - no other guarantor on the request yet: a lower-salary guarantor is
            accepted as the first of two (the request then waits for a second).
          - another guarantor already on the request: the combined salary of
            both must cover the borrower, otherwise this one is refused.
        Deliberately generic messages: never disclose salary figures."""
        if not (loan.employee_id and hasattr(loan, '_employee_current_wage')):
            return None
        borrower_salary = float(loan._employee_current_wage(loan.employee_id.sudo()) or 0.0)
        if not borrower_salary:
            return None
        g_wage = float(loan._employee_current_wage(g_emp) or 0.0)
        if g_wage >= borrower_salary:
            return None
        others = [o for o in self._active_guarantors(loan) if o.id != g_emp.id]
        if not others:
            return None
        combined = g_wage + sum(
            float(loan._employee_current_wage(o.sudo()) or 0.0) for o in others
        )
        if combined >= borrower_salary:
            return None
        return (_("Not eligible"),
                _("Guarantor '%s' is not eligible as a guarantor for this request.") % g_emp.name)

    @api.model
    def _rule_guarantee_limit(self, loan, g_emp, exclude_loan_id=None):
        # 6. Guarantee limit: max 2 active borrowers (FR-RESL-008)
        guarantee_model = self.env['resl.loan.guarantee'].sudo()
        domain = [
            ('guarantor_id', '=', g_emp.id),
            ('state', '=', 'accepted'),
            ('loan_id.status', '=', 'approved'),
        ]
        if exclude_loan_id:
            domain.append(('loan_id', '!=', int(exclude_loan_id)))
        guarantees = guarantee_model.search(domain)
        unique_borrowers = set(guarantees.mapped('loan_id.employee_id.id'))
        unique_borrowers.discard(loan.employee_id.id if loan.employee_id else None)
        max_borrowers = self.guarantee_max()
        if len(unique_borrowers) < max_borrowers:
            return None
        return (_("Already guarantees %s borrowers (maximum)") % max_borrowers,
                _("Guarantor '%(name)s' already guarantees the maximum allowed number of active "
                  "borrowers (%(n)s).") % {'name': g_emp.name, 'n': max_borrowers})

    @api.model
    def _rule_borrower_limit(self, loan, g_emp, exclude_loan_id=None):
        # 7. Borrower-side limit: an employee can have at most 2 DISTINCT
        # guarantors across all of their requests. A guarantor the borrower
        # already used before is always fine; a NEW one is refused once the
        # borrower has 2 already (they must pick one of those two).
        if not loan.employee_id:
            return None
        known = self.borrower_guarantor_employees(loan, exclude_loan_id)
        if g_emp.id in known.ids or len(known) < self.guarantor_max():
            return None
        names = ", ".join(known.mapped('name'))
        return (_("Borrower already has %(n)s guarantors (%(names)s)") % {
                    'n': self.guarantor_max(), 'names': names},
                _("This employee already has %(n)s guarantors (%(names)s) on previous "
                  "requests. Please choose one of them for this request.") % {
                    'n': self.guarantor_max(), 'names': names})

    # ── Two-guarantor (combined salary) support ───────────────────────────

    @api.model
    def _active_guarantors(self, loan):
        """Distinct guarantor employees on the request whose line is still in
        play (draft / pending / accepted), i.e. not rejected/replaced/separated."""
        # A guarantor who is being REPLACED stays on the request (still pending /
        # accepted) until the replacement accepts, but for every salary / slot
        # rule below the request is judged as if they were already gone, so the
        # replacement(s) are checked exactly like the guarantor(s) of a new
        # request. `resl_replacing_line_ids` (context) names a line that is about
        # to be replaced but has no replacement line yet.
        replacing = set(self.env.context.get('resl_replacing_line_ids') or [])
        lines = loan.guarantor_line_ids.filtered(
            lambda l: l.guarantor_id
            and l.state not in ('replaced', 'separated', 'rejected')
            and l.id not in replacing
            and not l.is_superseded
        )
        return list(dict.fromkeys(lines.mapped('guarantor_id')))

    @api.model
    def guarantor_coverage(self, loan):
        """How well the request's current guarantors cover the borrower's salary.

        Returns {'count', 'borrower_wage', 'total_wage', 'covered'}. 'covered' is
        True when the SUM of the active guarantors' basic salaries is equal to or
        greater than the borrower's (a single guarantor with a salary >= the
        borrower's covers it on their own). Never exposed to users as figures."""
        guarantors = self._active_guarantors(loan)
        borrower_wage = (
            float(loan._employee_current_wage(loan.employee_id.sudo()) or 0.0)
            if loan.employee_id else 0.0
        )
        total = sum(float(loan._employee_current_wage(g.sudo()) or 0.0) for g in guarantors)
        return {
            'count': len(guarantors),
            'borrower_wage': borrower_wage,
            'total_wage': total,
            'covered': (not borrower_wage) or total >= borrower_wage,
        }

    @api.model
    def guarantor_max(self):
        """Most guarantors one request can have (Configuration > Number of
        guarantors). Default 2; never below 1."""
        try:
            n = int(self.env['ir.config_parameter'].sudo().get_param(
                'resl.max_guarantors', '2') or 2)
        except (TypeError, ValueError):
            n = 2
        return max(n, 1)

    @api.model
    def guarantee_max(self):
        """Most borrowers one employee can guarantee at the same time
        (Configuration > Requests per guarantor). Default 2; never below 1."""
        try:
            n = int(self.env['ir.config_parameter'].sudo().get_param(
                'resl.max_guarantees_per_guarantor', '2') or 2)
        except (TypeError, ValueError):
            n = 2
        return max(n, 1)

    @api.model
    def guarantor_slot_state(self, loan):
        """'open'         - no guarantor yet,
        'needs_second' - one guarantor whose salary alone does not cover the
                         borrower: a second guarantor is required,
        'full'         - nothing more can/needs to be added."""
        cov = self.guarantor_coverage(loan)
        if cov['count'] == 0:
            return 'open'
        if cov['count'] >= self.guarantor_max() or cov['covered']:
            return 'full'
        return 'needs_second'

    @api.model
    def ensure_can_add_guarantor(self, loan, pending_count=0):
        """Gate used whenever a guarantor line is added to a request: at most
        two guarantors, and a second one only when the first does not already
        cover the borrower's salary on their own."""
        cov = self.guarantor_coverage(loan)
        n = cov['count'] + pending_count
        if n >= self.guarantor_max():
            raise ValidationError(_("A request can have at most %s guarantors.") % self.guarantor_max())
        if cov['count'] == 1 and pending_count == 0 and cov['covered']:
            raise ValidationError(_(
                "This request already has a guarantor who covers it, so a second "
                "guarantor is not needed."
            ))
        return True

    @api.model
    def ensure_can_add_replacement(self, loan, old_line):
        """Replacement twin of ensure_can_add_guarantor, used when `old_line`
        is being replaced (Replace Guarantor wizard).

        The request is judged WITHOUT the guarantor being replaced - the same
        rule as Find Guarantor:
          * the first replacement is always allowed (a lower-salary one is
            accepted as the first of two);
          * a second replacement is allowed only while the replacement(s)
            chosen so far do not cover the borrower's salary on their own;
          * never more than two guarantors on the request.
        """
        v = self.with_context(resl_replacing_line_ids=old_line.ids)
        cov = v.guarantor_coverage(loan)
        if cov['count'] >= self.guarantor_max():
            raise ValidationError(_("A request can have at most %s guarantors.") % self.guarantor_max())
        has_replacement = bool(old_line.sudo().replacement_line_ids.filtered(
            lambda l: l.state in ('draft', 'pending', 'accepted')
        ))
        if has_replacement and cov['covered']:
            raise ValidationError(_(
                "The replacement guarantor already covers this request, so a second "
                "guarantor is not needed."
            ))
        return True

    @api.model
    def ensure_guarantor_is_eligible(self, loan, guarantor_employee, exclude_loan_id=None, strict=True):
        """Raise a ValidationError (full message) for the first rule the
        guarantor fails; return True when eligible. See _guarantor_problems."""
        problem = next(self._guarantor_problems(loan, guarantor_employee, exclude_loan_id), None)
        if problem:
            raise ValidationError(problem[1])
        return True

    @api.model
    def guarantor_eligibility(self, loan, guarantor_employee, exclude_loan_id=None):
        """Non-raising twin of ensure_guarantor_is_eligible.
        Returns (True, '') or (False, short_reason)."""
        problem = next(self._guarantor_problems(loan, guarantor_employee, exclude_loan_id), None)
        return (False, problem[0]) if problem else (True, "")

    @api.model
    def validate_guarantor_salaries(self, loans, consider_states=('accepted', 'pending'), strict=False):
        """
        18.2 & FR-RESL-007: Guarantor salary must be equal to or greater than borrower salary.
        """
        for loan in loans or []:
            borrower_salary = float(loan._employee_current_wage(loan.employee_id.sudo()) or 0.0)
            if not borrower_salary:
                continue
            lines = loan.guarantor_line_ids.filtered(
                lambda line: line.guarantor_id and line.state in consider_states
            )
            unique_guarantors = list(dict.fromkeys(lines.mapped('guarantor_id')))
            if not unique_guarantors:
                continue

            wages = [
                float(loan._employee_current_wage(g.sudo()) or 0.0)
                for g in unique_guarantors
            ]
            if len(unique_guarantors) == 1:
                if wages[0] < borrower_salary:
                    raise ValidationError(
                        _("Guarantor '%s' is not eligible.") % unique_guarantors[0].name
                    )
            else:
                if sum(wages) < borrower_salary:
                    raise ValidationError(_("The selected guarantors are not eligible."))
            # A single guarantor must cover the borrower on their own (checked
            # above). With two guarantors only the COMBINED salary has to cover
            # the borrower, so no per-guarantor check is made here any more.
        return True