import logging
from odoo import api, fields, models, tools, _
from odoo.exceptions import UserError, ValidationError
import babel
from datetime import date, datetime, time
from dateutil.relativedelta import relativedelta
from pytz import timezone

_logger = logging.getLogger(__name__)


class HrVersion(models.Model):
    """
    Employee contract based on the visa, work permits
    allows to configure different Salary structure
    """
    _inherit = 'hr.version'
    _description = 'Employee Contract'

    struct_id = fields.Many2one('hr.payroll.structure', string='Salary Structure')
    schedule_pay = fields.Selection([
        ('monthly', 'Monthly'),
        ('quarterly', 'Quarterly'),
        ('semi-annually', 'Semi-annually'),
        ('annually', 'Annually'),
        ('weekly', 'Weekly'),
        ('bi-weekly', 'Bi-weekly'),
        ('bi-monthly', 'Bi-monthly'),
    ], string='Scheduled Pay', index=True, default='monthly',
        help="Defines the frequency of the wage payment.")
    resource_calendar_id = fields.Many2one(required=True, help="Employee's working schedule.")
    hra = fields.Monetary(string='HRA', help="House rent allowance.")
    travel_allowance = fields.Monetary(string="Travel Allowance", help="Travel allowance")
    da = fields.Monetary(string="DA", help="Dearness allowance")
    meal_allowance = fields.Monetary(string="Meal Allowance", help="Meal allowance")
    medical_allowance = fields.Monetary(string="Medical Allowance", help="Medical allowance")
    other_allowance = fields.Monetary(string="Other Allowance", help="Other allowances")
    type_id = fields.Many2one('hr.contract.type', string="Employee Category",
                              required=True, help="Employee category",
                              default=lambda self: self.env['hr.contract.type'].search([], limit=1))

    def get_all_structures(self):
        """
        @return: the structures linked to the given contracts, ordered by hierachy (parent=False first,
                 then first level children and so on) and without duplicata
        """
        structures = self.mapped('struct_id')
        if not structures:
            return []
        # YTI TODO return browse records
        return list(set(structures._get_parent_structure().ids))

    def get_attribute(self, code, attribute):
        return self.env['hr.contract.advantage.template'].search([('code', '=', code)], limit=1)[attribute]

    def set_attribute_value(self, code, active):
        for contract in self:
            if active:
                value = self.env['hr.contract.advantage.template'].search([('code', '=', code)], limit=1).default_value
                contract[code] = value
            else:
                contract[code] = 0.0


