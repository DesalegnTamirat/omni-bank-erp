# -*- coding: utf-8 -*-
import base64
import datetime
import io

from odoo import api, fields, models, _
from odoo.exceptions import UserError

try:
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation
except ImportError:
    openpyxl = None


# Exact structure & palette from standardized LMS Training Report & Record template
TEMPLATE_HEADERS = [
    'S.No',
    'Employee ID',
    'Full Name',
    'Gender',
    'Job Title',
    'Work Unit / Department',
    'Place of Assignment (Branch / District / HO)',
    'Target Group',
    'Course Title',
    'Delivery Type',
    'Provider Name (if External)',
    'Joined On',
    'Ongoing',
    'Finished On',
    'Withdrawn On (if left without finishing for more that one month)',
    '% Completed',
    'Attendee Status',
    'Days to Complete',
    'Days Open (so far)',
    'Trainer Cost',
    'Other Cost ( material)',
    'Total Cost',
    'Remark',
]

COLUMN_WIDTHS = {
    'A': 6.0,
    'B': 13.0,
    'C': 26.0,
    'D': 10.0,
    'E': 24.0,
    'F': 24.0,
    'G': 26.0,
    'H': 22.0,
    'I': 36.0,
    'J': 13.0,
    'K': 24.0,
    'L': 13.0,
    'M': 13.0,
    'N': 13.0,
    'O': 16.0,
    'P': 12.0,
    'Q': 14.0,
    'R': 11.0,
    'S': 13.0,
    'T': 14.0,
    'U': 16.0,
    'V': 14.0,
    'W': 30.0,
}

KPI_COLUMNS = [
    ('C', 'Total records', '=COUNTA($C${start}:$C${end})', '0'),
    ('D', 'Finished', '=COUNTIF($Q${start}:$Q${end},"Finished")', '0'),
    ('E', 'Ongoing', '=COUNTIF($Q${start}:$Q${end},"Ongoing")', '0'),
    ('F', 'Joined', '=COUNTIF($Q${start}:$Q${end},"Joined")', '0'),
    ('G', 'Withdrawn', '=COUNTIF($Q${start}:$Q${end},"Withdrawn")', '0'),
    ('H', 'Completion rate', '=IF(C12=0,0,D12/C12)', '0.0%'),
    ('I', 'Total cost (ETB)', '=SUM($V${start}:$V${end})', '#,##0'),
]

GROUP_BANNERS = [
    (1, 8, 'LEARNER PROFILE', 'FF1F3864'),
    (9, 11, 'TRAINING', 'FF2F5597'),
    (12, 19, 'PROGRESS', 'FF1F3864'),
    (20, 22, 'COST (ETB)', 'FF2F5597'),
    (23, 23, 'NOTES', 'FF1F3864'),
]


