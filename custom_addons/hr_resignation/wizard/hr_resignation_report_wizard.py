# -*- coding: utf-8 -*-
import io
import base64
import calendar
from datetime import date, datetime, timedelta
import xlsxwriter

from odoo import models, fields, api, _
from odoo.exceptions import UserError
from odoo.addons.hr_employee_custom.models.hr_career_excel_export import (
    insert_centered_logo,
    setup_workbook_styles,
)


class HrResignationReportWizard(models.TransientModel):
    _name = 'hr.resignation.report.wizard'
    _description = 'Resignation Report Wizard'

    def _default_year(self):
        return str(fields.Date.today().year)

    def _default_month(self):
        return str(fields.Date.today().month)

    def _default_date_from(self):
        today = fields.Date.today()
        return date(today.year, today.month, 1)

    def _default_date_to(self):
        today = fields.Date.today()
        days_in_month = calendar.monthrange(today.year, today.month)[1]
        return date(today.year, today.month, days_in_month)

    filter_type = fields.Selection([
        ('monthly', 'Monthly'),
        ('weekly', 'Weekly'),
        ('annually', 'Annually'),
        ('custom', 'Custom Range'),
    ], string='Period Filter', default='monthly', required=True)

    year = fields.Selection([
        (str(y), str(y)) for y in range(2020, 2036)
    ], string='Year', default=_default_year)

    month = fields.Selection([
        ('1', 'January'),
        ('2', 'February'),
        ('3', 'March'),
        ('4', 'April'),
        ('5', 'May'),
        ('6', 'June'),
        ('7', 'July'),
        ('8', 'August'),
        ('9', 'September'),
        ('10', 'October'),
        ('11', 'November'),
        ('12', 'December'),
    ], string='Month', default=_default_month)

    week_date = fields.Date(string='Reference Date for Week', default=fields.Date.today)

    date_filter_field = fields.Selection([
        ('release_date', 'Date of Separation'),
        ('application_date', 'Date of Request'),
    ], string='Filter Date By', default='release_date', required=True)

    date_from = fields.Date(string='Date From', default=_default_date_from, required=True)
    date_to = fields.Date(string='Date To', default=_default_date_to, required=True)

    department_ids = fields.Many2many('hr.department', string='Departments')
    operating_unit_ids = fields.Many2many('operating.unit', string='Operating Units / Branches')
    resignation_type_ids = fields.Many2many('hr.separation.type', string='Separation Types')

    state = fields.Selection([
        ('all', 'All States'),
        ('draft', 'Draft'),
        ('submitted', 'Submitted'),
        ('approved', 'Approved'),
        ('release_date_set', 'Release Date Set'),
        ('handover_completed', 'Handover Completed'),
        ('clearance_in_progress', 'Clearance In Progress'),
        ('cleared', 'Cleared'),
        ('settled', 'Settled'),
        ('completed', 'Completed'),
        ('returned', 'Returned'),
        ('revoked', 'Revoked'),
    ], string='Status Filter', default='completed', required=True)

    @api.onchange('filter_type', 'year', 'month', 'week_date')
    def _onchange_period(self):
        if self.filter_type == 'monthly':
            try:
                y = int(self.year or fields.Date.today().year)
                m = int(self.month or fields.Date.today().month)
                days_in_month = calendar.monthrange(y, m)[1]
                self.date_from = date(y, m, 1)
                self.date_to = date(y, m, days_in_month)
            except Exception:
                pass
        elif self.filter_type == 'annually':
            try:
                y = int(self.year or fields.Date.today().year)
                self.date_from = date(y, 1, 1)
                self.date_to = date(y, 12, 31)
            except Exception:
                pass
        elif self.filter_type == 'weekly':
            ref = self.week_date or fields.Date.today()
            monday = ref - timedelta(days=ref.weekday())
            sunday = monday + timedelta(days=6)
            self.date_from = monday
            self.date_to = sunday

    @api.onchange('date_from', 'date_to')
    def _onchange_date_range(self):
        if self.date_from and self.date_to and self.date_from > self.date_to:
            self.date_to = self.date_from

    def action_generate_excel(self):
        self.ensure_one()

        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise UserError(_("Date From cannot be later than Date To."))

        # Build Domain
        domain = [('deleted_date', '=', False)]
        if self.date_from and self.date_to:
            if self.date_filter_field == 'release_date':
                domain.extend([
                    '|',
                    '&', ('release_date', '>=', self.date_from), ('release_date', '<=', self.date_to),
                    '&', ('expected_last_day', '>=', self.date_from), ('expected_last_day', '<=', self.date_to),
                ])
            else:
                domain.extend([
                    ('application_date', '>=', self.date_from),
                    ('application_date', '<=', self.date_to),
                ])
        elif self.date_from:
            col = 'release_date' if self.date_filter_field == 'release_date' else 'application_date'
            domain.append((col, '>=', self.date_from))
        elif self.date_to:
            col = 'release_date' if self.date_filter_field == 'release_date' else 'application_date'
            domain.append((col, '<=', self.date_to))

        if self.department_ids:
            domain.append(('department_id', 'in', self.department_ids.ids))

        if self.operating_unit_ids:
            domain.append(('operating_unit_id', 'in', self.operating_unit_ids.ids))

        if self.resignation_type_ids:
            domain.append(('resignation_type_id', 'in', self.resignation_type_ids.ids))

        if self.state and self.state != 'all':
            domain.append(('state', '=', self.state))

        records = self.env['hr.resignation'].search(domain, order='release_date asc, application_date asc, id asc')

        if not records:
            raise UserError(_("No resignation records found matching the specified filters."))

        # Generate Excel matching corporate Bunna Bank standard format
        output = io.BytesIO()
        workbook = xlsxwriter.Workbook(output, {'in_memory': True})

        month_names = dict(self._fields['month'].selection)
        if self.filter_type == 'monthly':
            sheet_title = f"{month_names.get(self.month, 'Month')} {self.year}"
            period_meta = f"Period: {month_names.get(self.month, 'Month')} {self.year}"
        elif self.filter_type == 'annually':
            sheet_title = f"Year {self.year}"
            period_meta = f"Period: Year {self.year}"
        elif self.filter_type == 'weekly':
            sheet_title = f"Week {self.date_from}"
            period_meta = f"Period: {self.date_from} to {self.date_to}"
        else:
            sheet_title = "Resignation Report"
            period_meta = f"Period: {self.date_from} to {self.date_to}"

        worksheet = workbook.add_worksheet(sheet_title[:31])
        worksheet.hide_gridlines(0)

        styles = setup_workbook_styles(workbook)

        def _make_extra_fmt(num_fmt, align, bg_color=None):
            props = {
                'font_name': 'Arial',
                'font_size': 9,
                'align': align,
                'valign': 'vcenter',
                'border': 1,
                'border_color': '#D3D3D3',
                'num_format': num_fmt,
            }
            if bg_color:
                props['bg_color'] = bg_color
            return workbook.add_format(props)

        date_fmt = _make_extra_fmt('yyyy-mm-dd', 'center')
        date_fmt_alt = _make_extra_fmt('yyyy-mm-dd', 'center', '#FDFCF7')
        currency_fmt = _make_extra_fmt('_(* #,##0.00_);_(* (#,##0.00);_(* "-"??_);_(@_)', 'right')
        currency_fmt_alt = _make_extra_fmt('_(* #,##0.00_);_(* (#,##0.00);_(* "-"??_);_(@_)', 'right', '#FDFCF7')

        headers = [
            'S.N',
            'ID NO',
            'Name of Employee',
            'Category',
            'Gender',
            'Place of Assignment',
            'Job Title',
            'work unit',
            'Job Grade',
            'Employement Date',
            'Prior Notice',
            'Managerial Position start date',
            'Date of Request',
            'Date of Separation',
            'Current Salary',
            'Resignation Type',
            'Reason for Resignation',
            'Severance Payment',
        ]
        col_widths = [6, 12, 30, 12, 10, 28, 36, 24, 12, 16, 13, 22, 16, 16, 16, 22, 26, 18]
        num_cols = len(headers)
        last_col_idx = num_cols - 1

        # Top spacing for centered Bunna Bank logo
        worksheet.set_row(0, 20)
        worksheet.set_row(1, 20)
        worksheet.set_row(2, 25)
        worksheet.set_row(3, 15)

        # Corporate Header & Metadata Banner
        worksheet.set_row(4, 24)
        worksheet.merge_range(4, 0, 4, last_col_idx, 'BUNNA BANK S.C.', styles['title'])
        worksheet.set_row(5, 20)
        worksheet.merge_range(5, 0, 5, last_col_idx, 'EMPLOYEE RESIGNATION & SEPARATION REPORT', styles['subtitle'])

        now_dt = fields.Datetime.context_timestamp(self, fields.Datetime.now())
        now_str = now_dt.strftime('%Y-%m-%d %H:%M')
        worksheet.set_row(6, 16)
        worksheet.merge_range(
            6, 0, 6, last_col_idx,
            f"Generated On: {now_str}  |  {period_meta}  |  Total Resignations: {len(records)}",
            styles['meta'],
        )

        # Table Header (Row 8 / Excel Row 9)
        header_row = 8
        worksheet.set_row(header_row, 30)
        for col_idx, h_text in enumerate(headers):
            worksheet.write(header_row, col_idx, h_text, styles['th'])

        def _write_date_cell(r_idx, c_idx, d_val, fmt_date, fmt_empty):
            if not d_val:
                worksheet.write(r_idx, c_idx, '', fmt_empty)
                return
            if isinstance(d_val, (date, datetime)):
                worksheet.write_datetime(r_idx, c_idx, d_val, fmt_date)
            else:
                worksheet.write(r_idx, c_idx, str(d_val), fmt_date)

        # Write Data Rows
        for idx, rec in enumerate(records, start=1):
            row_idx = header_row + idx
            is_alt = (idx % 2 == 0)
            c_center = styles['cell_center_alt'] if is_alt else styles['cell_center']
            c_left = styles['cell_left_alt'] if is_alt else styles['cell_left']
            c_date = date_fmt_alt if is_alt else date_fmt
            c_curr = currency_fmt_alt if is_alt else currency_fmt

            worksheet.set_row(row_idx, 20)

            emp = rec.employee_id.sudo() if rec.employee_id else False
            ver = rec.current_version_id.sudo() if rec.current_version_id else False
            emp_name = emp.name if emp else ''
            emp_id_no = (emp.barcode or emp.identification_id or emp.employee_identification or '') if emp else ''
            job_title = (rec.job_id and rec.job_id.name) or (emp and emp.job_title) or (ver and ver.job_title) or ''

            # Job Grade (Roman numerals like XII, IX, VII)
            job_grade = ''
            if emp:
                if emp.grade_id and emp.grade_id.grade_code:
                    job_grade = emp.grade_id.grade_code
                elif emp.job_grade and hasattr(emp.job_grade, 'grade_code') and emp.job_grade.grade_code:
                    job_grade = emp.job_grade.grade_code
            if not job_grade and ver and ver.job_grade:
                if hasattr(ver.job_grade, 'grade_code'):
                    job_grade = ver.job_grade.grade_code or ''

            # Employment Date
            emp_date = rec.joined_date or (emp and (emp.service_hire_date or emp.service_start_date)) or False

            # Prior Notice
            prior_notice = 'Yes' if (rec.notice_period_accepted == 'yes' or rec.notice_period > 0) else 'No'
            if rec.notice_override_date or rec.notice_period_accepted == 'no':
                prior_notice = 'No'

            # Dates
            req_date = rec.application_date or (rec.create_date and rec.create_date.date()) or False
            sep_date = rec.release_date or rec.expected_last_day or False

            # Salary
            salary = rec.basic_salary or (ver and ver.wage) or (emp and emp.contract_id and emp.contract_id.wage) or 0.0

            # Type & Reason
            res_type = rec.resignation_type_id.name if rec.resignation_type_id else 'Resignation'
            reason = rec.reason or (rec.exit_interview_id and rec.exit_interview_id.primary_reason_id and rec.exit_interview_id.primary_reason_id.name) or ''

            raw_cat = (
                (rec.job_id and getattr(rec.job_id, 'employee_category', False))
                or (emp and getattr(emp, 'job_position', False) and getattr(emp.job_position, 'employee_category', False))
                or (emp and emp.job_id and getattr(emp.job_id, 'employee_category', False))
                or (emp and getattr(emp, 'employee_category', False))
                or ''
            )
            category = (getattr(raw_cat, 'name', False) or getattr(raw_cat, 'category_name', False) or raw_cat or '') if raw_cat else ''
            gender = (emp.gender.capitalize() if emp and emp.gender else '')
            place_of_assignment = (rec.department_id and rec.department_id.name) or (emp and emp.department_id and emp.department_id.name) or ''
            work_unit = (emp and emp.work_location_id and emp.work_location_id.name) or place_of_assignment
            mgr_start_date = False
            if emp and getattr(emp, 'job_history_ids', False):
                mgr_histories = emp.job_history_ids.sudo().filtered(
                    lambda h: h.job_id and str(getattr(h.job_id, 'employee_category', '') or '').strip().lower() == 'managerial'
                    and getattr(h, 'job_history_start_date', False)
                ).sorted(lambda h: h.job_history_start_date)
                if mgr_histories:
                    mgr_start_date = mgr_histories[0].job_history_start_date
            if not mgr_start_date and str(category or '').strip().lower() == 'managerial':
                mgr_start_date = (ver and (getattr(ver, 'date_start', False) or getattr(ver, 'contract_date_start', False))) or emp_date
            severance_pay = rec.settlement_id.net_severance_amount if getattr(rec, 'settlement_id', False) else 0.0

            worksheet.write(row_idx, 0, idx, c_center)
            worksheet.write(row_idx, 1, emp_id_no, c_center)
            worksheet.write(row_idx, 2, emp_name, c_left)
            worksheet.write(row_idx, 3, category, c_center)
            worksheet.write(row_idx, 4, gender, c_center)
            worksheet.write(row_idx, 5, place_of_assignment, c_left)
            worksheet.write(row_idx, 6, job_title, c_left)
            worksheet.write(row_idx, 7, work_unit, c_left)
            worksheet.write(row_idx, 8, job_grade, c_center)
            _write_date_cell(row_idx, 9, emp_date, c_date, c_center)
            worksheet.write(row_idx, 10, prior_notice, c_center)
            _write_date_cell(row_idx, 11, mgr_start_date, c_date, c_center)
            _write_date_cell(row_idx, 12, req_date, c_date, c_center)
            _write_date_cell(row_idx, 13, sep_date, c_date, c_center)
            worksheet.write(row_idx, 14, salary, c_curr)
            worksheet.write(row_idx, 15, res_type, c_left)
            worksheet.write(row_idx, 16, reason, c_left)
            worksheet.write(row_idx, 17, severance_pay, c_curr)

        for col_idx, w in enumerate(col_widths):
            worksheet.set_column(col_idx, col_idx, w)

        insert_centered_logo(worksheet, num_cols, col_widths)
        worksheet.freeze_panes(header_row + 1, 0)

        workbook.close()
        output.seek(0)
        file_data = output.getvalue()

        # Filename
        if self.filter_type == 'monthly':
            filename = f"Resignation_Report_{month_names.get(self.month, 'Month')}_{self.year}.xlsx"
        elif self.filter_type == 'annually':
            filename = f"Resignation_Report_{self.year}.xlsx"
        elif self.filter_type == 'weekly':
            filename = f"Resignation_Report_Week_{self.date_from}_to_{self.date_to}.xlsx"
        else:
            filename = f"Resignation_Report_{self.date_from}_to_{self.date_to}.xlsx"

        attachment = self.env['ir.attachment'].create({
            'name': filename,
            'type': 'binary',
            'datas': base64.b64encode(file_data),
            'res_model': self._name,
            'res_id': self.id,
            'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        })

        return {
            'type': 'ir.actions.act_url',
            'url': f'/web/content/{attachment.id}?download=true',
            'target': 'self',
        }