class HrPayslip(models.Model):
    _name = 'hr.payslip'
    _description = 'Pay Slip'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'id desc'

    struct_id = fields.Many2one('hr.payroll.structure', string='Structure',
                                help='Defines the rules that have to be applied to this payslip, accordingly '
                                     'to the version/contract chosen.')
    name = fields.Char(string='Payslip Name')
    number = fields.Char(string='Reference', copy=False)
    employee_id = fields.Many2one('hr.employee', string='Employee', required=True)
    operating_unit_id = fields.Many2one(
        'operating.unit',
        string='Operating Unit',
        compute='_compute_operating_unit_id',
        store=True,
        readonly=True,
        index=True
    )
    date_from = fields.Date(string='Date From', required=True,
                            default=lambda self: fields.Date.to_string(date.today().replace(day=1)))
    date_to = fields.Date(string='Date To', required=True,
                          default=lambda self: fields.Date.to_string(
                              (datetime.now() + relativedelta(months=+1, day=1, days=-1)).date()))
    period_id = fields.Many2one(
        'hr.payroll.period',
        string='Period',
        index=True,
        domain="[('state', '=', 'open')]",
        help='Select an open payroll period to automatically set start date, end date, and payment date.'
    )
    payment_date = fields.Date(
        string='Date of Payment',
        copy=False,
        help='Date when salary payment is processed or disbursed'
    )

    @api.onchange('period_id')
    def _onchange_period_id(self):
        if self.period_id:
            self.date_from = self.period_id.date_from
            self.date_to = self.period_id.date_to
            self.payment_date = self.period_id.payment_date

    state = fields.Selection([
        ('draft', 'Draft'),
        ('verify', 'Waiting'),
        ('done', 'Done'),
        ('cancel', 'Rejected'),
    ], string='Status', index=True, readonly=True, copy=False, default='draft',
        help="""* When the payslip is created the status is \'Draft\'
                \n* If the payslip is under verification, the status is \'Waiting\'.
                \n* If the payslip is confirmed then status is set to \'Done\'.
                \n* When user cancel payslip the status is \'Rejected\'.""")

    line_ids = fields.One2many('hr.payslip.line', 'slip_id', string='Payslip Lines')
    company_id = fields.Many2one(
        'res.company', string='Company', copy=False,
        default=lambda self: self.env.company
    )
    worked_days_line_ids = fields.One2many(
        'hr.payslip.worked_days', 'payslip_id',
        string='Payslip Worked Days', copy=True
    )
    input_line_ids = fields.One2many(
        'hr.payslip.input', 'payslip_id',
        string='Payslip Inputs', copy=True
    )
    paid = fields.Boolean(string='Made Payment Order ? ', copy=False)
    note = fields.Text(string='Internal Note')

    # MIGRATION: Replaced contract_id with version_id
    version_id = fields.Many2one('hr.version', string='Employment Version/Contract')

    details_by_salary_rule_category = fields.One2many('hr.payslip.line',
                                                      compute='_compute_details_by_salary_rule_category',
                                                      string='Details by Salary Rule Category')
    credit_note = fields.Boolean(string='Credit Note',
                                 help="Indicates this payslip has a refund of another")
    payslip_run_id = fields.Many2one('hr.payslip.run', string='Payslip Batches', copy=False, index=True)
    payslip_count = fields.Integer(compute='_compute_payslip_count', string="Payslip Computation Details")

    @api.depends('employee_id', 'employee_id.default_operating_unit_id', 'version_id', 'version_id.operating_unit_id')
    def _compute_operating_unit_id(self):
        for payslip in self:
            ou = False
            if payslip.employee_id:
                ou = getattr(payslip.employee_id, 'default_operating_unit_id', False) or getattr(payslip.employee_id, 'operating_unit_id', False)
            if not ou and payslip.version_id:
                ou = getattr(payslip.version_id, 'operating_unit_id', False)
            payslip.operating_unit_id = ou

    @api.model
    def init(self):
        super().init()
        try:
            with self.env.cr.savepoint():
                self.env.cr.execute("""
                    DO $$
                    BEGIN
                        IF EXISTS (
                            SELECT 1 FROM information_schema.columns 
                            WHERE table_name = 'hr_payslip' AND column_name = 'operating_unit_id'
                        ) THEN
                            UPDATE hr_payslip
                            SET operating_unit_id = COALESCE(
                                (SELECT e.default_operating_unit_id FROM hr_employee e WHERE e.id = hr_payslip.employee_id),
                                (SELECT v.operating_unit_id FROM hr_version v WHERE v.id = hr_payslip.version_id)
                            )
                            WHERE operating_unit_id IS NULL;
                        END IF;
                    END $$;
                """)
        except Exception as e:
            _logger.warning("Failed to populate operating_unit_id in hr_payslip init: %s", e)

    def _compute_details_by_salary_rule_category(self):
        for payslip in self:
            payslip.details_by_salary_rule_category = payslip.mapped('line_ids').filtered(lambda line: line.category_id)

    def _compute_payslip_count(self):
        for payslip in self:
            payslip.payslip_count = len(payslip.line_ids)

    @api.constrains('date_from', 'date_to')
    def _check_dates(self):
        if any(self.filtered(lambda payslip: payslip.date_from > payslip.date_to)):
            raise ValidationError(_("Payslip 'Date From' must be earlier 'Date To'."))

    def action_payslip_draft(self):
        slips_to_draft = self.filtered(lambda s: s.state != 'draft')
        if not slips_to_draft:
            return True

        done_slips = slips_to_draft.filtered(lambda s: s.state == 'done' and s.version_id)
        if done_slips:
            self.env.cr.execute("""
                SELECT pl.slip_id, COALESCE(pl.amount, 0.0), p.version_id
                FROM hr_payslip_line pl
                JOIN hr_payslip p ON p.id = pl.slip_id
                WHERE pl.slip_id IN %s AND pl.code = 'CS' AND COALESCE(pl.amount, 0.0) > 0
            """, (tuple(done_slips.ids),))
            for slip_id, cs_amt, version_id in self.env.cr.fetchall():
                if cs_amt > 0 and version_id:
                    self.env.cr.execute("""
                        UPDATE hr_version
                        SET cost_sharing = GREATEST(0.0, COALESCE(cost_sharing, 0.0) - %s),
                            cost_sharing_period = GREATEST(0, COALESCE(cost_sharing_period, 0) - 1)
                        WHERE id = %s
                    """, (float(cs_amt), version_id))

        slips_to_draft.with_context(
            tracking_disable=True,
            mail_create_nolog=True,
            mail_create_nosubscribe=True,
            no_audit=True,
        ).write({'state': 'draft'})
        return True

    def action_payslip_done(self):
        slips_to_done = self.filtered(lambda s: s.state != 'done')
        if not slips_to_done:
            return True

        # Validation: Reference (number) must exist before marking as done
        missing_ref = slips_to_done.filtered(lambda s: not (s.number and str(s.number).strip()))
        if missing_ref:
            emp_names = ", ".join(missing_ref.mapped('employee_id.name')[:5])
            total_missing = len(missing_ref)
            extra_msg = f" and {total_missing - 5} more" if total_missing > 5 else ""
            raise UserError(_(
                "Cannot mark payslip as done because the Reference number is missing.\n\n"
                "The following payslip(s) have no Reference:\n"
                "• %s%s\n\n"
                "A Reference is required before a payslip can be confirmed."
            ) % (emp_names, extra_msg))

        # Only compute uncomputed slips (skip re-computation if lines already exist)
        uncomputed = slips_to_done.filtered(lambda s: not s.line_ids)
        if uncomputed:
            uncomputed.compute_sheet()

        # Bulk Cost Sharing update for slips that have CS > 0
        cs_slips = slips_to_done.filtered(lambda s: s.version_id)
        if cs_slips:
            self.env.cr.execute("""
                SELECT pl.slip_id, COALESCE(pl.amount, 0.0), p.version_id
                FROM hr_payslip_line pl
                JOIN hr_payslip p ON p.id = pl.slip_id
                WHERE pl.slip_id IN %s AND pl.code = 'CS' AND COALESCE(pl.amount, 0.0) > 0
            """, (tuple(cs_slips.ids),))
            for slip_id, cs_amt, version_id in self.env.cr.fetchall():
                if cs_amt > 0 and version_id:
                    self.env.cr.execute("""
                        UPDATE hr_version
                        SET cost_sharing = COALESCE(cost_sharing, 0.0) + %s,
                            cost_sharing_period = COALESCE(cost_sharing_period, 0) + 1
                        WHERE id = %s
                    """, (float(cs_amt), version_id))

        slips_to_done.with_context(
            tracking_disable=True,
            mail_create_nolog=True,
            mail_create_nosubscribe=True,
            no_audit=True,
        ).write({'state': 'done'})
        return True

    def action_payslip_cancel(self):
        slips_to_cancel = self.filtered(lambda s: s.state != 'cancel')
        if not slips_to_cancel:
            return True

        done_slips = slips_to_cancel.filtered(lambda s: s.state == 'done' and s.version_id)
        if done_slips:
            self.env.cr.execute("""
                SELECT pl.slip_id, COALESCE(pl.amount, 0.0), p.version_id
                FROM hr_payslip_line pl
                JOIN hr_payslip p ON p.id = pl.slip_id
                WHERE pl.slip_id IN %s AND pl.code = 'CS' AND COALESCE(pl.amount, 0.0) > 0
            """, (tuple(done_slips.ids),))
            for slip_id, cs_amt, version_id in self.env.cr.fetchall():
                if cs_amt > 0 and version_id:
                    self.env.cr.execute("""
                        UPDATE hr_version
                        SET cost_sharing = GREATEST(0.0, COALESCE(cost_sharing, 0.0) - %s),
                            cost_sharing_period = GREATEST(0, COALESCE(cost_sharing_period, 0) - 1)
                        WHERE id = %s
                    """, (float(cs_amt), version_id))

        slips_to_cancel.with_context(
            tracking_disable=True,
            mail_create_nolog=True,
            mail_create_nosubscribe=True,
            no_audit=True,
        ).write({'state': 'cancel'})
        return True

    def refund_sheet(self):
        for payslip in self:
            copied_payslip = payslip.copy({'credit_note': True, 'name': _('Refund: ') + payslip.name})
            copied_payslip.compute_sheet()
            copied_payslip.action_payslip_done()
        form_view_ref = self.env.ref('om_bunna_hr_payroll.view_hr_payslip_form', False)
        list_view_ref = self.env.ref('om_bunna_hr_payroll.view_hr_payslip_tree', False)
        return {
            'name': (_("Refund Payslip")),
            'view_mode': 'list, form',
            'view_id': False,
            'res_model': 'hr.payslip',
            'type': 'ir.actions.act_window',
            'target': 'current',
            'domain': "[('id', 'in', %s)]" % copied_payslip.ids,
            'views': [(list_view_ref and list_view_ref.id or False, 'list'),
                      (form_view_ref and form_view_ref.id or False, 'form')],
            'context': {}
        }

    def action_send_email(self):
        self.ensure_one()
        ir_model_data = self.env['ir.model.data']
        try:
            template_id = self.env.ref('bunna_hr_payroll.mail_template_payslip').id
        except ValueError:
            template_id = False
        try:
            compose_form_id = ir_model_data._xmlid_lookup('mail.email_compose_message_wizard_form')[1]
        except ValueError:
            compose_form_id = False
        ctx = {
            'default_model': 'hr.payslip',
            'default_res_ids': self.ids,
            'default_use_template': bool(template_id),
            'default_template_id': template_id,
            'default_composition_mode': 'comment',
        }
        return {
            'name': _('Compose Email'),
            'type': 'ir.actions.act_window',
            'view_mode': 'form',
            'res_model': 'mail.compose.message',
            'views': [(compose_form_id, 'form')],
            'view_id': compose_form_id,
            'target': 'new',
            'context': ctx,
        }

    def check_done(self):
        return True

    def unlink(self):
        if any(self.filtered(lambda payslip: payslip.state not in ('draft', 'cancel'))):
            raise UserError(_('You cannot delete a payslip which is not draft or cancelled!'))
        return super(HrPayslip, self).unlink()

    # MIGRATION: Renamed get_contract to get_versions and targeted hr.version
    @api.model
    def get_versions(self, employee, date_from, date_to):
        """
        @param employee: recordset of employee
        @param date_from: date field
        @param date_to: date field
        @return: returns the ids of all the versions for the given employee that need to be considered for the given dates
        """
        # A version is valid if it overlaps with the payslip period
        # Logic: (StartA <= EndB) and (EndA >= StartB)
        # UPDATED: using contract_date_start and contract_date_end
        clause = [
            ('employee_id', '=', employee.id),
            ('contract_date_start', '<=', date_to),
            '|',
            ('contract_date_end', '=', False),
            ('contract_date_end', '>=', date_from)
        ]
        return self.env['hr.version'].search(clause).ids

    def compute_sheet(self):
        if not self:
            return True

        # 1. Bulk delete existing lines if regenerating
        existing_lines = self.mapped('line_ids')
        if existing_lines:
            existing_lines.unlink()

        # 2. Bulk pre-fetch active adjustment lines for all employees in this batch (1 query instead of N)
        emp_ids = self.mapped('employee_id').ids
        all_emp_lines = self.env['hr.payroll.adjustment.line'].sudo().search([
            ('employee_id', 'in', emp_ids),
            ('active', '=', True),
            ('adjustment_id.active', '=', True)
        ]) if 'hr.payroll.adjustment.line' in self.env else self.env['hr.payroll.adjustment.line']
        adj_by_emp = {}
        for l in all_emp_lines:
            if l.employee_id.id not in adj_by_emp:
                adj_by_emp[l.employee_id.id] = l
            else:
                adj_by_emp[l.employee_id.id] |= l

        # 3. Rule cache for the batch
        rules_cache = {}

        allowance_field_map = {
            'HOUSING': 'housing_allowance',
            'HOUSERENT': 'housing_allowance',
            'FUEL': 'fuel_allowance',
            'RA': 'representation_allowance',
            'TRANSPORT': 'transportation_allowance',
            'HARDSHIP': 'hardship_allowance',
            'CIA': 'cash_indemnity',
            'CIA-ALL': 'cash_indemnity',
            'MOBILE': 'mobile_allowance',
            'ACTING': 'acting_allowance',
            'DISTURB': 'disturbance_allowance',
        }
        deduction_field_map = {
            'OD': 'od_deduction',
            'ASBEZA': 'asbeza_deduction',
            'OTHER': 'other_deductions',
            'LU': 'labour_union_contribution',
            'CIAB': 'cash_indemnity_bank',
            'COD': 'court_deductions',
            'PENALTY': 'penalty_amount',
        }

        for payslip in self:
            number = payslip.number or self.env['ir.sequence'].next_by_code('salary.slip')

            # MIGRATION: Use version_id instead of contract_id
            version_ids = payslip.version_id.ids or \
                          self.get_versions(payslip.employee_id, payslip.date_from, payslip.date_to)

            if not version_ids:
                raise ValidationError(
                    _("No running version/contract found for the employee: %s or no version in the given period" % payslip.employee_id.name))

            emp_lines = adj_by_emp.get(payslip.employee_id.id, self.env['hr.payroll.adjustment.line'])

            def _adj_period(l):
                adj = l.adjustment_id
                return getattr(adj, 'payroll_period_id', False) or getattr(adj, 'period_id', False) or getattr(l, 'payroll_period_id', False) or getattr(l, 'period_id', False)

            # Helper to identify OD lines
            def _is_od_line(line):
                if line.code == 'OD':
                    return True
                if line.adjustment_id:
                    adj = line.adjustment_id
                    if adj.code == 'OD':
                        return True
                    name_words = (adj.name or '').upper().split()
                    if 'OD' in name_words or (adj.name or '').upper().startswith('OD'):
                        return True
                return False

            # Strict period scoping for OD adjustments:
            # A payslip must strictly consider only its period's OD adjustment (e.g. June payslip takes only June OD).
            od_lines = [l for l in emp_lines if _is_od_line(l)]
            if od_lines:
                # 1. Match by explicit period_id or payroll_period_id
                period_matched_od = [
                    l for l in od_lines
                    if payslip.period_id and _adj_period(l) == payslip.period_id
                ]
                # 2. Match by period name if period was not explicitly linked on the adjustment record
                if not period_matched_od and payslip.period_id and payslip.period_id.name:
                    p_name = payslip.period_id.name.strip().lower()
                    period_matched_od = [
                        l for l in od_lines
                        if p_name in (l.adjustment_id.name or '').strip().lower()
                    ]

                if period_matched_od:
                    selected_od = period_matched_od
                else:
                    # Exclude any OD lines that explicitly belong to other periods
                    foreign_period_od = [
                        l for l in od_lines
                        if payslip.period_id and _adj_period(l) and _adj_period(l) != payslip.period_id
                    ]
                    candidate_od = [l for l in od_lines if l not in foreign_period_od]
                    if candidate_od:
                        # Fallback: take only the latest active OD adjustment batch (never sum multiple batches)
                        latest_adj_id = max(l.adjustment_id.id for l in candidate_od if l.adjustment_id)
                        selected_od = [l for l in candidate_od if l.adjustment_id and l.adjustment_id.id == latest_adj_id]
                    else:
                        selected_od = []

                non_od_lines = [l for l in emp_lines if not _is_od_line(l)]
                scoped_lines = non_od_lines + selected_od
                emp_lines = self.env['hr.payroll.adjustment.line'].browse([l.id for l in scoped_lines])

            # Helper to identify Cash Indemnity lines
            def _is_ci_line(line):
                if line.code in ('CIAB', 'CIA', 'CIA-ALL', 'CASH_INDEMNITY'):
                    return True
                if line.adjustment_id:
                    adj = line.adjustment_id
                    if adj.code in ('CIAB', 'CIA', 'CIA-ALL', 'CASH_INDEMNITY'):
                        return True
                    name_upper = (adj.name or '').upper()
                    if 'CASH INDEMNITY' in name_upper or 'CIAB' in name_upper:
                        return True
                if line.ciamount and line.ciamount > 0:
                    return True
                return False

            # Strict period scoping for Cash Indemnity adjustments:
            # A payslip must strictly consider only its period's Cash Indemnity adjustment.
            ci_lines = [l for l in emp_lines if _is_ci_line(l)]
            if ci_lines:
                # 1. Match by explicit period_id or payroll_period_id
                period_matched_ci = [
                    l for l in ci_lines
                    if payslip.period_id and _adj_period(l) == payslip.period_id
                ]
                # 2. Match by period name if period was not explicitly linked on the adjustment record
                if not period_matched_ci and payslip.period_id and payslip.period_id.name:
                    p_name = payslip.period_id.name.strip().lower()
                    period_matched_ci = [
                        l for l in ci_lines
                        if p_name in (l.adjustment_id.name or '').strip().lower()
                    ]

                if period_matched_ci:
                    selected_ci = period_matched_ci
                else:
                    # Exclude any CI lines that explicitly belong to other periods
                    foreign_period_ci = [
                        l for l in ci_lines
                        if payslip.period_id and _adj_period(l) and _adj_period(l) != payslip.period_id
                    ]
                    candidate_ci = [l for l in ci_lines if l not in foreign_period_ci]
                    if candidate_ci:
                        # Fallback: take only the latest active CI adjustment batch
                        latest_adj_id = max(l.adjustment_id.id for l in candidate_ci if l.adjustment_id)
                        selected_ci = [l for l in candidate_ci if l.adjustment_id and l.adjustment_id.id == latest_adj_id]
                    else:
                        selected_ci = []

                non_ci_lines = [l for l in emp_lines if not _is_ci_line(l)]
                scoped_lines = non_ci_lines + selected_ci
                emp_lines = self.env['hr.payroll.adjustment.line'].browse([l.id for l in scoped_lines])

            # Helper to identify ASBEZA lines
            def _is_asbeza_line(line):
                if line.code == 'ASBEZA':
                    return True
                if line.adjustment_id and (line.adjustment_id.code == 'ASBEZA' or 'ASBEZA' in (line.adjustment_id.name or '').upper().split()):
                    return True
                return False

            # Strict period scoping for ASBEZA adjustments
            asbeza_lines = [l for l in emp_lines if _is_asbeza_line(l)]
            if asbeza_lines:
                period_matched_asbeza = [
                    l for l in asbeza_lines
                    if payslip.period_id and _adj_period(l) == payslip.period_id
                ]
                if not period_matched_asbeza and payslip.period_id and payslip.period_id.name:
                    p_name = payslip.period_id.name.strip().lower()
                    period_matched_asbeza = [
                        l for l in asbeza_lines
                        if p_name in (l.adjustment_id.name or '').strip().lower()
                    ]
                if period_matched_asbeza:
                    selected_asbeza = period_matched_asbeza
                else:
                    foreign_period_asbeza = [
                        l for l in asbeza_lines
                        if payslip.period_id and _adj_period(l) and _adj_period(l) != payslip.period_id
                    ]
                    candidate_asbeza = [l for l in asbeza_lines if l not in foreign_period_asbeza]
                    if candidate_asbeza:
                        latest_adj_id = max(l.adjustment_id.id for l in candidate_asbeza if l.adjustment_id)
                        selected_asbeza = [l for l in candidate_asbeza if l.adjustment_id and l.adjustment_id.id == latest_adj_id]
                    else:
                        selected_asbeza = []

                non_asbeza_lines = [l for l in emp_lines if not _is_asbeza_line(l)]
                scoped_lines = non_asbeza_lines + selected_asbeza
                emp_lines = self.env['hr.payroll.adjustment.line'].browse([l.id for l in scoped_lines])

            slip_adj_by_emp = dict(adj_by_emp)
            slip_adj_by_emp[payslip.employee_id.id] = emp_lines

            od_amt = sum(l.amount for l in emp_lines if _is_od_line(l))
            asbeza_amt = sum(l.amount for l in emp_lines if l.code == 'ASBEZA' or (l.adjustment_id and l.adjustment_id.code == 'ASBEZA'))
            other_amt = sum(l.amount for l in emp_lines if not l.code or l.code == 'OTHER' or (l.adjustment_id and l.adjustment_id.code == 'OTHER'))
            lu_amt = sum(l.amount for l in emp_lines if l.code == 'LU' or (l.adjustment_id and l.adjustment_id.code == 'LU'))
            ciab_amt = sum(l.amount for l in emp_lines if l.code == 'CIAB' or (l.adjustment_id and l.adjustment_id.code == 'CIAB') or (l.adjustment_id and l.adjustment_id.code in ('CIA', 'CIA-ALL', 'CASH_INDEMNITY') and l.amount > 0))
            cia_all_amt = sum(l.ciamount for l in emp_lines if (l.code in ('CIA', 'CIA-ALL', 'CASH_INDEMNITY') or (l.adjustment_id and l.adjustment_id.code in ('CIA', 'CIA-ALL', 'CASH_INDEMNITY')) or (l.ciamount and l.ciamount > 0)) and l.ciamount)
            cod_amt = sum(l.amount for l in emp_lines if l.code == 'COD' or (l.adjustment_id and l.adjustment_id.code == 'COD'))

            versions = self.env['hr.version'].browse(version_ids)
            version_vals = {
                'od_deduction': od_amt,
                'asbeza_deduction': asbeza_amt,
                'other_deductions': other_amt,
                'labour_union_contribution': lu_amt,
                'cash_indemnity_bank': ciab_amt,
                'court_deductions': cod_amt,
            }
            if cia_all_amt > 0:
                version_vals['cash_indemnity'] = cia_all_amt

            # Compute payslip lines passing pre-fetched adjustments and rule cache
            lines_data = self.with_context(adj_by_emp=slip_adj_by_emp, _rules_cache=rules_cache)._get_payslip_lines(version_ids, payslip.id)
            lines = [(0, 0, line) for line in lines_data]
            payslip.write({'line_ids': lines, 'number': number})

            # Synchronize computed allowances and deductions back to employee's version/contract (single write only if changed)
            if not self.env.context.get('skip_version_sync') and versions:
                lines_by_code = {l['code']: l.get('amount', 0.0) for l in lines_data}
                for code, fname in allowance_field_map.items():
                    if hasattr(versions[0], fname) and code in lines_by_code:
                        version_vals[fname] = lines_by_code[code]

                for code, fname in deduction_field_map.items():
                    if hasattr(versions[0], fname) and code in lines_by_code:
                        version_vals[fname] = lines_by_code[code]

                changed_vals = {}
                v0 = versions[0]
                for k, v in version_vals.items():
                    if hasattr(v0, k) and getattr(v0, k, None) != v:
                        changed_vals[k] = v

                if changed_vals:
                    versions.sudo().write(changed_vals)

        return True

    @api.model
    def get_worked_day_lines(self, versions, date_from, date_to):
        """
        @param versions: Browse record of hr.version
        @return: returns a list of dict containing the input that should be applied
        """
        res = []
        # MIGRATION: Check if resource_calendar is on version or employee.
        # Falling back to employee's calendar if version doesn't have specific one.
        for version in versions:
            # Assumes hr.version might have a structure or calendar, otherwise uses Employee's
            calendar = version.employee_id.resource_calendar_id
            if not calendar:
                continue

            day_from_date = fields.Date.from_string(date_from)
            day_to_date = fields.Date.from_string(date_to)
            start_contract = version.contract_date_start or getattr(version, 'date_start', False)
            end_contract = version.contract_date_end or getattr(version, 'date_end', False)
            if start_contract and start_contract > day_from_date:
                day_from_date = start_contract
            if end_contract and end_contract < day_to_date:
                day_to_date = end_contract

            day_from = datetime.combine(day_from_date, time.min)
            day_to = datetime.combine(day_to_date, time.max)

            # compute leave days
            leaves = {}
            tz = timezone(calendar.tz)
            day_leave_intervals = version.employee_id.list_leaves(day_from, day_to, calendar=calendar)
            for day, hours, leave in day_leave_intervals:
                holiday = leave.holiday_id
                current_leave_struct = leaves.setdefault(holiday.holiday_status_id, {
                    'name': holiday.holiday_status_id.name or _('Global Leaves'),
                    'sequence': 5,
                    'code': holiday.holiday_status_id.code or 'GLOBAL',
                    'number_of_days': 0.0,
                    'number_of_hours': 0.0,
                    'version_id': version.id,  # MIGRATION: updated field
                })
                current_leave_struct['number_of_hours'] -= hours
                work_hours = calendar.get_work_hours_count(
                    tz.localize(datetime.combine(day, time.min)),
                    tz.localize(datetime.combine(day, time.max)),
                    compute_leaves=False,
                )
                if work_hours:
                    current_leave_struct['number_of_days'] -= hours / work_hours

            # compute worked days
            work_data = version.employee_id._get_work_days_data(
                day_from,
                day_to,
                calendar=calendar,
                compute_leaves=False,
            )
            attendances = {
                'name': _("Normal Working Days paid at 100%"),
                'sequence': 1,
                'code': 'WORK100',
                'number_of_days': work_data['days'],
                'number_of_hours': work_data['hours'],
                'version_id': version.id,  # MIGRATION: updated field
            }

            res.append(attendances)
            res.extend(leaves.values())
        return res

    @api.model
    def get_inputs(self, versions, date_from, date_to):
        res = []

        # MIGRATION: Assuming hr.version has a structure_id field like hr.contract did
        # If structure is on Employee, this needs adjustment
        structure_ids = versions.mapped('struct_id').ids
        if not structure_ids:
            # Fallback if structure is defined on Employee
            structure_ids = versions.mapped('employee_id.struct_id').ids

        rule_ids = self.env['hr.payroll.structure'].browse(structure_ids).get_all_rules()
        sorted_rule_ids = [id for id, sequence in sorted(rule_ids, key=lambda x: x[1])]
        inputs = self.env['hr.salary.rule'].browse(sorted_rule_ids).mapped('input_ids')

        for version in versions:
            for input in inputs:
                input_data = {
                    'name': input.name,
                    'code': input.code,
                    'version_id': version.id,  # MIGRATION: updated field
                }
                res += [input_data]
            # Automatically load active manual payroll adjustments for the employee
            if 'hr.payroll.adjustment.line' in self.env and version.employee_id:
                adj_by_emp = self.env.context.get('adj_by_emp')
                if adj_by_emp is not None:
                    manual_lines = adj_by_emp.get(version.employee_id.id, [])
                else:
                    manual_lines = self.env['hr.payroll.adjustment.line'].search([
                        ('employee_id', '=', version.employee_id.id),
                        ('active', '=', True),
                        ('adjustment_id.active', '=', True)
                    ])
                for d in manual_lines:
                    adj_name = d.adjustment_id.name or 'Payroll Adjustment'
                    if d.comments:
                        adj_name = f"{adj_name} ({d.comments})"
                    res += [{
                        'name': adj_name,
                        'code': d.code or 'OTHER',
                        'amount': d.amount,
                        'version_id': version.id,
                    }]
        return res

    @api.model
    def _get_payslip_lines(self, version_ids, payslip_id):
        # MIGRATION: changed arg name from contract_ids to version_ids

        def _sum_salary_rule_category(localdict, category, amount):
            if category.parent_id:
                localdict = _sum_salary_rule_category(localdict, category.parent_id, amount)
            localdict['categories'].dict[category.code] = category.code in localdict['categories'].dict and \
                                                          localdict['categories'].dict[category.code] + amount or amount
            return localdict

        class DummyObject(float):
            def __new__(cls, *args, **kwargs):
                return super(DummyObject, cls).__new__(cls, 0.0)

            @property
            def amount(self):
                return 0.0

            @property
            def number_of_days(self):
                return 0.0

            @property
            def number_of_hours(self):
                return 0.0

            @property
            def total(self):
                return 0.0

            def __getattr__(self, name):
                return 0.0

            def __bool__(self):
                return False

        class BrowsableObject(object):
            def __init__(self, employee_id, dict, env):
                self.employee_id = employee_id
                self.dict = dict or {}
                self.env = env

            def __contains__(self, item):
                return item in self.dict

            def __getitem__(self, item):
                return self.dict.get(item, DummyObject())

            def __iter__(self):
                return iter(self.dict)

            def __getattr__(self, attr):
                if attr in self.dict:
                    return self.dict[attr]
                return DummyObject()

        class InputLine(BrowsableObject):
            """a class that will be used into the python code, mainly for usability purposes"""

            def sum(self, code, from_date, to_date=None):
                if to_date is None:
                    to_date = fields.Date.today()
                self.env.cr.execute("""
                    SELECT sum(amount) as sum
                    FROM hr_payslip as hp, hr_payslip_input as pi
                    WHERE hp.employee_id = %s AND hp.state = 'done'
                    AND hp.date_from >= %s AND hp.date_to <= %s AND hp.id = pi.payslip_id AND pi.code = %s""",
                                    (self.employee_id, from_date, to_date, code))
                return self.env.cr.fetchone()[0] or 0.0

        class WorkedDays(BrowsableObject):
            """a class that will be used into the python code, mainly for usability purposes"""

            def _sum(self, code, from_date, to_date=None):
                if to_date is None:
                    to_date = fields.Date.today()
                self.env.cr.execute("""
                    SELECT sum(number_of_days) as number_of_days, sum(number_of_hours) as number_of_hours
                    FROM hr_payslip as hp, hr_payslip_worked_days as pi
                    WHERE hp.employee_id = %s AND hp.state = 'done'
                    AND hp.date_from >= %s AND hp.date_to <= %s AND hp.id = pi.payslip_id AND pi.code = %s""",
                                    (self.employee_id, from_date, to_date, code))
                return self.env.cr.fetchone()

            def sum(self, code, from_date, to_date=None):
                res = self._sum(code, from_date, to_date)
                return res and res[0] or 0.0

            def sum_hours(self, code, from_date, to_date=None):
                res = self._sum(code, from_date, to_date)
                return res and res[1] or 0.0

        class Payslips(BrowsableObject):
            """a class that will be used into the python code, mainly for usability purposes"""

            def sum(self, code, from_date, to_date=None):
                if to_date is None:
                    to_date = fields.Date.today()
                self.env.cr.execute("""SELECT sum(case when hp.credit_note = False then (COALESCE(pl.amount, 0.0)) else (-COALESCE(pl.amount, 0.0)) end)
                            FROM hr_payslip as hp, hr_payslip_line as pl
                            WHERE hp.employee_id = %s AND hp.state = 'done'
                            AND hp.date_from >= %s AND hp.date_to <= %s AND hp.id = pl.slip_id AND pl.code = %s""",
                                    (self.employee_id, from_date, to_date, code))
                res = self.env.cr.fetchone()
                return res and res[0] or 0.0

        result_dict = {}
        rules_dict = {}
        worked_days_dict = {}
        inputs_dict = {}
        blacklist = []
        payslip = self.env['hr.payslip'].browse(payslip_id)
        for worked_days_line in payslip.worked_days_line_ids:
            worked_days_dict[worked_days_line.code] = worked_days_line
        for input_line in payslip.input_line_ids:
            inputs_dict[input_line.code] = input_line

        categories = BrowsableObject(payslip.employee_id.id, {}, self.env)
        inputs = InputLine(payslip.employee_id.id, inputs_dict, self.env)
        worked_days = WorkedDays(payslip.employee_id.id, worked_days_dict, self.env)
        payslips = Payslips(payslip.employee_id.id, payslip, self.env)
        rules = BrowsableObject(payslip.employee_id.id, rules_dict, self.env)

        baselocaldict = {
            'categories': categories,
            'rules': rules,
            'payslip': payslips,
            'worked_days': worked_days,
            'inputs': inputs,
            'adj_lines': False,
            'getattr': getattr,
            'hasattr': hasattr,
            'len': len,
            'min': min,
            'max': max,
            'round': round,
            'sum': sum,
            'str': str,
            'int': int,
            'float': float,
        }

        # MIGRATION: browse hr.version instead of hr.contract
        versions = self.env['hr.version'].browse(version_ids)

        if len(versions) == 1 and payslip.struct_id:
            structure_ids = list(set(payslip.struct_id._get_parent_structure().ids))
        else:
            # Assuming hr.version has get_all_structures or structure_id
            # If structure is on Employee, logic changes slightly
            structure_ids = versions.mapped('struct_id').ids or versions.mapped('employee_id.struct_id').ids

        rules_cache = self.env.context.get('_rules_cache')
        struct_key = tuple(sorted(structure_ids))
        if rules_cache is not None and struct_key in rules_cache:
            sorted_rules = rules_cache[struct_key]
        else:
            rule_ids = self.env['hr.payroll.structure'].browse(structure_ids).get_all_rules()
            sorted_rule_ids = [id for id, sequence in sorted(rule_ids, key=lambda x: x[1])]
            sorted_rules = self.env['hr.salary.rule'].browse(sorted_rule_ids)
            if rules_cache is not None:
                rules_cache[struct_key] = sorted_rules

        adj_by_emp = self.env.context.get('adj_by_emp')

        for version in versions:
            employee = version.employee_id
            empty_adj = self.env['hr.payroll.adjustment.line'] if 'hr.payroll.adjustment.line' in self.env else False
            emp_adj = adj_by_emp.get(employee.id, empty_adj) if adj_by_emp is not None else False

            # MIGRATION: CRITICAL CHANGE
            # We pass 'contract': version to the dict.
            # This allows existing Salary Rules that use "contract.wage" to work if hr.version has a wage field.
            localdict = dict(baselocaldict, employee=employee, contract=version, adj_lines=emp_adj)

            for rule in sorted_rules:
                key = rule.code + '-' + str(version.id)
                localdict['result'] = None
                localdict['result_qty'] = 1.0
                localdict['result_rate'] = 100
                localdict['rule'] = rule
                # check if the rule can be applied
                if rule._satisfy_condition(localdict) and rule.id not in blacklist:
                    # compute the amount of the rule
                    amount, qty, rate = rule._compute_rule(localdict)
                    # check if there is already a rule computed with that code
                    previous_amount = rule.code in localdict and localdict[rule.code] or 0.0

                    # set/overwrite the amount computed for this rule in the localdict
                    # MIGRATION: Use company from employee or version
                    company = version.employee_id.company_id
                    tot_rule = company.currency_id.round(amount * qty * rate / 100.0)
                    localdict[rule.code] = tot_rule
                    rules_dict[rule.code] = rule

                    # sum the amount for its salary category
                    localdict = _sum_salary_rule_category(localdict, rule.category_id, tot_rule - previous_amount)

                    emp_obj = version.employee_id
                    ou_obj = emp_obj.default_operating_unit_id or getattr(version, 'operating_unit_id', False)
                    is_ifb_val = bool(ou_obj and getattr(ou_obj, 'is_ifb', False))
                    rule_acc_deb = rule.get_rule_account_debit(is_ifb=is_ifb_val)
                    rule_acc_cred = rule.get_rule_account_credit(is_ifb=is_ifb_val)

                    result_dict[key] = {
                        'salary_rule_id': rule.id,
                        'version_id': version.id,  # MIGRATION
                        'name': rule.name,
                        'code': rule.code,
                        'category_id': rule.category_id.id,
                        'sequence': rule.sequence,
                        'appears_on_payslip': rule.appears_on_payslip,
                        'condition_select': rule.condition_select,
                        'condition_python': rule.condition_python,
                        'condition_range': rule.condition_range,
                        'condition_range_min': rule.condition_range_min,
                        'condition_range_max': rule.condition_range_max,
                        'amount_select': rule.amount_select,
                        'amount_fix': rule.amount_fix,
                        'amount_python_compute': rule.amount_python_compute,
                        'amount_percentage': rule.amount_percentage,
                        'amount_percentage_base': rule.amount_percentage_base,
                        'register_id': rule.register_id.id,
                        'amount': amount,
                        'employee_id': version.employee_id.id,
                        'quantity': qty,
                        'rate': rate,
                        'account_debit': rule_acc_deb.id if rule_acc_deb else False,
                        'account_credit': rule_acc_cred.id if rule_acc_cred else False,
                        'account_debit_ifb': rule.account_debit_ifb.id if rule.account_debit_ifb else False,
                        'account_credit_ifb': rule.account_credit_ifb.id if rule.account_credit_ifb else False,
                        'analytic_account_id': rule.analytic_account_id.id,
                        'account_tax_id': rule.account_tax_id.id,
                    }
                else:
                    # blacklist this rule and its children
                    blacklist += [id for id, seq in rule._recursive_search_of_rules()]

        return list(result_dict.values())

    def onchange_employee_id(self, date_from, date_to, employee_id=False, contract_id=False):
        # defaults
        res = {
            'value': {
                'line_ids': [],
                # delete old input lines
                'input_line_ids': [(2, x,) for x in self.input_line_ids.ids],
                # delete old worked days lines
                'worked_days_line_ids': [(2, x,) for x in self.worked_days_line_ids.ids],
                # 'details_by_salary_head':[], TODO put me back
                'name': '',
                'version_id': False,
                'struct_id': False,
            }
        }
        if (not employee_id) or (not date_from) or (not date_to):
            return res
        ttyme = datetime.combine(fields.Date.from_string(date_from), time.min)
        employee = self.env['hr.employee'].browse(employee_id)
        locale = self.env.context.get('lang') or 'en_US'
        res['value'].update({
            'name': _('Salary Slip of %s for %s') % (employee.name, tools.ustr(
                babel.dates.format_date(date=ttyme, format='MMMM-y', locale=locale))),
            'company_id': employee.company_id.id,
        })

        if not self.env.context.get('contract'):
            # fill with the first contract of the employee
            contract_ids = self.get_versions(employee, date_from, date_to)
        else:
            if contract_id:
                # set the list of contract for which the input have to be filled
                contract_ids = [contract_id]
            else:
                # if we don't give the contract, then the input to fill should be for all current contracts of the employee
                contract_ids = self.get_versions(employee, date_from, date_to)

        if not contract_ids:
            return res
        contract = self.env['hr.version'].browse(contract_ids[0])
        res['value'].update({
            'version_id': contract.id
        })
        struct = contract.struct_id
        if not struct:
            return res
        res['value'].update({
            'struct_id': struct.id,
        })
        # computation of the salary input
        contracts = self.env['hr.version'].browse(contract_ids)
        worked_days_line_ids = self.get_worked_day_lines(contracts, date_from, date_to)
        input_line_ids = self.get_inputs(contracts, date_from, date_to)
        res['value'].update({
            'worked_days_line_ids': worked_days_line_ids,
            'input_line_ids': input_line_ids,
        })
        return res

    # MIGRATION: Updated Onchange
    @api.onchange('employee_id', 'date_from', 'date_to')
    def onchange_employee(self):
        self.ensure_one()
        if (not self.employee_id) or (not self.date_from) or (not self.date_to):
            return
        employee = self.employee_id
        date_from = self.date_from
        date_to = self.date_to
        version_ids = []

        ttyme = datetime.combine(fields.Date.from_string(date_from), time.min)
        locale = self.env.context.get('lang') or 'en_US'
        self.name = _('Salary Slip of %s for %s') % (employee.name, tools.ustr(
            babel.dates.format_date(date=ttyme, format='MMMM-y', locale=locale)))
        self.company_id = employee.company_id

        if not self.env.context.get('version') or not self.version_id:
            version_ids = self.get_versions(employee, date_from, date_to)
            if not version_ids:
                return
            self.version_id = self.env['hr.version'].browse(version_ids[0])

        # Attempt to get structure from version, fallback to employee
        if hasattr(self.version_id, 'struct_id') and self.version_id.struct_id:
            self.struct_id = self.version_id.struct_id
        elif employee.struct_id:
            self.struct_id = employee.struct_id

        # computation of the salary input
        versions = self.env['hr.version'].browse(version_ids)
        if versions:
            worked_days_line_ids = self.get_worked_day_lines(versions, date_from, date_to)
            worked_days_lines = self.worked_days_line_ids.browse([])
            for r in worked_days_line_ids:
                worked_days_lines += worked_days_lines.new(r)
            self.worked_days_line_ids = worked_days_lines

            input_line_ids = self.get_inputs(versions, date_from, date_to)
            input_lines = self.input_line_ids.browse([])
            for r in input_line_ids:
                input_lines += input_lines.new(r)
            self.input_line_ids = input_lines
            return

    @api.onchange('version_id')
    def onchange_version(self):
        if not self.version_id:
            self.struct_id = False
        self.with_context(version=True).onchange_employee()
        return

    def get_salary_line_total(self, code):
        self.ensure_one()
        line = self.line_ids.filtered(lambda line: line.code == code)
        if line:
            return line[0].total
        else:
            return 0.0