class LmsTrainingRecordReportWizard(models.TransientModel):
    """
    Standardized LMS Training Report & Record (.xlsx) Exporter.
    Produces live filtered LMS training records in the standardized 23-column
    Bunna Bank Training Record layout with centered Bunna Bank logo and header banner.
    """
    _name = 'lms.training.record.report.wizard'
    _description = 'LMS Training Report & Record (Excel)'

    date_from = fields.Date(string='Joined From')
    date_to = fields.Date(string='Joined To')
    course_ids = fields.Many2many('lms.course', string='Courses')
    department_ids = fields.Many2many('hr.department', string='Departments')
    operating_unit_ids = fields.Many2many('operating.unit', string='Place of Assignment (Branch / OU)')
    delivery_type = fields.Selection([
        ('all', 'All Delivery Types'),
        ('internal', 'Internal'),
        ('external', 'External'),
    ], string='Delivery Type', default='all', required=True)
    state_filter = fields.Selection([
        ('all', 'All Enrollment Statuses'),
        ('enrolled', 'Joined / Not Started'),
        ('in_progress', 'Ongoing / In Progress'),
        ('completed', 'Finished / Completed'),
        ('overdue', 'Overdue'),
        ('disqualified', 'Disqualified'),
    ], string='Status Filter', default='all', required=True)

    def _build_period_string(self):
        if self.date_from and self.date_to:
            return f"Period: {self.date_from} to {self.date_to}"
        if self.date_from:
            return f"Period: From {self.date_from}"
        if self.date_to:
            return f"Period: Up to {self.date_to}"
        return "Period: All Dates"

    def _apply_header_banner(self, ws, company_title, report_title, max_col=23, period_str='', meta_parts=None):
        """Render standardized rows 1-9 corporate header banner (self-contained)."""
        for r in range(1, 6):
            ws.row_dimensions[r].height = 18.0
        ws.row_dimensions[6].height = 24.0
        ws.row_dimensions[7].height = 20.0
        ws.row_dimensions[8].height = 18.0
        ws.row_dimensions[9].height = 18.0

        fill_maroon = PatternFill(start_color='541718', end_color='541718', fill_type='solid')
        fill_sub = PatternFill(start_color='F8F4EC', end_color='F8F4EC', fill_type='solid')
        font_title = Font(name='Calibri', size=14, bold=True, color='FFFFFF')
        font_sub = Font(name='Calibri', size=11, bold=True, color='541718')
        font_meta = Font(name='Calibri', size=9, italic=True, color='475569')
        center = Alignment(horizontal='center', vertical='center')

        ws.merge_cells(start_row=6, start_column=1, end_row=6, end_column=max_col)
        c6 = ws.cell(row=6, column=1, value=company_title)
        c6.font = font_title
        c6.fill = fill_maroon
        c6.alignment = center

        ws.merge_cells(start_row=7, start_column=1, end_row=7, end_column=max_col)
        c7 = ws.cell(row=7, column=1, value=report_title)
        c7.font = font_sub
        c7.fill = fill_sub
        c7.alignment = center

        ws.merge_cells(start_row=8, start_column=1, end_row=8, end_column=max_col)
        c8 = ws.cell(row=8, column=1, value=f"Period: {period_str}" if period_str else "")
        c8.font = font_meta
        c8.alignment = center

        ws.merge_cells(start_row=9, start_column=1, end_row=9, end_column=max_col)
        c9 = ws.cell(row=9, column=1, value=" | ".join(meta_parts or []))
        c9.font = font_meta
        c9.alignment = center

    def _add_centered_logo(self, ws, max_col=23):
        """Attach centered Bunna Bank logo above the header banner when Pillow is available."""
        try:
            from openpyxl.drawing.image import Image as XLImage
            from odoo.tools.misc import file_open
            with file_open('bunna_kms_lms/static/src/img/bunna_bank_official_logo.png', 'rb') as f:
                img = XLImage(io.BytesIO(f.read()))
            img.width = 96
            img.height = 80
            anchor_col = get_column_letter(max(1, max_col // 2))
            ws.add_image(img, f'{anchor_col}1')
        except Exception:
            pass

    def _build_enrollment_domain(self):
        self.ensure_one()
        domain = []
        if self.date_from:
            domain.append(('enrollment_date', '>=', self.date_from))
        if self.date_to:
            domain.append(('enrollment_date', '<=', self.date_to))
        if self.course_ids:
            domain.append(('course_id', 'in', self.course_ids.ids))
        if self.department_ids:
            domain.append(('department_id', 'in', self.department_ids.ids))
        if self.operating_unit_ids:
            domain.append(('operating_unit_id', 'in', self.operating_unit_ids.ids))
        if self.delivery_type and self.delivery_type != 'all':
            domain.append(('course_id.delivery_type', '=', self.delivery_type))
        if self.state_filter and self.state_filter != 'all':
            domain.append(('state', '=', self.state_filter))
        return domain

    @staticmethod
    def _resolve_target_group(course):
        if course.target_group_label:
            return course.target_group_label
        if course.target_audience == 'all':
            return 'All Organization Employees'
        if course.target_department_ids:
            return ', '.join(course.target_department_ids.mapped('name')[:3])
        if course.target_job_ids:
            return ', '.join(course.target_job_ids.mapped('name')[:3])
        if course.target_operating_unit_ids:
            return ', '.join(course.target_operating_unit_ids.mapped('name')[:3])
        if course.target_employee_ids:
            return 'Specific Employees'
        return dict(course._fields['target_audience'].selection).get(course.target_audience, '')

    @staticmethod
    def _resolve_employee_id_code(emp):
        for fname in ('employee_identification', 'identification_id', 'barcode'):
            if fname in emp._fields and emp[fname]:
                return str(emp[fname])
        return str(emp.id) if emp else ''

    @staticmethod
    def _resolve_job_title(emp):
        if 'job_position' in emp._fields and emp.job_position:
            return emp.job_position.name
        if emp.job_id:
            return emp.job_id.name
        return getattr(emp, 'job_title', '') or getattr(emp, 'job_name', '') or ''

    @staticmethod
    def _resolve_place_of_assignment(emp):
        if 'default_operating_unit_id' in emp._fields and emp.default_operating_unit_id:
            return emp.default_operating_unit_id.name
        return getattr(emp, 'location', '') or ''

    def _extract_enrollment_row(self, enr):
        emp = enr.employee_id.sudo()
        course = enr.course_id.sudo()
        gender_map = {'male': 'Male', 'female': 'Female', 'other': 'Other'}
        pct = 100.0 if enr.state == 'completed' else round(enr.progress_percentage or 0.0, 1)
        trainer_cost = float(enr.trainer_cost if enr.trainer_cost else (course.trainer_cost or 0.0))
        other_cost = float(enr.other_cost if enr.other_cost else (course.other_cost or 0.0))
        remark = enr.report_remark or ''
        if not remark and enr.state == 'disqualified':
            remark = 'Disqualified'
        elif not remark and enr.state == 'overdue':
            remark = 'Overdue'
        return {
            'emp_id': self._resolve_employee_id_code(emp),
            'full_name': emp.name or '',
            'gender': gender_map.get(emp.gender, ''),
            'job_title': self._resolve_job_title(emp),
            'department': emp.department_id.name if emp.department_id else '',
            'assignment': self._resolve_place_of_assignment(emp),
            'target_group': self._resolve_target_group(course),
            'course_title': course.name or '',
            'delivery_type': 'External' if course.delivery_type == 'external' else 'Internal',
            'provider_name': (course.provider_name or '') if course.delivery_type == 'external' else (course.provider_name or ''),
            'joined_on': enr.enrollment_date or None,
            'ongoing_on': enr.ongoing_date or None,
            'finished_on': enr.completion_date or None,
            'withdrawn_on': enr.withdrawn_date or None,
            'pct_completed': pct,
            'trainer_cost': trainer_cost,
            'other_cost': other_cost,
            'remark': remark,
        }

    def _build_workbook_bytes(self):
        if openpyxl is None:
            raise UserError(_("The Python 'openpyxl' library is required to generate the Excel Training Report."))
        self.ensure_one()

        enrollments = self.env['lms.enrollment'].sudo().search(
            self._build_enrollment_domain(),
            order='enrollment_date desc, id desc',
        )

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = 'Training Record'

        # Styles matching Report_Template_for_LMS.xlsx
        thin_side = Side(style='thin', color='FFBFBFBF')
        cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

        font_note = Font(name='Arial', size=11, italic=True, color='FF595959')
        font_kpi_hdr = Font(name='Arial', size=9, bold=True, color='FFFFFFFF')
        font_kpi_val = Font(name='Arial', size=13, bold=True, color='FF1F3864')
        font_super = Font(name='Arial', size=10, bold=True, color='FFFFFFFF')
        font_col_hdr = Font(name='Arial', size=10, bold=True, color='FF1F3864')
        font_data = Font(name='Arial', size=10, color='FF000000')

        fill_kpi_hdr = PatternFill(start_color='FF2F5597', end_color='FF2F5597', fill_type='solid')
        fill_kpi_val = PatternFill(start_color='FFDCE6F2', end_color='FFDCE6F2', fill_type='solid')
        fill_col_hdr = PatternFill(start_color='FFDCE6F2', end_color='FFDCE6F2', fill_type='solid')
        fill_formula = PatternFill(start_color='FFF2F2F2', end_color='FFF2F2F2', fill_type='solid')

        align_center = Alignment(horizontal='center', vertical='center', wrap_text=True)
        align_vcenter = Alignment(vertical='center', wrap_text=False)
        align_vcenter_wrap = Alignment(vertical='center', wrap_text=True)

        # Column widths must be set before centered logo placement
        for col_letter, width in COLUMN_WIDTHS.items():
            ws.column_dimensions[col_letter].width = width

        # Rows 1-9: Centered Bunna Bank logo & standardized header banner
        meta_parts = [
            f"Generated on: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            f"Prepared By: {self.env.user.name}",
        ]
        if self.department_ids:
            meta_parts.append(f"Departments: {', '.join(self.department_ids.mapped('name')[:3])}")
        if self.operating_unit_ids:
            meta_parts.append(f"Work Units: {', '.join(self.operating_unit_ids.mapped('name')[:3])}")

        company_title = (self.env.company.name or 'BUNNA BANK S.C.').upper()
        self._apply_header_banner(
            ws,
            company_title,
            'Training Report and Record',
            max_col=23,
            period_str=self._build_period_string(),
            meta_parts=meta_parts,
        )
        self._add_centered_logo(ws, max_col=23)

        # Row bounds shifted cleanly below centered header banner (rows 1-9)
        note_row = 10
        kpi_hdr_row = 11
        kpi_val_row = 12
        spacer_row = 13
        grp_row = 14
        hdr_row = 15
        data_start_row = 16
        record_count = len(enrollments)
        data_end_row = data_start_row + max(record_count, 1) - 1

        # Row 10: Instruction note banner
        ws.row_dimensions[note_row].height = 22.0
        ws.merge_cells(start_row=note_row, start_column=1, end_row=note_row, end_column=23)
        note_text = (
            "Fill the white cells; grey cells are formulas - do not type in them. "
            "When a learner finishes, update the SAME row: % Completed = 100 and Finished On. "
            "If someone leaves, enter Withdrawn On."
        )
        c_note = ws.cell(note_row, 1, note_text)
        c_note.font = font_note
        c_note.alignment = Alignment(vertical='center', wrap_text=True)

        # Rows 11-12: KPI Summary Banner
        ws.row_dimensions[kpi_hdr_row].height = 26.1
        ws.row_dimensions[kpi_val_row].height = 26.1
        for col_letter, label, formula_tpl, num_fmt in KPI_COLUMNS:
            col_idx = openpyxl.utils.column_index_from_string(col_letter)
            hdr_cell = ws.cell(kpi_hdr_row, col_idx, label)
            hdr_cell.font = font_kpi_hdr
            hdr_cell.fill = fill_kpi_hdr
            hdr_cell.alignment = align_center

            val_cell = ws.cell(kpi_val_row, col_idx, formula_tpl.format(start=data_start_row, end=data_end_row))
            val_cell.font = font_kpi_val
            val_cell.fill = fill_kpi_val
            val_cell.alignment = align_center
            val_cell.number_format = num_fmt

        ws.row_dimensions[spacer_row].height = 10.0

        # Row 14: Group Super-Headers
        ws.row_dimensions[grp_row].height = 20.1
        for start_col, end_col, label, color_hex in GROUP_BANNERS:
            if end_col > start_col:
                ws.merge_cells(start_row=grp_row, start_column=start_col, end_row=grp_row, end_column=end_col)
            fill_grp = PatternFill(start_color=color_hex, end_color=color_hex, fill_type='solid')
            for col_i in range(start_col, end_col + 1):
                cell = ws.cell(grp_row, col_i)
                cell.fill = fill_grp
                cell.font = font_super
                cell.alignment = align_center
            ws.cell(grp_row, start_col).value = label

        # Row 15: Column Headers
        ws.row_dimensions[hdr_row].height = 51.95
        for col_idx, h_text in enumerate(TEMPLATE_HEADERS, start=1):
            c = ws.cell(hdr_row, col_idx, h_text)
            c.font = font_col_hdr
            c.fill = fill_col_hdr
            c.alignment = align_center
            c.border = cell_border

        def _populate_data_row(row_num, sno, row_dict=None):
            vals = row_dict or {}

            values_by_col = {
                1: sno,
                2: vals.get('emp_id'),
                3: vals.get('full_name'),
                4: vals.get('gender'),
                5: vals.get('job_title'),
                6: vals.get('department'),
                7: vals.get('assignment'),
                8: vals.get('target_group'),
                9: vals.get('course_title'),
                10: vals.get('delivery_type'),
                11: vals.get('provider_name'),
                12: vals.get('joined_on'),
                13: vals.get('ongoing_on'),
                14: vals.get('finished_on'),
                15: vals.get('withdrawn_on'),
                16: vals.get('pct_completed'),
                17: f'=IF(O{row_num}<>"","Withdrawn",IF(P{row_num}="","",IF(P{row_num}>=100,"Finished",IF(P{row_num}>0,"Ongoing","Joined"))))',
                18: f'=IF(AND(L{row_num}<>"",N{row_num}<>"",Q{row_num}="Finished"),N{row_num}-L{row_num},"")',
                19: f'=IF(AND(L{row_num}<>"",OR(Q{row_num}="Joined",Q{row_num}="Ongoing")),TODAY()-L{row_num},"")',
                20: vals.get('trainer_cost'),
                21: vals.get('other_cost'),
                22: f'=IF(COUNT(T{row_num}:U{row_num})=0,"",SUM(T{row_num}:U{row_num}))',
                23: vals.get('remark'),
            }

            for col_i in range(1, 24):
                cell = ws.cell(row_num, col_i, values_by_col[col_i])
                cell.font = font_data
                cell.border = cell_border
                if col_i in (17, 18, 19, 22):
                    cell.fill = fill_formula

                if col_i in (1, 12, 13, 14, 15, 16, 17, 18, 19):
                    cell.alignment = align_center
                elif col_i in (5, 6, 7, 23):
                    cell.alignment = align_vcenter_wrap
                else:
                    cell.alignment = align_vcenter

                if col_i in (12, 13, 14, 15):
                    cell.number_format = r'dd\-mmm\-yyyy'
                elif col_i == 16:
                    cell.number_format = '0.0'
                elif col_i in (18, 19):
                    cell.number_format = '0'
                elif col_i in (20, 21, 22):
                    cell.number_format = '#,##0.00'

        if enrollments:
            row_cursor = data_start_row
            for idx, enr in enumerate(enrollments, start=1):
                _populate_data_row(row_cursor, idx, self._extract_enrollment_row(enr))
                row_cursor += 1
        else:
            _populate_data_row(data_start_row, '', None)

        # Dropdown validations matching template fields
        dv_gender = DataValidation(type='list', formula1='"Male,Female"', allow_blank=True)
        dv_delivery = DataValidation(type='list', formula1='"Internal,External"', allow_blank=True)
        ws.add_data_validation(dv_gender)
        ws.add_data_validation(dv_delivery)
        dv_gender.add(f'D{data_start_row}:D{data_end_row}')
        dv_delivery.add(f'J{data_start_row}:J{data_end_row}')

        ws.freeze_panes = 'D16'
        ws.auto_filter.ref = f'A{hdr_row}:W{data_end_row}'

        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def action_export_excel(self):
        self.ensure_one()
        raw_bytes = self._build_workbook_bytes()
        filename = f"Training_Report_and_Record_{fields.Date.today().strftime('%Y%m%d')}.xlsx"
        attachment = self.env['ir.attachment'].create({
            'name': filename,
            'type': 'binary',
            'datas': base64.b64encode(raw_bytes),
            'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'res_model': self._name,
            'res_id': self.id,
        })
        return {
            'type': 'ir.actions.client',
            'tag': 'kms_download_and_close_wizard',
            'params': {
                'url': f'/web/content/{attachment.id}?download=true',
            },
        }