class HrPayslipLine(models.Model):
    _name = 'hr.payslip.line'
    _inherit = 'hr.salary.rule'
    _description = 'Payslip Line'
    _order = 'version_id, sequence'  # MIGRATION

    slip_id = fields.Many2one('hr.payslip', string='Pay Slip', required=True, ondelete='cascade', index=True)
    salary_rule_id = fields.Many2one('hr.salary.rule', string='Rule', required=True)
    employee_id = fields.Many2one('hr.employee', string='Employee', required=True)
    # MIGRATION: Contract to Version
    version_id = fields.Many2one('hr.version', string='Version/Contract', required=True, index=True)
    rate = fields.Float(string='Rate (%)', default=100.0, digits=(16, 2))
    amount = fields.Float(digits=(16, 2))
    quantity = fields.Float(default=1.0, digits=(16, 2))
    total = fields.Float(compute='_compute_total', string='Total', store=True, digits=(16, 2))

    @api.depends('quantity', 'amount', 'rate')
    def _compute_total(self):
        for line in self:
            line.total = round(float(line.quantity or 0.0) * float(line.amount or 0.0) * float(line.rate or 0.0) / 100.0, 2)

    @api.model_create_multi
    def create(self, vals_list):
        for values in vals_list:
            if 'employee_id' not in values or 'version_id' not in values:
                payslip = self.env['hr.payslip'].browse(values.get('slip_id'))
                values['employee_id'] = values.get('employee_id') or payslip.employee_id.id
                values['version_id'] = values.get('version_id') or payslip.version_id and payslip.version_id.id
                if not values['version_id']:
                    # Relaxed error for testing, but ideally this should be enforced
                    pass
        return super(HrPayslipLine, self).create(vals_list)


class HrPayslipWorkedDays(models.Model):
    _name = 'hr.payslip.worked_days'
    _description = 'Payslip Worked Days'
    _order = 'payslip_id, sequence'

    name = fields.Char(string='Description', required=True)
    payslip_id = fields.Many2one('hr.payslip', string='Pay Slip', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(required=True, index=True, default=10)
    code = fields.Char(required=True, help="The code that can be used in the salary rules")
    number_of_days = fields.Float(string='Number of Days')
    number_of_hours = fields.Float(string='Number of Hours')
    # MIGRATION: Contract to Version
    version_id = fields.Many2one('hr.version', string='Version/Contract', required=True,
                                 help="The version for which applied this input")


class HrPayslipInput(models.Model):
    _name = 'hr.payslip.input'
    _description = 'Payslip Input'
    _order = 'payslip_id, sequence'

    name = fields.Char(string='Description', required=True)
    payslip_id = fields.Many2one('hr.payslip', string='Pay Slip', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(required=True, index=True, default=10)
    code = fields.Char(required=True, help="The code that can be used in the salary rules")
    amount = fields.Float(help="Amount used in computation")
    # MIGRATION: Contract to Version
    version_id = fields.Many2one('hr.version', string='Version/Contract', required=True,
                                 help="The version for which applied this input")


class HrPayslipRun(models.Model):
    _name = 'hr.payslip.run'
    _description = 'Payslip Batches'

    name = fields.Char(required=True)
    slip_ids = fields.One2many('hr.payslip', 'payslip_run_id', string='Payslips')
    state = fields.Selection([
        ('draft', 'Draft'),
        ('done', 'Done'),
        ('close', 'Close'),
    ], string='Status', index=True, readonly=True, copy=False, default='draft')
    date_start = fields.Date(
        string='Date From', required=True,
        default=lambda self: fields.Date.to_string(date.today().replace(day=1))
    )
    date_end = fields.Date(
        string='Date To', required=True,
        default=lambda self: fields.Date.to_string((datetime.now() + relativedelta(months=+1, day=1, days=-1)).date())
    )
    period_id = fields.Many2one(
        'hr.payroll.period',
        string='Period',
        domain="[('state', '=', 'open')]",
        help='Select an open payroll period to automatically set start date, end date, and payment date.'
    )
    payment_date = fields.Date(
        string='Date of Payment',
        copy=False,
        help='Date when salary payment is processed or disbursed'
    )
    credit_note = fields.Boolean(string='Credit Note',
                                 help="If its checked, indicates that all payslips generated from here are refund payslips.")

    @api.onchange('period_id')
    def _onchange_period_id(self):
        if self.period_id:
            self.date_start = self.period_id.date_from
            self.date_end = self.period_id.date_to
            self.payment_date = self.period_id.payment_date
            if not self.name:
                self.name = self.period_id.name

    def action_compute_sheet(self):
        """Computes payslip sheets for all draft payslips in this batch with high-performance settings."""
        for run in self:
            draft_slips = run.slip_ids.filtered(lambda s: s.state == 'draft')
            if draft_slips:
                draft_slips.with_context(
                    tracking_disable=True,
                    mail_create_nolog=True,
                    mail_create_nosubscribe=True,
                    no_audit=True,
                    skip_version_sync=True,
                ).compute_sheet()
        return True

    def draft_payslip_run(self):
        for run in self:
            run.slip_ids.action_payslip_draft()
        return self.write({'state': 'draft'})

    def action_payslip_run(self):
        return self.draft_payslip_run()

    def close_payslip_run(self):
        return self.write({'state': 'close'})

    def done_payslip_run(self):
        for run in self:
            run.slip_ids.action_payslip_done()
        return self.write({'state': 'done'})

    def unlink(self):
        if any(self.filtered(lambda payslip_run: payslip_run.state not in ('draft'))):
            raise UserError(_('You cannot delete a payslip batch which is not draft!'))
        return super(HrPayslipRun, self).unlink()


# import babel
# from datetime import date, datetime, time
# from dateutil.relativedelta import relativedelta
# from pytz import timezone
# from odoo import api, fields, models, tools, _
# from odoo.exceptions import UserError, ValidationError
#
#
# class HrPayslip(models.Model):
#     _name = 'hr.payslip'
#     _description = 'Pay Slip'
#     _inherit = ['mail.thread', 'mail.activity.mixin']
#     _order = 'id desc'
#
#     struct_id = fields.Many2one('hr.payroll.structure', string='Structure',
#                                 help='Defines the rules that have to be applied to this payslip, accordingly '
#                                      'to the version/contract chosen.')
#     name = fields.Char(string='Payslip Name')
#     number = fields.Char(string='Reference', copy=False)
#     employee_id = fields.Many2one('hr.employee', string='Employee', required=True)
#     date_from = fields.Date(string='Date From', required=True,
#                             default=lambda self: fields.Date.to_string(date.today().replace(day=1)))
#     date_to = fields.Date(string='Date To', required=True,
#                           default=lambda self: fields.Date.to_string(
#                               (datetime.now() + relativedelta(months=+1, day=1, days=-1)).date()))
#
#     state = fields.Selection([
#         ('draft', 'Draft'),
#         ('verify', 'Waiting'),
#         ('done', 'Done'),
#         ('cancel', 'Rejected'),
#     ], string='Status', index=True, readonly=True, copy=False, default='draft',
#         help="""* When the payslip is created the status is \'Draft\'
#                 \n* If the payslip is under verification, the status is \'Waiting\'.
#                 \n* If the payslip is confirmed then status is set to \'Done\'.
#                 \n* When user cancel payslip the status is \'Rejected\'.""")
#
#     line_ids = fields.One2many('hr.payslip.line', 'slip_id', string='Payslip Lines')
#     company_id = fields.Many2one(
#         'res.company', string='Company', copy=False,
#         default=lambda self: self.env.company
#     )
#     worked_days_line_ids = fields.One2many(
#         'hr.payslip.worked_days', 'payslip_id',
#         string='Payslip Worked Days', copy=True
#     )
#     input_line_ids = fields.One2many(
#         'hr.payslip.input', 'payslip_id',
#         string='Payslip Inputs', copy=True
#     )
#     paid = fields.Boolean(string='Made Payment Order ? ', copy=False)
#     note = fields.Text(string='Internal Note')
#
#     # MIGRATION: Replaced contract_id with version_id
#     version_id = fields.Many2one('hr.version', string='Employment Version/Contract')
#
#     details_by_salary_rule_category = fields.One2many('hr.payslip.line',
#                                                       compute='_compute_details_by_salary_rule_category',
#                                                       string='Details by Salary Rule Category')
#     credit_note = fields.Boolean(string='Credit Note',
#                                  help="Indicates this payslip has a refund of another")
#     payslip_run_id = fields.Many2one('hr.payslip.run', string='Payslip Batches', copy=False)
#     payslip_count = fields.Integer(compute='_compute_payslip_count', string="Payslip Computation Details")
#
#     def _compute_details_by_salary_rule_category(self):
#         for payslip in self:
#             payslip.details_by_salary_rule_category = payslip.mapped('line_ids').filtered(lambda line: line.category_id)
#
#     def _compute_payslip_count(self):
#         for payslip in self:
#             payslip.payslip_count = len(payslip.line_ids)
#
#     @api.constrains('date_from', 'date_to')
#     def _check_dates(self):
#         if any(self.filtered(lambda payslip: payslip.date_from > payslip.date_to)):
#             raise ValidationError(_("Payslip 'Date From' must be earlier 'Date To'."))
#
#     def action_payslip_draft(self):
#         return self.write({'state': 'draft'})
#
#     def action_payslip_done(self):
#         self.compute_sheet()
#         return self.write({'state': 'done'})
#
#     def action_payslip_cancel(self):
#         return self.write({'state': 'cancel'})
#
#     def refund_sheet(self):
#         for payslip in self:
#             copied_payslip = payslip.copy({'credit_note': True, 'name': _('Refund: ') + payslip.name})
#             copied_payslip.compute_sheet()
#             copied_payslip.action_payslip_done()
#         form_view_ref = self.env.ref('om_bunna_hr_payroll.view_hr_payslip_form', False)
#         list_view_ref = self.env.ref('om_bunna_hr_payroll.view_hr_payslip_tree', False)
#         return {
#             'name': (_("Refund Payslip")),
#             'view_mode': 'list, form',
#             'view_id': False,
#             'view_type': 'form',
#             'res_model': 'hr.payslip',
#             'type': 'ir.actions.act_window',
#             'target': 'current',
#             'domain': "[('id', 'in', %s)]" % copied_payslip.ids,
#             'views': [(list_view_ref and list_view_ref.id or False, 'list'),
#                       (form_view_ref and form_view_ref.id or False, 'form')],
#             'context': {}
#         }
#
#     def action_send_email(self):
#         self.ensure_one()
#         ir_model_data = self.env['ir.model.data']
#         try:
#             template_id = self.env.ref('bunna_hr_payroll.mail_template_payslip').id
#         except ValueError:
#             template_id = False
#         try:
#             compose_form_id = ir_model_data._xmlid_lookup('mail.email_compose_message_wizard_form')[1]
#         except ValueError:
#             compose_form_id = False
#         ctx = {
#             'default_model': 'hr.payslip',
#             'default_res_ids': self.ids,
#             'default_use_template': bool(template_id),
#             'default_template_id': template_id,
#             'default_composition_mode': 'comment',
#         }
#         return {
#             'name': _('Compose Email'),
#             'type': 'ir.actions.act_window',
#             'view_mode': 'form',
#             'res_model': 'mail.compose.message',
#             'views': [(compose_form_id, 'form')],
#             'view_id': compose_form_id,
#             'target': 'new',
#             'context': ctx,
#         }
#
#     def check_done(self):
#         return True
#
#     def unlink(self):
#         if any(self.filtered(lambda payslip: payslip.state not in ('draft', 'cancel'))):
#             raise UserError(_('You cannot delete a payslip which is not draft or cancelled!'))
#         return super(HrPayslip, self).unlink()
#
#     # MIGRATION: Renamed get_contract to get_versions and targeted hr.version
#     @api.model
#     def get_versions(self, employee, date_from, date_to):
#         """
#         @param employee: recordset of employee
#         @param date_from: date field
#         @param date_to: date field
#         @return: returns the ids of all the versions for the given employee that need to be considered for the given dates
#         """
#         # A version is valid if it overlaps with the payslip period
#         # Logic: (StartA <= EndB) and (EndA >= StartB)
#         # Assuming hr.version has date_start and date_end fields
#         clause = [
#             ('employee_id', '=', employee.id),
#             ('date_start', '<=', date_to),
#             '|',
#             ('date_end', '=', False),
#             ('date_end', '>=', date_from)
#         ]
#         return self.env['hr.version'].search(clause).ids
#
#     def compute_sheet(self):
#         for payslip in self:
#             number = payslip.number or self.env['ir.sequence'].next_by_code('salary.slip')
#             # delete old payslip lines
#             payslip.line_ids.unlink()
#
#             # MIGRATION: Use version_id instead of contract_id
#             version_ids = payslip.version_id.ids or \
#                           self.get_versions(payslip.employee_id, payslip.date_from, payslip.date_to)
#
#             if not version_ids:
#                 raise ValidationError(
#                     _("No running version/contract found for the employee: %s or no version in the given period" % payslip.employee_id.name))
#
#             # MIGRATION: Pass version_ids
#             lines = [(0, 0, line) for line in self._get_payslip_lines(version_ids, payslip.id)]
#             payslip.write({'line_ids': lines, 'number': number})
#         return True
#
#     @api.model
#     def get_worked_day_lines(self, versions, date_from, date_to):
#         """
#         @param versions: Browse record of hr.version
#         @return: returns a list of dict containing the input that should be applied
#         """
#         res = []
#         # MIGRATION: Check if resource_calendar is on version or employee.
#         # Falling back to employee's calendar if version doesn't have specific one.
#         for version in versions:
#             # Assumes hr.version might have a structure or calendar, otherwise uses Employee's
#             calendar = version.employee_id.resource_calendar_id
#             if not calendar:
#                 continue
#
#             day_from = datetime.combine(fields.Date.from_string(date_from), time.min)
#             day_to = datetime.combine(fields.Date.from_string(date_to), time.max)
#
#             # compute leave days
#             leaves = {}
#             tz = timezone(calendar.tz)
#             day_leave_intervals = version.employee_id.list_leaves(day_from, day_to, calendar=calendar)
#             for day, hours, leave in day_leave_intervals:
#                 holiday = leave.holiday_id
#                 current_leave_struct = leaves.setdefault(holiday.holiday_status_id, {
#                     'name': holiday.holiday_status_id.name or _('Global Leaves'),
#                     'sequence': 5,
#                     'code': holiday.holiday_status_id.code or 'GLOBAL',
#                     'number_of_days': 0.0,
#                     'number_of_hours': 0.0,
#                     'version_id': version.id,  # MIGRATION: updated field
#                 })
#                 current_leave_struct['number_of_hours'] -= hours
#                 work_hours = calendar.get_work_hours_count(
#                     tz.localize(datetime.combine(day, time.min)),
#                     tz.localize(datetime.combine(day, time.max)),
#                     compute_leaves=False,
#                 )
#                 if work_hours:
#                     current_leave_struct['number_of_days'] -= hours / work_hours
#
#             # compute worked days
#             work_data = version.employee_id._get_work_days_data(
#                 day_from,
#                 day_to,
#                 calendar=calendar,
#                 compute_leaves=False,
#             )
#             attendances = {
#                 'name': _("Normal Working Days paid at 100%"),
#                 'sequence': 1,
#                 'code': 'WORK100',
#                 'number_of_days': work_data['days'],
#                 'number_of_hours': work_data['hours'],
#                 'version_id': version.id,  # MIGRATION: updated field
#             }
#
#             res.append(attendances)
#             res.extend(leaves.values())
#         return res
#
#     @api.model
#     def get_inputs(self, versions, date_from, date_to):
#         res = []
#
#         # MIGRATION: Assuming hr.version has a structure_id field like hr.contract did
#         # If structure is on Employee, this needs adjustment
#         structure_ids = versions.mapped('struct_id').ids
#         if not structure_ids:
#             # Fallback if structure is defined on Employee
#             structure_ids = versions.mapped('employee_id.struct_id').ids
#
#         rule_ids = self.env['hr.payroll.structure'].browse(structure_ids).get_all_rules()
#         sorted_rule_ids = [id for id, sequence in sorted(rule_ids, key=lambda x: x[1])]
#         inputs = self.env['hr.salary.rule'].browse(sorted_rule_ids).mapped('input_ids')
#
#         for version in versions:
#             for input in inputs:
#                 input_data = {
#                     'name': input.name,
#                     'code': input.code,
#                     'version_id': version.id,  # MIGRATION: updated field
#                 }
#                 res += [input_data]
#         return res
#
#     @api.model
#     def _get_payslip_lines(self, version_ids, payslip_id):
#         # MIGRATION: changed arg name from contract_ids to version_ids
#
#         def _sum_salary_rule_category(localdict, category, amount):
#             if category.parent_id:
#                 localdict = _sum_salary_rule_category(localdict, category.parent_id, amount)
#             localdict['categories'].dict[category.code] = category.code in localdict['categories'].dict and \
#                                                           localdict['categories'].dict[category.code] + amount or amount
#             return localdict
#
#         class BrowsableObject(object):
#             def __init__(self, employee_id, dict, env):
#                 self.employee_id = employee_id
#                 self.dict = dict
#                 self.env = env
#
#             def __getattr__(self, attr):
#                 return attr in self.dict and self.dict.__getitem__(attr) or 0.0
#
#         class InputLine(BrowsableObject):
#             """a class that will be used into the python code, mainly for usability purposes"""
#
#             def sum(self, code, from_date, to_date=None):
#                 if to_date is None:
#                     to_date = fields.Date.today()
#                 self.env.cr.execute("""
#                     SELECT sum(amount) as sum
#                     FROM hr_payslip as hp, hr_payslip_input as pi
#                     WHERE hp.employee_id = %s AND hp.state = 'done'
#                     AND hp.date_from >= %s AND hp.date_to <= %s AND hp.id = pi.payslip_id AND pi.code = %s""",
#                                     (self.employee_id, from_date, to_date, code))
#                 return self.env.cr.fetchone()[0] or 0.0
#
#         class WorkedDays(BrowsableObject):
#             """a class that will be used into the python code, mainly for usability purposes"""
#
#             def _sum(self, code, from_date, to_date=None):
#                 if to_date is None:
#                     to_date = fields.Date.today()
#                 self.env.cr.execute("""
#                     SELECT sum(number_of_days) as number_of_days, sum(number_of_hours) as number_of_hours
#                     FROM hr_payslip as hp, hr_payslip_worked_days as pi
#                     WHERE hp.employee_id = %s AND hp.state = 'done'
#                     AND hp.date_from >= %s AND hp.date_to <= %s AND hp.id = pi.payslip_id AND pi.code = %s""",
#                                     (self.employee_id, from_date, to_date, code))
#                 return self.env.cr.fetchone()
#
#             def sum(self, code, from_date, to_date=None):
#                 res = self._sum(code, from_date, to_date)
#                 return res and res[0] or 0.0
#
#             def sum_hours(self, code, from_date, to_date=None):
#                 res = self._sum(code, from_date, to_date)
#                 return res and res[1] or 0.0
#
#         class Payslips(BrowsableObject):
#             """a class that will be used into the python code, mainly for usability purposes"""
#
#             def sum(self, code, from_date, to_date=None):
#                 if to_date is None:
#                     to_date = fields.Date.today()
#                 self.env.cr.execute("""SELECT sum(case when hp.credit_note = False then (COALESCE(pl.amount, 0.0)) else (-COALESCE(pl.amount, 0.0)) end)
#                             FROM hr_payslip as hp, hr_payslip_line as pl
#                             WHERE hp.employee_id = %s AND hp.state = 'done'
#                             AND hp.date_from >= %s AND hp.date_to <= %s AND hp.id = pl.slip_id AND pl.code = %s""",
#                                     (self.employee_id, from_date, to_date, code))
#                 res = self.env.cr.fetchone()
#                 return res and res[0] or 0.0
#
#         result_dict = {}
#         rules_dict = {}
#         worked_days_dict = {}
#         inputs_dict = {}
#         blacklist = []
#         payslip = self.env['hr.payslip'].browse(payslip_id)
#         for worked_days_line in payslip.worked_days_line_ids:
#             worked_days_dict[worked_days_line.code] = worked_days_line
#         for input_line in payslip.input_line_ids:
#             inputs_dict[input_line.code] = input_line
#
#         categories = BrowsableObject(payslip.employee_id.id, {}, self.env)
#         inputs = InputLine(payslip.employee_id.id, inputs_dict, self.env)
#         worked_days = WorkedDays(payslip.employee_id.id, worked_days_dict, self.env)
#         payslips = Payslips(payslip.employee_id.id, payslip, self.env)
#         rules = BrowsableObject(payslip.employee_id.id, rules_dict, self.env)
#
#         baselocaldict = {'categories': categories, 'rules': rules, 'payslip': payslips, 'worked_days': worked_days,
#                          'inputs': inputs}
#
#         # MIGRATION: browse hr.version instead of hr.contract
#         versions = self.env['hr.version'].browse(version_ids)
#
#         if len(versions) == 1 and payslip.struct_id:
#             structure_ids = list(set(payslip.struct_id._get_parent_structure().ids))
#         else:
#             # Assuming hr.version has get_all_structures or structure_id
#             # If structure is on Employee, logic changes slightly
#             structure_ids = versions.mapped('struct_id').ids or versions.mapped('employee_id.struct_id').ids
#
#         rule_ids = self.env['hr.payroll.structure'].browse(structure_ids).get_all_rules()
#         sorted_rule_ids = [id for id, sequence in sorted(rule_ids, key=lambda x: x[1])]
#         sorted_rules = self.env['hr.salary.rule'].browse(sorted_rule_ids)
#
#         for version in versions:
#             employee = version.employee_id
#
#             # MIGRATION: CRITICAL CHANGE
#             # We pass 'contract': version to the dict.
#             # This allows existing Salary Rules that use "contract.wage" to work if hr.version has a wage field.
#             localdict = dict(baselocaldict, employee=employee, contract=version)
#
#             for rule in sorted_rules:
#                 key = rule.code + '-' + str(version.id)
#                 localdict['result'] = None
#                 localdict['result_qty'] = 1.0
#                 localdict['result_rate'] = 100
#                 # check if the rule can be applied
#                 if rule._satisfy_condition(localdict) and rule.id not in blacklist:
#                     # compute the amount of the rule
#                     amount, qty, rate = rule._compute_rule(localdict)
#                     # check if there is already a rule computed with that code
#                     previous_amount = rule.code in localdict and localdict[rule.code] or 0.0
#
#                     # set/overwrite the amount computed for this rule in the localdict
#                     # MIGRATION: Use company from employee or version
#                     company = version.employee_id.company_id
#                     tot_rule = company.currency_id.round(amount * qty * rate / 100.0)
#                     localdict[rule.code] = tot_rule
#                     rules_dict[rule.code] = rule
#
#                     # sum the amount for its salary category
#                     localdict = _sum_salary_rule_category(localdict, rule.category_id, tot_rule - previous_amount)
#
#                     result_dict[key] = {
#                         'salary_rule_id': rule.id,
#                         'version_id': version.id,  # MIGRATION
#                         'name': rule.name,
#                         'code': rule.code,
#                         'category_id': rule.category_id.id,
#                         'sequence': rule.sequence,
#                         'appears_on_payslip': rule.appears_on_payslip,
#                         'condition_select': rule.condition_select,
#                         'condition_python': rule.condition_python,
#                         'condition_range': rule.condition_range,
#                         'condition_range_min': rule.condition_range_min,
#                         'condition_range_max': rule.condition_range_max,
#                         'amount_select': rule.amount_select,
#                         'amount_fix': rule.amount_fix,
#                         'amount_python_compute': rule.amount_python_compute,
#                         'amount_percentage': rule.amount_percentage,
#                         'amount_percentage_base': rule.amount_percentage_base,
#                         'register_id': rule.register_id.id,
#                         'amount': amount,
#                         'employee_id': version.employee_id.id,
#                         'quantity': qty,
#                         'rate': rate,
#                     }
#                 else:
#                     # blacklist this rule and its children
#                     blacklist += [id for id, seq in rule._recursive_search_of_rules()]
#
#         return list(result_dict.values())
#
#
#     def onchange_employee_id(self, date_from, date_to, employee_id=False, contract_id=False):
#         #defaults
#         res = {
#             'value': {
#                 'line_ids': [],
#                 #delete old input lines
#                 'input_line_ids': [(2, x,) for x in self.input_line_ids.ids],
#                 #delete old worked days lines
#                 'worked_days_line_ids': [(2, x,) for x in self.worked_days_line_ids.ids],
#                 #'details_by_salary_head':[], TODO put me back
#                 'name': '',
#                 'version_id': False,
#                 'struct_id': False,
#             }
#         }
#         if (not employee_id) or (not date_from) or (not date_to):
#             return res
#         ttyme = datetime.combine(fields.Date.from_string(date_from), time.min)
#         employee = self.env['hr.employee'].browse(employee_id)
#         locale = self.env.context.get('lang') or 'en_US'
#         res['value'].update({
#             'name': _('Salary Slip of %s for %s') % (employee.name, tools.ustr(babel.dates.format_date(date=ttyme, format='MMMM-y', locale=locale))),
#             'company_id': employee.company_id.id,
#         })
#
#         if not self.env.context.get('contract'):
#             #fill with the first contract of the employee
#             contract_ids = self.get_versions(employee, date_from, date_to)
#         else:
#             if contract_id:
#                 #set the list of contract for which the input have to be filled
#                 contract_ids = [contract_id]
#             else:
#                 #if we don't give the contract, then the input to fill should be for all current contracts of the employee
#                 contract_ids = self.get_versions(employee, date_from, date_to)
#
#         if not contract_ids:
#             return res
#         contract = self.env['hr.version'].browse(contract_ids[0])
#         res['value'].update({
#             'version_id': contract.id
#         })
#         struct = contract.struct_id
#         if not struct:
#             return res
#         res['value'].update({
#             'struct_id': struct.id,
#         })
#         #computation of the salary input
#         contracts = self.env['hr.version'].browse(contract_ids)
#         worked_days_line_ids = self.get_worked_day_lines(contracts, date_from, date_to)
#         input_line_ids = self.get_inputs(contracts, date_from, date_to)
#         res['value'].update({
#             'worked_days_line_ids': worked_days_line_ids,
#             'input_line_ids': input_line_ids,
#         })
#         return res
#
#     # MIGRATION: Updated Onchange
#     @api.onchange('employee_id', 'date_from', 'date_to')
#     def onchange_employee(self):
#         self.ensure_one()
#         if (not self.employee_id) or (not self.date_from) or (not self.date_to):
#             return
#         employee = self.employee_id
#         date_from = self.date_from
#         date_to = self.date_to
#         version_ids = []
#
#         ttyme = datetime.combine(fields.Date.from_string(date_from), time.min)
#         locale = self.env.context.get('lang') or 'en_US'
#         self.name = _('Salary Slip of %s for %s') % (employee.name, tools.ustr(
#             babel.dates.format_date(date=ttyme, format='MMMM-y', locale=locale)))
#         self.company_id = employee.company_id
#
#         if not self.env.context.get('version') or not self.version_id:
#             version_ids = self.get_versions(employee, date_from, date_to)
#             if not version_ids:
#                 return
#             self.version_id = self.env['hr.version'].browse(version_ids[0])
#
#         # Attempt to get structure from version, fallback to employee
#         if hasattr(self.version_id, 'struct_id') and self.version_id.struct_id:
#             self.struct_id = self.version_id.struct_id
#         elif employee.struct_id:
#             self.struct_id = employee.struct_id
#
#         # computation of the salary input
#         versions = self.env['hr.version'].browse(version_ids)
#         if versions:
#             worked_days_line_ids = self.get_worked_day_lines(versions, date_from, date_to)
#             worked_days_lines = self.worked_days_line_ids.browse([])
#             for r in worked_days_line_ids:
#                 worked_days_lines += worked_days_lines.new(r)
#             self.worked_days_line_ids = worked_days_lines
#
#             input_line_ids = self.get_inputs(versions, date_from, date_to)
#             input_lines = self.input_line_ids.browse([])
#             for r in input_line_ids:
#                 input_lines += input_lines.new(r)
#             self.input_line_ids = input_lines
#             return
#
#     @api.onchange('version_id')
#     def onchange_version(self):
#         if not self.version_id:
#             self.struct_id = False
#         self.with_context(version=True).onchange_employee()
#         return
#
#     def get_salary_line_total(self, code):
#         self.ensure_one()
#         line = self.line_ids.filtered(lambda line: line.code == code)
#         if line:
#             return line[0].total
#         else:
#             return 0.0
#
#
# class HrPayslipLine(models.Model):
#     _name = 'hr.payslip.line'
#     _inherit = 'hr.salary.rule'
#     _description = 'Payslip Line'
#     _order = 'version_id, sequence'  # MIGRATION
#
#     slip_id = fields.Many2one('hr.payslip', string='Pay Slip', required=True, ondelete='cascade')
#     salary_rule_id = fields.Many2one('hr.salary.rule', string='Rule', required=True)
#     employee_id = fields.Many2one('hr.employee', string='Employee', required=True)
#     # MIGRATION: Contract to Version
#     version_id = fields.Many2one('hr.version', string='Version/Contract', required=True, index=True)
#     rate = fields.Float(string='Rate (%)', default=100.0)
#     amount = fields.Float()
#     quantity = fields.Float(default=1.0)
#     total = fields.Float(compute='_compute_total', string='Total')
#
#     @api.depends('quantity', 'amount', 'rate')
#     def _compute_total(self):
#         for line in self:
#             line.total = float(line.quantity) * line.amount * line.rate / 100
#
#     @api.model_create_multi
#     def create(self, vals_list):
#         for values in vals_list:
#             if 'employee_id' not in values or 'version_id' not in values:
#                 payslip = self.env['hr.payslip'].browse(values.get('slip_id'))
#                 values['employee_id'] = values.get('employee_id') or payslip.employee_id.id
#                 values['version_id'] = values.get('version_id') or payslip.version_id and payslip.version_id.id
#                 if not values['version_id']:
#                     # Relaxed error for testing, but ideally this should be enforced
#                     pass
#         return super(HrPayslipLine, self).create(vals_list)
#
#
# class HrPayslipWorkedDays(models.Model):
#     _name = 'hr.payslip.worked_days'
#     _description = 'Payslip Worked Days'
#     _order = 'payslip_id, sequence'
#
#     name = fields.Char(string='Description', required=True)
#     payslip_id = fields.Many2one('hr.payslip', string='Pay Slip', required=True, ondelete='cascade', index=True)
#     sequence = fields.Integer(required=True, index=True, default=10)
#     code = fields.Char(required=True, help="The code that can be used in the salary rules")
#     number_of_days = fields.Float(string='Number of Days')
#     number_of_hours = fields.Float(string='Number of Hours')
#     # MIGRATION: Contract to Version
#     version_id = fields.Many2one('hr.version', string='Version/Contract', required=True,
#                                  help="The version for which applied this input")
#
#
# class HrPayslipInput(models.Model):
#     _name = 'hr.payslip.input'
#     _description = 'Payslip Input'
#     _order = 'payslip_id, sequence'
#
#     name = fields.Char(string='Description', required=True)
#     payslip_id = fields.Many2one('hr.payslip', string='Pay Slip', required=True, ondelete='cascade', index=True)
#     sequence = fields.Integer(required=True, index=True, default=10)
#     code = fields.Char(required=True, help="The code that can be used in the salary rules")
#     amount = fields.Float(help="Amount used in computation")
#     # MIGRATION: Contract to Version
#     version_id = fields.Many2one('hr.version', string='Version/Contract', required=True,
#                                  help="The version for which applied this input")
#
#
# class HrPayslipRun(models.Model):
#     _name = 'hr.payslip.run'
#     _description = 'Payslip Batches'
#
#     name = fields.Char(required=True)
#     slip_ids = fields.One2many('hr.payslip', 'payslip_run_id', string='Payslips')
#     state = fields.Selection([
#         ('draft', 'Draft'),
#         ('done', 'Done'),
#         ('close', 'Close'),
#     ], string='Status', index=True, readonly=True, copy=False, default='draft')
#     date_start = fields.Date(
#         string='Date From', required=True,
#         default=lambda self: fields.Date.to_string(date.today().replace(day=1))
#     )
#     date_end = fields.Date(
#         string='Date To', required=True,
#         default=lambda self: fields.Date.to_string((datetime.now() + relativedelta(months=+1, day=1, days=-1)).date())
#     )
#     credit_note = fields.Boolean(
#         string='Credit Note',
#         help="If its checked, indicates that all payslips generated from here are refund payslips."
#     )
#
#     def draft_payslip_run(self):
#         return self.write({'state': 'draft'})
#
#     def close_payslip_run(self):
#         return self.write({'state': 'close'})
#
#     def done_payslip_run(self):
#         for line in self.slip_ids:
#             line.action_payslip_done()
#         return self.write({'state': 'done'})
#
#     def unlink(self):
#         for rec in self:
#             if rec.state == 'done':
#                 raise ValidationError(_('You Cannot Delete Done Payslips Batches'))
#         return super(HrPayslipRun, self).unlink()




# import babel
# from datetime import date, datetime, time
# from dateutil.relativedelta import relativedelta
# from pytz import timezone
# from odoo import api, fields, models, tools, _
# from odoo.exceptions import UserError, ValidationError


# class HrPayslip(models.Model):
#     _name = 'hr.payslip'
#     _description = 'Pay Slip'
#     _inherit = ['mail.thread', 'mail.activity.mixin']
#     _order = 'id desc'
#
#     struct_id = fields.Many2one('hr.payroll.structure', string='Structure',
#         help='Defines the rules that have to be applied to this payslip, accordingly '
#              'to the contract chosen. If you let empty the field contract, this field isn\'t '
#              'mandatory anymore and thus the rules applied will be all the rules set on the '
#              'structure of all contracts of the employee valid for the chosen period')
#     name = fields.Char(string='Payslip Name')
#     number = fields.Char(string='Reference', copy=False)
#     employee_id = fields.Many2one('hr.employee', string='Employee', required=True)
#     date_from = fields.Date(string='Date From', required=True,
#         default=lambda self: fields.Date.to_string(date.today().replace(day=1)))
#     date_to = fields.Date(string='Date To', required=True,
#         default=lambda self: fields.Date.to_string((datetime.now() + relativedelta(months=+1, day=1, days=-1)).date()))
#     # this is chaos: 4 states are defined, 3 are used ('verify' isn't) and 5 exist ('confirm' seems to have existed)
#     state = fields.Selection([
#         ('draft', 'Draft'),
#         ('verify', 'Waiting'),
#         ('done', 'Done'),
#         ('cancel', 'Rejected'),
#     ], string='Status', index=True, readonly=True, copy=False, default='draft',
#         help="""* When the payslip is created the status is \'Draft\'
#                 \n* If the payslip is under verification, the status is \'Waiting\'.
#                 \n* If the payslip is confirmed then status is set to \'Done\'.
#                 \n* When user cancel payslip the status is \'Rejected\'.""")
#     line_ids = fields.One2many('hr.payslip.line', 'slip_id', string='Payslip Lines')
#     company_id = fields.Many2one(
#         'res.company', string='Company', copy=False,
#         default=lambda self: self.env.company
#     )
#     worked_days_line_ids = fields.One2many(
#         'hr.payslip.worked_days', 'payslip_id',
#         string='Payslip Worked Days', copy=True
#     )
#     input_line_ids = fields.One2many(
#         'hr.payslip.input', 'payslip_id',
#         string='Payslip Inputs', copy=True
#     )
#     paid = fields.Boolean(string='Made Payment Order ? ', copy=False)
#     note = fields.Text(string='Internal Note')
#     # contract_id = fields.Many2one('hr.contract', string='Contract')
#     details_by_salary_rule_category = fields.One2many('hr.payslip.line',
#         compute='_compute_details_by_salary_rule_category', string='Details by Salary Rule Category')
#     credit_note = fields.Boolean(string='Credit Note',
#         help="Indicates this payslip has a refund of another")
#     payslip_run_id = fields.Many2one('hr.payslip.run', string='Payslip Batches', copy=False)
#     payslip_count = fields.Integer(compute='_compute_payslip_count', string="Payslip Computation Details")
#
#     def _compute_details_by_salary_rule_category(self):
#         for payslip in self:
#             payslip.details_by_salary_rule_category = payslip.mapped('line_ids').filtered(lambda line: line.category_id)
#
#     def _compute_payslip_count(self):
#         for payslip in self:
#             payslip.payslip_count = len(payslip.line_ids)
#
#     @api.constrains('date_from', 'date_to')
#     def _check_dates(self):
#         if any(self.filtered(lambda payslip: payslip.date_from > payslip.date_to)):
#             raise ValidationError(_("Payslip 'Date From' must be earlier 'Date To'."))
#
#     def action_payslip_draft(self):
#         return self.write({'state': 'draft'})
#
#     def action_payslip_done(self):
#         self.compute_sheet()
#         return self.write({'state': 'done'})
#
#     def action_payslip_cancel(self):
#         # if self.filtered(lambda slip: slip.state == 'done'):
#         #     raise UserError(_("Cannot cancel a payslip that is done."))
#         return self.write({'state': 'cancel'})
#
#     def refund_sheet(self):
#         for payslip in self:
#             copied_payslip = payslip.copy({'credit_note': True, 'name': _('Refund: ') + payslip.name})
#             copied_payslip.compute_sheet()
#             copied_payslip.action_payslip_done()
#         form_view_ref = self.env.ref('om_bunna_hr_payroll.view_hr_payslip_form', False)
#         list_view_ref = self.env.ref('om_bunna_hr_payroll.view_hr_payslip_tree', False)
#         return {
#             'name': (_("Refund Payslip")),
#             'view_mode': 'list, form',
#             'view_id': False,
#             'view_type': 'form',
#             'res_model': 'hr.payslip',
#             'type': 'ir.actions.act_window',
#             'target': 'current',
#             'domain': "[('id', 'in', %s)]" % copied_payslip.ids,
#             'views': [(list_view_ref and list_view_ref.id or False, 'list'), (form_view_ref and form_view_ref.id or False, 'form')],
#             'context': {}
#         }
#
#     def action_send_email(self):
#         self.ensure_one()
#         ir_model_data = self.env['ir.model.data']
#         try:
#             template_id = self.env.ref('bunna_hr_payroll.mail_template_payslip').id
#         except ValueError:
#             template_id = False
#         try:
#             compose_form_id = ir_model_data._xmlid_lookup('mail.email_compose_message_wizard_form')[1]
#
#         except ValueError:
#             compose_form_id = False
#         ctx = {
#             'default_model': 'hr.payslip',
#             'default_res_ids': self.ids,
#             'default_use_template': bool(template_id),
#             'default_template_id': template_id,
#             'default_composition_mode': 'comment',
#         }
#         return {
#             'name': _('Compose Email'),
#             'type': 'ir.actions.act_window',
#             'view_mode': 'form',
#             'res_model': 'mail.compose.message',
#             'views': [(compose_form_id, 'form')],
#             'view_id': compose_form_id,
#             'target': 'new',
#             'context': ctx,
#         }
#
#     def check_done(self):
#         return True
#
#     def unlink(self):
#         if any(self.filtered(lambda payslip: payslip.state not in ('draft', 'cancel'))):
#             raise UserError(_('You cannot delete a payslip which is not draft or cancelled!'))
#         return super(HrPayslip, self).unlink()
#
#     # TODO move this function into hr_contract module, on hr.employee object
#     @api.model
#     def get_contract(self, employee, date_from, date_to):
#         """
#         @param employee: recordset of employee
#         @param date_from: date field
#         @param date_to: date field
#         @return: returns the ids of all the contracts for the given employee that need to be considered for the given dates
#         """
#         # a contract is valid if it ends between the given dates
#         clause_1 = ['&', ('date_end', '<=', date_to), ('date_end', '>=', date_from)]
#         # OR if it starts between the given dates
#         clause_2 = ['&', ('date_start', '<=', date_to), ('date_start', '>=', date_from)]
#         # OR if it starts before the date_from and finish after the date_end (or never finish)
#         clause_3 = ['&', ('date_start', '<=', date_from), '|', ('date_end', '=', False), ('date_end', '>=', date_to)]
#         clause_final = [('employee_id', '=', employee.id), ('state', '=', 'open'), '|', '|'] + clause_1 + clause_2 + clause_3
#         return self.env['hr.contract'].search(clause_final).ids
#
#     def compute_sheet(self):
#         for payslip in self:
#             number = payslip.number or self.env['ir.sequence'].next_by_code('salary.slip')
#             # delete old payslip lines
#             payslip.line_ids.unlink()
#             # set the list of contract for which the rules have to be applied
#             # if we don't give the contract, then the rules to apply should be for all current contracts of the employee
#             contract_ids = payslip.contract_id.ids or \
#                 self.get_contract(payslip.employee_id, payslip.date_from, payslip.date_to)
#             if not contract_ids:
#                 raise ValidationError(_("No running contract found for the employee: %s or no contract in the given period" % payslip.employee_id.name))
#             lines = [(0, 0, line) for line in self._get_payslip_lines(contract_ids, payslip.id)]
#             payslip.write({'line_ids': lines, 'number': number})
#         return True
#
#     @api.model
#     def get_worked_day_lines(self, contracts, date_from, date_to):
#         """
#         @param contract: Browse record of contracts
#         @return: returns a list of dict containing the input that should be applied for the given contract between date_from and date_to
#         """
#         res = []
#         # fill only if the contract as a working schedule linked
#         for contract in contracts.filtered(lambda contract: contract.resource_calendar_id):
#             day_from = datetime.combine(fields.Date.from_string(date_from), time.min)
#             day_to = datetime.combine(fields.Date.from_string(date_to), time.max)
#
#             # compute leave days
#             leaves = {}
#             calendar = contract.resource_calendar_id
#             tz = timezone(calendar.tz)
#             day_leave_intervals = contract.employee_id.list_leaves(day_from, day_to, calendar=contract.resource_calendar_id)
#             for day, hours, leave in day_leave_intervals:
#                 holiday = leave.holiday_id
#                 current_leave_struct = leaves.setdefault(holiday.holiday_status_id, {
#                     'name': holiday.holiday_status_id.name or _('Global Leaves'),
#                     'sequence': 5,
#                     'code': holiday.holiday_status_id.code or 'GLOBAL',
#                     'number_of_days': 0.0,
#                     'number_of_hours': 0.0,
#                     'contract_id': contract.id,
#                 })
#                 current_leave_struct['number_of_hours'] -= hours
#                 work_hours = calendar.get_work_hours_count(
#                     tz.localize(datetime.combine(day, time.min)),
#                     tz.localize(datetime.combine(day, time.max)),
#                     compute_leaves=False,
#                 )
#                 if work_hours:
#                     current_leave_struct['number_of_days'] -= hours / work_hours
#
#             # compute worked days
#             work_data = contract.employee_id._get_work_days_data(
#                 day_from,
#                 day_to,
#                 calendar=contract.resource_calendar_id,
#                 compute_leaves=False,
#             )
#             attendances = {
#                 'name': _("Normal Working Days paid at 100%"),
#                 'sequence': 1,
#                 'code': 'WORK100',
#                 'number_of_days': work_data['days'],
#                 'number_of_hours': work_data['hours'],
#                 'contract_id': contract.id,
#             }
#
#             res.append(attendances)
#             res.extend(leaves.values())
#         return res
#
#     @api.model
#     def get_inputs(self, contracts, date_from, date_to):
#         res = []
#
#         structure_ids = contracts.get_all_structures()
#         rule_ids = self.env['hr.payroll.structure'].browse(structure_ids).get_all_rules()
#         sorted_rule_ids = [id for id, sequence in sorted(rule_ids, key=lambda x:x[1])]
#         inputs = self.env['hr.salary.rule'].browse(sorted_rule_ids).mapped('input_ids')
#
#         for contract in contracts:
#             for input in inputs:
#                 input_data = {
#                     'name': input.name,
#                     'code': input.code,
#                     'contract_id': contract.id,
#                 }
#                 res += [input_data]
#         return res
#
#     @api.model
#     def _get_payslip_lines(self, contract_ids, payslip_id):
#         def _sum_salary_rule_category(localdict, category, amount):
#             if category.parent_id:
#                 localdict = _sum_salary_rule_category(localdict, category.parent_id, amount)
#             localdict['categories'].dict[category.code] = category.code in localdict['categories'].dict and localdict['categories'].dict[category.code] + amount or amount
#             return localdict
#
#         class BrowsableObject(object):
#             def __init__(self, employee_id, dict, env):
#                 self.employee_id = employee_id
#                 self.dict = dict
#                 self.env = env
#
#             def __getattr__(self, attr):
#                 return attr in self.dict and self.dict.__getitem__(attr) or 0.0
#
#         class InputLine(BrowsableObject):
#             """a class that will be used into the python code, mainly for usability purposes"""
#             def sum(self, code, from_date, to_date=None):
#                 if to_date is None:
#                     to_date = fields.Date.today()
#                 self.env.cr.execute("""
#                     SELECT sum(amount) as sum
#                     FROM hr_payslip as hp, hr_payslip_input as pi
#                     WHERE hp.employee_id = %s AND hp.state = 'done'
#                     AND hp.date_from >= %s AND hp.date_to <= %s AND hp.id = pi.payslip_id AND pi.code = %s""",
#                     (self.employee_id, from_date, to_date, code))
#                 return self.env.cr.fetchone()[0] or 0.0
#
#         class WorkedDays(BrowsableObject):
#             """a class that will be used into the python code, mainly for usability purposes"""
#             def _sum(self, code, from_date, to_date=None):
#                 if to_date is None:
#                     to_date = fields.Date.today()
#                 self.env.cr.execute("""
#                     SELECT sum(number_of_days) as number_of_days, sum(number_of_hours) as number_of_hours
#                     FROM hr_payslip as hp, hr_payslip_worked_days as pi
#                     WHERE hp.employee_id = %s AND hp.state = 'done'
#                     AND hp.date_from >= %s AND hp.date_to <= %s AND hp.id = pi.payslip_id AND pi.code = %s""",
#                     (self.employee_id, from_date, to_date, code))
#                 return self.env.cr.fetchone()
#
#             def sum(self, code, from_date, to_date=None):
#                 res = self._sum(code, from_date, to_date)
#                 return res and res[0] or 0.0
#
#             def sum_hours(self, code, from_date, to_date=None):
#                 res = self._sum(code, from_date, to_date)
#                 return res and res[1] or 0.0
#
#         class Payslips(BrowsableObject):
#             """a class that will be used into the python code, mainly for usability purposes"""
#
#             def sum(self, code, from_date, to_date=None):
#                 if to_date is None:
#                     to_date = fields.Date.today()
#                 self.env.cr.execute("""SELECT sum(case when hp.credit_note = False then (COALESCE(pl.amount, 0.0)) else (-COALESCE(pl.amount, 0.0)) end)
#                             FROM hr_payslip as hp, hr_payslip_line as pl
#                             WHERE hp.employee_id = %s AND hp.state = 'done'
#                             AND hp.date_from >= %s AND hp.date_to <= %s AND hp.id = pl.slip_id AND pl.code = %s""",
#                             (self.employee_id, from_date, to_date, code))
#                 res = self.env.cr.fetchone()
#                 return res and res[0] or 0.0
#
#         #we keep a dict with the result because a value can be overwritten by another rule with the same code
#         result_dict = {}
#         rules_dict = {}
#         worked_days_dict = {}
#         inputs_dict = {}
#         blacklist = []
#         payslip = self.env['hr.payslip'].browse(payslip_id)
#         for worked_days_line in payslip.worked_days_line_ids:
#             worked_days_dict[worked_days_line.code] = worked_days_line
#         for input_line in payslip.input_line_ids:
#             inputs_dict[input_line.code] = input_line
#
#         categories = BrowsableObject(payslip.employee_id.id, {}, self.env)
#         inputs = InputLine(payslip.employee_id.id, inputs_dict, self.env)
#         worked_days = WorkedDays(payslip.employee_id.id, worked_days_dict, self.env)
#         payslips = Payslips(payslip.employee_id.id, payslip, self.env)
#         rules = BrowsableObject(payslip.employee_id.id, rules_dict, self.env)
#
#         baselocaldict = {'categories': categories, 'rules': rules, 'payslip': payslips, 'worked_days': worked_days, 'inputs': inputs}
#         #get the ids of the structures on the contracts and their parent id as well
#         contracts = self.env['hr.contract'].browse(contract_ids)
#         if len(contracts) == 1 and payslip.struct_id:
#             structure_ids = list(set(payslip.struct_id._get_parent_structure().ids))
#         else:
#             structure_ids = contracts.get_all_structures()
#         #get the rules of the structure and thier children
#         rule_ids = self.env['hr.payroll.structure'].browse(structure_ids).get_all_rules()
#         #run the rules by sequence
#         sorted_rule_ids = [id for id, sequence in sorted(rule_ids, key=lambda x:x[1])]
#         sorted_rules = self.env['hr.salary.rule'].browse(sorted_rule_ids)
#
#         for contract in contracts:
#             employee = contract.employee_id
#             localdict = dict(baselocaldict, employee=employee, contract=contract)
#             for rule in sorted_rules:
#                 key = rule.code + '-' + str(contract.id)
#                 localdict['result'] = None
#                 localdict['result_qty'] = 1.0
#                 localdict['result_rate'] = 100
#                 #check if the rule can be applied
#                 if rule._satisfy_condition(localdict) and rule.id not in blacklist:
#                     #compute the amount of the rule
#                     amount, qty, rate = rule._compute_rule(localdict)
#                     #check if there is already a rule computed with that code
#                     previous_amount = rule.code in localdict and localdict[rule.code] or 0.0
#                     #set/overwrite the amount computed for this rule in the localdict
#                     tot_rule = contract.company_id.currency_id.round(amount * qty * rate / 100.0)
#                     localdict[rule.code] = tot_rule
#                     rules_dict[rule.code] = rule
#                     #sum the amount for its salary category
#                     localdict = _sum_salary_rule_category(localdict, rule.category_id, tot_rule - previous_amount)
#                     #create/overwrite the rule in the temporary results
#                     result_dict[key] = {
#                         'salary_rule_id': rule.id,
#                         'contract_id': contract.id,
#                         'name': rule.name,
#                         'code': rule.code,
#                         'category_id': rule.category_id.id,
#                         'sequence': rule.sequence,
#                         'appears_on_payslip': rule.appears_on_payslip,
#                         'condition_select': rule.condition_select,
#                         'condition_python': rule.condition_python,
#                         'condition_range': rule.condition_range,
#                         'condition_range_min': rule.condition_range_min,
#                         'condition_range_max': rule.condition_range_max,
#                         'amount_select': rule.amount_select,
#                         'amount_fix': rule.amount_fix,
#                         'amount_python_compute': rule.amount_python_compute,
#                         'amount_percentage': rule.amount_percentage,
#                         'amount_percentage_base': rule.amount_percentage_base,
#                         'register_id': rule.register_id.id,
#                         'amount': amount,
#                         'employee_id': contract.employee_id.id,
#                         'quantity': qty,
#                         'rate': rate,
#                     }
#                 else:
#                     #blacklist this rule and its children
#                     blacklist += [id for id, seq in rule._recursive_search_of_rules()]
#
#         return list(result_dict.values())
#
#     # YTI TODO To rename. This method is not really an onchange, as it is not in any view
#     # employee_id and contract_id could be browse records
#     def onchange_employee_id(self, date_from, date_to, employee_id=False, contract_id=False):
#         #defaults
#         res = {
#             'value': {
#                 'line_ids': [],
#                 #delete old input lines
#                 'input_line_ids': [(2, x,) for x in self.input_line_ids.ids],
#                 #delete old worked days lines
#                 'worked_days_line_ids': [(2, x,) for x in self.worked_days_line_ids.ids],
#                 #'details_by_salary_head':[], TODO put me back
#                 'name': '',
#                 'contract_id': False,
#                 'struct_id': False,
#             }
#         }
#         if (not employee_id) or (not date_from) or (not date_to):
#             return res
#         ttyme = datetime.combine(fields.Date.from_string(date_from), time.min)
#         employee = self.env['hr.employee'].browse(employee_id)
#         locale = self.env.context.get('lang') or 'en_US'
#         res['value'].update({
#             'name': _('Salary Slip of %s for %s') % (employee.name, tools.ustr(babel.dates.format_date(date=ttyme, format='MMMM-y', locale=locale))),
#             'company_id': employee.company_id.id,
#         })
#
#         if not self.env.context.get('contract'):
#             #fill with the first contract of the employee
#             contract_ids = self.get_contract(employee, date_from, date_to)
#         else:
#             if contract_id:
#                 #set the list of contract for which the input have to be filled
#                 contract_ids = [contract_id]
#             else:
#                 #if we don't give the contract, then the input to fill should be for all current contracts of the employee
#                 contract_ids = self.get_contract(employee, date_from, date_to)
#
#         if not contract_ids:
#             return res
#         contract = self.env['hr.contract'].browse(contract_ids[0])
#         res['value'].update({
#             'contract_id': contract.id
#         })
#         struct = contract.struct_id
#         if not struct:
#             return res
#         res['value'].update({
#             'struct_id': struct.id,
#         })
#         #computation of the salary input
#         contracts = self.env['hr.contract'].browse(contract_ids)
#         worked_days_line_ids = self.get_worked_day_lines(contracts, date_from, date_to)
#         input_line_ids = self.get_inputs(contracts, date_from, date_to)
#         res['value'].update({
#             'worked_days_line_ids': worked_days_line_ids,
#             'input_line_ids': input_line_ids,
#         })
#         return res
#
#     @api.onchange('employee_id', 'date_from', 'date_to')
#     def onchange_employee(self):
#         self.ensure_one()
#         if (not self.employee_id) or (not self.date_from) or (not self.date_to):
#             return
#         employee = self.employee_id
#         date_from = self.date_from
#         date_to = self.date_to
#         contract_ids = []
#
#         ttyme = datetime.combine(fields.Date.from_string(date_from), time.min)
#         locale = self.env.context.get('lang') or 'en_US'
#         self.name = _('Salary Slip of %s for %s') % (employee.name, tools.ustr(babel.dates.format_date(date=ttyme, format='MMMM-y', locale=locale)))
#         self.company_id = employee.company_id
#
#         if not self.env.context.get('contract') or not self.contract_id:
#             contract_ids = self.get_contract(employee, date_from, date_to)
#             if not contract_ids:
#                 return
#             self.contract_id = self.env['hr.contract'].browse(contract_ids[0])
#
#         if not self.contract_id.struct_id:
#             return
#         self.struct_id = self.contract_id.struct_id
#
#         #computation of the salary input
#         contracts = self.env['hr.contract'].browse(contract_ids)
#         if contracts:
#             worked_days_line_ids = self.get_worked_day_lines(contracts, date_from, date_to)
#             worked_days_lines = self.worked_days_line_ids.browse([])
#             for r in worked_days_line_ids:
#                 worked_days_lines += worked_days_lines.new(r)
#             self.worked_days_line_ids = worked_days_lines
#
#             input_line_ids = self.get_inputs(contracts, date_from, date_to)
#             input_lines = self.input_line_ids.browse([])
#             for r in input_line_ids:
#                 input_lines += input_lines.new(r)
#             self.input_line_ids = input_lines
#             return
#
#     @api.onchange('contract_id')
#     def onchange_contract(self):
#         if not self.contract_id:
#             self.struct_id = False
#         self.with_context(contract=True).onchange_employee()
#         return
#
#     def get_salary_line_total(self, code):
#         self.ensure_one()
#         line = self.line_ids.filtered(lambda line: line.code == code)
#         if line:
#             return line[0].total
#         else:
#             return 0.0


# class HrPayslipLine(models.Model):
#     _name = 'hr.payslip.line'
#     _inherit = 'hr.salary.rule'
#     _description = 'Payslip Line'
#     _order = 'contract_id, sequence'
#
#     slip_id = fields.Many2one('hr.payslip', string='Pay Slip', required=True, ondelete='cascade')
#     salary_rule_id = fields.Many2one('hr.salary.rule', string='Rule', required=True)
#     employee_id = fields.Many2one('hr.employee', string='Employee', required=True)
#     contract_id = fields.Many2one('hr.contract', string='Contract', required=True, index=True)
#     rate = fields.Float(string='Rate (%)', default=100.0)
#     amount = fields.Float()
#     quantity = fields.Float(default=1.0)
#     total = fields.Float(compute='_compute_total', string='Total')
#
#     @api.depends('quantity', 'amount', 'rate')
#     def _compute_total(self):
#         for line in self:
#             line.total = float(line.quantity) * line.amount * line.rate / 100
#
#     @api.model_create_multi
#     def create(self, vals_list):
#         for values in vals_list:
#             if 'employee_id' not in values or 'contract_id' not in values:
#                 payslip = self.env['hr.payslip'].browse(values.get('slip_id'))
#                 values['employee_id'] = values.get('employee_id') or payslip.employee_id.id
#                 values['contract_id'] = values.get('contract_id') or payslip.contract_id and payslip.contract_id.id
#                 if not values['contract_id']:
#                     raise UserError(_('You must set a contract to create a payslip line.'))
#         return super(HrPayslipLine, self).create(vals_list)


# class HrPayslipWorkedDays(models.Model):
#     _name = 'hr.payslip.worked_days'
#     _description = 'Payslip Worked Days'
#     _order = 'payslip_id, sequence'
#
#     name = fields.Char(string='Description', required=True)
#     payslip_id = fields.Many2one('hr.payslip', string='Pay Slip', required=True, ondelete='cascade', index=True)
#     sequence = fields.Integer(required=True, index=True, default=10)
#     code = fields.Char(required=True, help="The code that can be used in the salary rules")
#     number_of_days = fields.Float(string='Number of Days')
#     number_of_hours = fields.Float(string='Number of Hours')
#     contract_id = fields.Many2one('hr.contract', string='Contract', required=True,
#         help="The contract for which applied this input")


# class HrPayslipInput(models.Model):
#     _name = 'hr.payslip.input'
#     _description = 'Payslip Input'
#     _order = 'payslip_id, sequence'
#
#     name = fields.Char(string='Description', required=True)
#     payslip_id = fields.Many2one('hr.payslip', string='Pay Slip', required=True, ondelete='cascade', index=True)
#     sequence = fields.Integer(required=True, index=True, default=10)
#     code = fields.Char(required=True, help="The code that can be used in the salary rules")
#     amount = fields.Float(help="It is used in computation. For e.g. A rule for sales having "
#                                "1% commission of basic salary for per product can defined in expression "
#                                "like result = inputs.SALEURO.amount * contract.wage*0.01.")
#     contract_id = fields.Many2one('hr.contract', string='Contract', required=True,
#         help="The contract for which applied this input")


# class HrPayslipRun(models.Model):
#     _name = 'hr.payslip.run'
#     _description = 'Payslip Batches'
#
#     name = fields.Char(required=True)
#     slip_ids = fields.One2many('hr.payslip', 'payslip_run_id', string='Payslips')
#     state = fields.Selection([
#         ('draft', 'Draft'),
#         ('done', 'Done'),
#         ('close', 'Close'),
#     ], string='Status', index=True, readonly=True, copy=False, default='draft')
#     date_start = fields.Date(
#         string='Date From', required=True,
#         default=lambda self: fields.Date.to_string(date.today().replace(day=1))
#     )
#     date_end = fields.Date(
#         string='Date To', required=True,
#         default=lambda self: fields.Date.to_string((datetime.now() + relativedelta(months=+1, day=1, days=-1)).date())
#     )
#     credit_note = fields.Boolean(
#         string='Credit Note',
#         help="If its checked, indicates that all payslips generated from here are refund payslips."
#     )
#
#     def draft_payslip_run(self):
#         return self.write({'state': 'draft'})
#
#     def close_payslip_run(self):
#         return self.write({'state': 'close'})
#
#     def done_payslip_run(self):
#         for line in self.slip_ids:
#             line.action_payslip_done()
#         return self.write({'state': 'done'})
#
#     def unlink(self):
#         for rec in self:
#             if rec.state == 'done':
#                 raise ValidationError(_('You Cannot Delete Done Payslips Batches'))
#         return super(HrPayslipRun, self).unlink()
