# -*- coding: utf-8 -*-
import base64
import io
import os
import datetime
from odoo import fields, _

try:
    import xlsxwriter
except ImportError:
    xlsxwriter = None


def get_bunna_logo_path():
    """Returns path to the official Bunna Bank header logo."""
    custom_logo = os.path.abspath(os.path.join(
        os.path.dirname(__file__), '..', 'static', 'src', 'img', 'bunna_report_header_logo.png'
    ))
    if os.path.exists(custom_logo):
        return custom_logo
    fallback = os.path.abspath(os.path.join(
        os.path.dirname(__file__), '..', '..', 'competency_management', 'static', 'src', 'img', 'bunna_bank_official_logo.png'
    ))
    return fallback if os.path.exists(fallback) else False


def setup_workbook_styles(workbook):
    """Configures corporate Bunna Bank styling for Excel exports."""
    return {
        'title': workbook.add_format({
            'bold': True, 'font_size': 14, 'font_name': 'Arial',
            'font_color': '#000000', 'align': 'center', 'valign': 'vcenter'
        }),
        'subtitle': workbook.add_format({
            'bold': True, 'font_size': 12, 'font_name': 'Arial',
            'font_color': '#000000', 'align': 'center', 'valign': 'vcenter'
        }),
        'meta': workbook.add_format({
            'font_size': 9, 'font_name': 'Arial', 'italic': True,
            'font_color': '#444444', 'align': 'center', 'valign': 'vcenter'
        }),
        'th': workbook.add_format({
            'bold': True, 'font_name': 'Arial', 'font_size': 10,
            'font_color': '#FFFFFF', 'bg_color': '#6A1A24', 'align': 'center', 'valign': 'vcenter',
            'border': 1, 'border_color': '#555555', 'text_wrap': True
        }),
        'header': workbook.add_format({
            'bold': True, 'font_name': 'Arial', 'font_size': 10,
            'font_color': '#FFFFFF', 'bg_color': '#6A1A24', 'align': 'center', 'valign': 'vcenter',
            'border': 1, 'border_color': '#555555', 'text_wrap': True
        }),
        'cell_left': workbook.add_format({
            'font_name': 'Arial', 'font_size': 9, 'valign': 'vcenter', 'align': 'left',
            'border': 1, 'border_color': '#D3D3D3'
        }),
        'cell_center': workbook.add_format({
            'font_name': 'Arial', 'font_size': 9, 'valign': 'vcenter', 'align': 'center',
            'border': 1, 'border_color': '#D3D3D3'
        }),
        'cell_left_alt': workbook.add_format({
            'font_name': 'Arial', 'font_size': 9, 'valign': 'vcenter', 'align': 'left',
            'border': 1, 'border_color': '#D3D3D3', 'bg_color': '#FDFCF7'
        }),
        'cell_center_alt': workbook.add_format({
            'font_name': 'Arial', 'font_size': 9, 'valign': 'vcenter', 'align': 'center',
            'border': 1, 'border_color': '#D3D3D3', 'bg_color': '#FDFCF7'
        }),
        'kpi_header': workbook.add_format({
            'bold': True, 'font_name': 'Arial', 'font_size': 10,
            'font_color': '#FFFFFF', 'bg_color': '#6A1A24', 'align': 'left', 'valign': 'vcenter',
            'border': 1, 'border_color': '#555555'
        }),
        'kpi_label': workbook.add_format({
            'bold': True, 'font_name': 'Arial', 'font_size': 9,
            'font_color': '#000000', 'bg_color': '#F0F4F1', 'align': 'left', 'valign': 'vcenter',
            'border': 1, 'border_color': '#D3D3D3'
        }),
        'kpi_val': workbook.add_format({
            'bold': True, 'font_name': 'Arial', 'font_size': 9,
            'font_color': '#000000', 'bg_color': '#F0F4F1', 'align': 'center', 'valign': 'vcenter',
            'border': 1, 'border_color': '#D3D3D3', 'num_format': '#,##0'
        }),
    }


def insert_centered_logo(worksheet, num_cols, col_widths):
    """Calculates column coordinates and inserts centered Bunna Bank logo."""
    col_widths_px = [int(w * 7.5 + 5) for w in col_widths]
    total_px = sum(col_widths_px)
    center_px = total_px / 2.0
    img_w, img_h = 180, 70
    logo_left_px = max(0, center_px - (img_w / 2.0))

    cum_px = 0
    anchor_col = 0
    x_offset = 0
    for idx, c_px in enumerate(col_widths_px):
        if cum_px + c_px > logo_left_px:
            anchor_col = idx
            x_offset = int(logo_left_px - cum_px)
            break
        cum_px += c_px

    logo_path = get_bunna_logo_path()
    if logo_path and os.path.exists(logo_path):
        try:
            worksheet.insert_image(0, anchor_col, logo_path, {
                'x_offset': x_offset,
                'y_offset': 5,
                'x_scale': img_w / 228.0,
                'y_scale': img_h / 93.0,
                'positioning': 1,
            })
        except Exception:
            pass


def _domain_has_status_filter(domain):
    """Return True when domain explicitly filters records by a positive 'state' condition."""
    if not domain or not isinstance(domain, (list, tuple)):
        return False
    for token in domain:
        if isinstance(token, (list, tuple)):
            if len(token) == 3 and isinstance(token[0], str) and isinstance(token[1], str):
                if token[0] == 'state' and token[1] in ('=', 'in'):
                    return True
            elif _domain_has_status_filter(token):
                return True
    return False


def _should_include_status_summary(domain=None, include_summary=None):
    """Include 'SUMMARY BY STATUS' only when exporting the unfiltered-by-status ('All') view."""
    if include_summary is False:
        return False
    return not _domain_has_status_filter(domain)


def _write_status_summary_block(worksheet, current_row, styles, kpis, label_col=1, val_col=2, merge_end_col=3):
    """Write the styled 'SUMMARY BY STATUS' KPI block onto an Excel worksheet."""
    current_row += 2
    if merge_end_col > label_col:
        worksheet.merge_range(current_row, label_col, current_row, merge_end_col, "SUMMARY BY STATUS", styles['kpi_header'])
    else:
        worksheet.write(current_row, label_col, "SUMMARY BY STATUS", styles['kpi_header'])
    current_row += 1
    for label, val in kpis:
        worksheet.write(current_row, label_col, label, styles['kpi_label'])
        worksheet.write(current_row, val_col, val, styles['kpi_val'])
        current_row += 1
    return current_row


def export_aspiration_excel_file(env, domain=None, include_summary=None):
    """
    Generates a professionally formatted Excel spreadsheet (.xlsx) for Career Aspirations.
    """
    if domain is None:
        domain = []
    include_status_summary = _should_include_status_summary(domain=domain, include_summary=include_summary)
    records = env['hr.career.aspiration'].search(domain, order='submission_date desc, id desc')

    output = io.BytesIO()
    workbook = xlsxwriter.Workbook(output, {'in_memory': True})
    worksheet = workbook.add_worksheet('Career Aspirations')
    worksheet.hide_gridlines(0)

    styles = setup_workbook_styles(workbook)

    headers = [
        'No.', 'Reference', 'Employee ID', 'Employee Name',
        'Current Department', 'Current Role', 'Current Grade',
        'Target Position (Aspiration)', 'Target Department',
        'Aspiration Track', 'Time Horizon', 'Submission Date',
        'Reviewing Manager', 'Status'
    ]
    num_cols = len(headers)
    last_col_idx = num_cols - 1

    # Top spacing for logo
    worksheet.set_row(0, 20)
    worksheet.set_row(1, 20)
    worksheet.set_row(2, 25)
    worksheet.set_row(3, 15)

    # Header Titles
    worksheet.set_row(4, 24)
    worksheet.merge_range(4, 0, 4, last_col_idx, 'BUNNA BANK S.C.', styles['title'])
    worksheet.set_row(5, 20)
    worksheet.merge_range(5, 0, 5, last_col_idx, 'CAREER MANAGEMENT - CAREER ASPIRATIONS REPORT', styles['subtitle'])

    now_str = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
    worksheet.set_row(6, 16)
    worksheet.merge_range(6, 0, 6, last_col_idx, f"Generated On: {now_str}  |  Total Records: {len(records)}", styles['meta'])

    # Table Header (Row 8)
    header_row = 8
    worksheet.set_row(header_row, 28)
    for c_idx, h_text in enumerate(headers):
        worksheet.write(header_row, c_idx, h_text, styles['th'])

    # Track counts for summary KPI
    status_counts = {
        'draft': 0,
        'submitted': 0,
        'approved': 0,
        'achieved': 0,
        'cancelled': 0,
        'withdrawn': 0,
    }

    current_row = header_row + 1
    col_widths = [6, 15, 14, 25, 25, 22, 14, 25, 25, 20, 18, 16, 22, 16]

    for idx, rec in enumerate(records, 1):
        is_alt = (idx % 2 == 0)
        c_left = styles['cell_left_alt'] if is_alt else styles['cell_left']
        c_center = styles['cell_center_alt'] if is_alt else styles['cell_center']

        emp = rec.employee_id
        emp_id_code = emp.identification_id or getattr(emp, 'barcode', '') or ''
        emp_name = emp.name or ''
        curr_dept = rec.current_department_id.name or (emp.department_id.name if emp.department_id else '')
        curr_role = rec.current_job_id.name or (emp.job_id.name if emp.job_id else '')
        curr_grade = (
            rec.current_grade_id.grade_name
            if rec.current_grade_id and hasattr(rec.current_grade_id, 'grade_name')
            else (rec.current_grade_id.name if rec.current_grade_id else '')
        )
        target_role = rec.target_job_id.name or ''
        target_dept = rec.target_department_id.name or ''
        track = dict(rec._fields['career_interest_type'].selection).get(rec.career_interest_type, '') if rec.career_interest_type else ''
        timeframe = dict(rec._fields['target_timeframe'].selection).get(rec.target_timeframe, '') if rec.target_timeframe else ''
        sub_date = rec.submission_date.strftime('%Y-%m-%d') if rec.submission_date else ''
        manager_name = rec.manager_id.name or (emp.parent_id.name if emp.parent_id else '')
        status_label = dict(rec._fields['state'].selection).get(rec.state, rec.state or '')
        idp_cnt = rec.idp_count or 0

        # Update counter
        if rec.state in status_counts:
            status_counts[rec.state] += 1

        row_vals = [
            (idx, c_center),
            (rec.name or '', c_center),
            (emp_id_code, c_center),
            (emp_name, c_left),
            (curr_dept, c_left),
            (curr_role, c_left),
            (curr_grade, c_center),
            (target_role, c_left),
            (target_dept, c_left),
            (track, c_center),
            (timeframe, c_center),
            (sub_date, c_center),
            (manager_name, c_left),
            (status_label, c_center),
        ]

        worksheet.set_row(current_row, 20)
        for c_idx, (val, fmt) in enumerate(row_vals):
            worksheet.write(current_row, c_idx, val, fmt)

        current_row += 1

    # Insert KPI Summary Block only when printing unfiltered ('All') status view
    if include_status_summary:
        kpis = [
            ("Total Career Aspirations", len(records)),
            ("Draft", status_counts['draft']),
            ("Pending Review / Submitted", status_counts['submitted']),
            ("Approved / Active", status_counts['approved']),
            ("Achieved", status_counts['achieved']),
            ("Cancelled / Withdrawn", status_counts['cancelled'] + status_counts['withdrawn']),
        ]
        current_row = _write_status_summary_block(
            worksheet, current_row, styles, kpis, label_col=1, val_col=2, merge_end_col=3
        )

    # Apply column widths
    for c_idx, w in enumerate(col_widths):
        worksheet.set_column(c_idx, c_idx, w)

    # Insert Logo
    insert_centered_logo(worksheet, num_cols, col_widths)

    worksheet.freeze_panes(header_row + 1, 0)
    workbook.close()
    output.seek(0)
    file_data = output.getvalue()

    filename = f"Career_Aspirations_Report_{fields.Date.today()}.xlsx"
    attachment = env['ir.attachment'].create({
        'name': filename,
        'type': 'binary',
        'datas': base64.b64encode(file_data),
        'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'res_model': 'hr.career.aspiration',
        'res_id': 0,
    })

    return {
        'type': 'ir.actions.act_url',
        'url': f'/web/content/{attachment.id}?download=true',
        'target': 'self',
    }


def export_idp_excel_file(env, domain=None, visible_fields=None, include_summary=None):
    """
    Generates a professionally formatted Excel spreadsheet (.xlsx) for Individual Development Plans (IDP).
    If visible_fields is provided, only columns currently visible/selected by the user are exported.
    """
    if domain is None:
        domain = []
    include_status_summary = _should_include_status_summary(domain=domain, include_summary=include_summary)
    records = env['hr.career.idp'].search(domain, order='start_date desc, id desc')

    output = io.BytesIO()
    workbook = xlsxwriter.Workbook(output, {'in_memory': True})
    worksheet = workbook.add_worksheet('Career Development Plans')
    worksheet.hide_gridlines(0)

    styles = setup_workbook_styles(workbook)

    # Master definition of all possible IDP export columns
    column_definitions = [
        {
            'field': 'no',
            'header': 'No.',
            'width': 6,
            'always_include': True,
            'extract': lambda idx, rec, emp: (idx, 'center')
        },
        {
            'field': 'name',
            'header': 'IDP Reference',
            'width': 16,
            'extract': lambda idx, rec, emp: (rec.name or '', 'center')
        },
        {
            'field': 'employee_id',
            'header': 'Employee Name',
            'width': 25,
            'extract': lambda idx, rec, emp: (emp.name or '', 'left')
        },
        {
            'field': 'employee_code',
            'field_ref': 'employee_id',
            'header': 'Employee ID',
            'width': 14,
            'extract': lambda idx, rec, emp: (emp.identification_id or getattr(emp, 'barcode', '') or '', 'center')
        },
        {
            'field': 'target_job_id',
            'header': 'Current Role',
            'width': 22,
            'extract': lambda idx, rec, emp: (rec.target_job_id.name or (emp.job_id.name if emp.job_id else ''), 'left')
        },
        {
            'field': 'work_unit_id',
            'header': 'Work Unit / Branch',
            'width': 25,
            'extract': lambda idx, rec, emp: (rec.work_unit_id.name or '', 'left')
        },
        {
            'field': 'job_grade_id',
            'header': 'Job Grade',
            'width': 14,
            'extract': lambda idx, rec, emp: (
                rec.job_grade_id.grade_name
                if rec.job_grade_id and hasattr(rec.job_grade_id, 'grade_name')
                else (rec.job_grade_id.name if rec.job_grade_id else '')
            , 'center')
        },
        {
            'field': 'start_date',
            'header': 'Start Date',
            'width': 14,
            'extract': lambda idx, rec, emp: (rec.start_date.strftime('%Y-%m-%d') if rec.start_date else '', 'center')
        },
        {
            'field': 'target_completion_date',
            'header': 'Target Completion Date',
            'width': 16,
            'extract': lambda idx, rec, emp: (rec.target_completion_date.strftime('%Y-%m-%d') if rec.target_completion_date else '', 'center')
        },
        {
            'field': 'manager_id',
            'header': 'Approving Manager',
            'width': 22,
            'extract': lambda idx, rec, emp: (rec.manager_id.name or (emp.parent_id.name if emp.parent_id else ''), 'left')
        },
        {
            'field': 'has_overdue',
            'header': 'Overdue Status',
            'width': 14,
            'extract': lambda idx, rec, emp: ('Overdue' if rec.has_overdue else 'On Track', 'center')
        },
        {
            'field': 'extension_count',
            'header': 'Extensions',
            'width': 12,
            'extract': lambda idx, rec, emp: (rec.extension_count or 0, 'center')
        },
        {
            'field': 'proposed_completion_date',
            'field_ref': 'extension_count',
            'header': 'Proposed Date',
            'width': 15,
            'extract': lambda idx, rec, emp: (rec.proposed_completion_date.strftime('%Y-%m-%d') if rec.proposed_completion_date else '', 'center')
        },
        {
            'field': 'activities_total',
            'field_ref': 'state',
            'header': 'Total Activities',
            'width': 14,
            'extract': lambda idx, rec, emp: (len(rec.line_ids), 'center')
        },
        {
            'field': 'activities_completed',
            'field_ref': 'state',
            'header': 'Completed Activities',
            'width': 16,
            'extract': lambda idx, rec, emp: (len(rec.line_ids.filtered(lambda l: getattr(l, 'status', '') == 'completed')), 'center')
        },
        {
            'field': 'state',
            'header': 'Status',
            'width': 18,
            'extract': lambda idx, rec, emp: (dict(rec._fields['state'].selection).get(rec.state, rec.state or ''), 'center')
        },
    ]

    # Dynamically select columns matching visible_fields strictly (no additional fields)
    if visible_fields and isinstance(visible_fields, (list, tuple)) and len(visible_fields) > 0:
        vf_set = set(visible_fields)
        active_cols = [col for col in column_definitions if col['field'] in vf_set]
        if not active_cols:
            active_cols = column_definitions
    else:
        active_cols = column_definitions

    headers = [col['header'] for col in active_cols]
    col_widths = [col['width'] for col in active_cols]
    num_cols = len(headers)
    last_col_idx = num_cols - 1

    # Top spacing for logo
    worksheet.set_row(0, 20)
    worksheet.set_row(1, 20)
    worksheet.set_row(2, 25)
    worksheet.set_row(3, 15)

    # Header Titles
    worksheet.set_row(4, 24)
    worksheet.merge_range(4, 0, 4, last_col_idx, 'BUNNA BANK S.C.', styles['title'])
    worksheet.set_row(5, 20)
    worksheet.merge_range(5, 0, 5, last_col_idx, 'CAREER MANAGEMENT - INDIVIDUAL DEVELOPMENT PLANS (IDP) REPORT', styles['subtitle'])

    now_str = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
    worksheet.set_row(6, 16)
    worksheet.merge_range(6, 0, 6, last_col_idx, f"Generated On: {now_str}  |  Total Records: {len(records)}", styles['meta'])

    # Table Header (Row 8)
    header_row = 8
    worksheet.set_row(header_row, 28)
    for c_idx, h_text in enumerate(headers):
        worksheet.write(header_row, c_idx, h_text, styles['th'])

    # Track counts for summary KPI
    status_counts = {
        'draft': 0,
        'submitted': 0,
        'ppdd_review': 0,
        'active': 0,
        'extension_requested': 0,
        'extension_ppdd_review': 0,
        'completed': 0,
    }

    current_row = header_row + 1

    for idx, rec in enumerate(records, 1):
        is_alt = (idx % 2 == 0)
        emp = rec.employee_id

        if rec.state in status_counts:
            status_counts[rec.state] += 1

        worksheet.set_row(current_row, 20)
        for c_idx, col in enumerate(active_cols):
            val, align = col['extract'](idx, rec, emp)
            fmt = styles['cell_center_alt' if is_alt else 'cell_center'] if align == 'center' else styles['cell_left_alt' if is_alt else 'cell_left']
            worksheet.write(current_row, c_idx, val, fmt)

        current_row += 1

    # Insert KPI Summary Block only when printing unfiltered ('All') status view
    if include_status_summary:
        merge_end = min(2, last_col_idx)
        kpis = [
            ("Total Development Plans", len(records)),
            ("Draft", status_counts.get('draft', 0)),
            ("Submitted to Manager", status_counts.get('submitted', 0)),
            ("Pending Approval", status_counts.get('ppdd_review', 0)),
            ("Active / In Progress", status_counts.get('active', 0)),
            ("Extension - Manager Review", status_counts.get('extension_requested', 0)),
            ("Completed", status_counts.get('completed', 0)),
        ]
        current_row = _write_status_summary_block(
            worksheet,
            current_row,
            styles,
            kpis,
            label_col=0,
            val_col=1 if last_col_idx >= 1 else 0,
            merge_end_col=merge_end,
        )

    for c_idx, w in enumerate(col_widths):
        worksheet.set_column(c_idx, c_idx, w)

    insert_centered_logo(worksheet, num_cols, col_widths)

    worksheet.freeze_panes(header_row + 1, 0)
    workbook.close()
    output.seek(0)
    file_data = output.getvalue()

    filename = f"Individual_Development_Plans_Report_{fields.Date.today()}.xlsx"
    attachment = env['ir.attachment'].create({
        'name': filename,
        'type': 'binary',
        'datas': base64.b64encode(file_data),
        'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'res_model': 'hr.career.idp',
        'res_id': 0,
    })

    return {
        'type': 'ir.actions.act_url',
        'url': f'/web/content/{attachment.id}?download=true',
        'target': 'self',
    }


def export_employees_without_idp_excel(env, domain=None, visible_fields=None):
    """
    Generates a professionally formatted Excel spreadsheet (.xlsx) for active employees
    who currently do NOT have an Individual Development Plan (IDP).
    """
    idp_emp_ids = env['hr.career.idp'].search([]).mapped('employee_id.id')
    base_domain = [('active', '=', True), ('id', 'not in', idp_emp_ids)]
    if domain:
        base_domain = base_domain + domain
    records = env['hr.employee'].search(base_domain, order='department_id, name')

    output = io.BytesIO()
    workbook = xlsxwriter.Workbook(output, {'in_memory': True})
    worksheet = workbook.add_worksheet('Employees Without IDP')
    worksheet.hide_gridlines(0)

    styles = setup_workbook_styles(workbook)

    column_definitions = [
        {'field': 'no', 'header': 'No.', 'width': 6,
         'extract': lambda idx, emp: (idx, 'center')},
        {'field': 'identification_id', 'header': 'Employee ID', 'width': 14,
         'extract': lambda idx, emp: (emp.identification_id or getattr(emp, 'barcode', '') or '', 'center')},
        {'field': 'name', 'header': 'Employee Name', 'width': 26,
         'extract': lambda idx, emp: (emp.name or '', 'left')},
        {'field': 'job_id', 'header': 'Job Position', 'width': 25,
         'extract': lambda idx, emp: (emp.job_id.name if emp.job_id else '', 'left')},
        {'field': 'department_id', 'header': 'Department / Directorate', 'width': 28,
         'extract': lambda idx, emp: (emp.department_id.name if emp.department_id else '', 'left')},
        {'field': 'grade_id', 'header': 'Job Grade', 'width': 14,
         'extract': lambda idx, emp: (
             emp.grade_id.grade_name if emp.grade_id and hasattr(emp.grade_id, 'grade_name')
             else (emp.grade_id.name if emp.grade_id else '')
         , 'center')},
        {'field': 'parent_id', 'header': 'Direct Manager / Supervisor', 'width': 25,
         'extract': lambda idx, emp: (emp.parent_id.name if emp.parent_id else '', 'left')},
        {'field': 'status', 'header': 'IDP Status', 'width': 20,
         'extract': lambda idx, emp: ('No Development Plan', 'center')},
    ]

    if visible_fields and isinstance(visible_fields, (list, tuple)) and len(visible_fields) > 0:
        vf_set = set(visible_fields)
        active_cols = [col for col in column_definitions if col['field'] in vf_set]
        if not active_cols:
            active_cols = column_definitions
    else:
        active_cols = column_definitions

    headers = [col['header'] for col in active_cols]
    col_widths = [col['width'] for col in active_cols]
    num_cols = len(headers)
    last_col_idx = num_cols - 1

    worksheet.set_row(0, 20)
    worksheet.set_row(1, 20)
    worksheet.set_row(2, 25)
    worksheet.set_row(3, 15)

    worksheet.set_row(4, 24)
    worksheet.merge_range(4, 0, 4, last_col_idx, 'BUNNA BANK S.C.', styles['title'])
    worksheet.set_row(5, 20)
    worksheet.merge_range(5, 0, 5, last_col_idx, 'EMPLOYEES WITHOUT INDIVIDUAL DEVELOPMENT PLAN (IDP) REPORT', styles['subtitle'])

    now_str = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
    worksheet.set_row(6, 16)
    worksheet.merge_range(6, 0, 6, last_col_idx, f"Generated On: {now_str}  |  Total Unmapped Employees: {len(records)}", styles['meta'])

    header_row = 8
    worksheet.set_row(header_row, 28)
    for c_idx, h_text in enumerate(headers):
        worksheet.write(header_row, c_idx, h_text, styles['th'])

    current_row = header_row + 1
    for idx, emp in enumerate(records, 1):
        is_alt = (idx % 2 == 0)
        worksheet.set_row(current_row, 20)
        for c_idx, col in enumerate(active_cols):
            val, align = col['extract'](idx, emp)
            fmt = styles['cell_center_alt' if is_alt else 'cell_center'] if align == 'center' else styles['cell_left_alt' if is_alt else 'cell_left']
            worksheet.write(current_row, c_idx, val, fmt)
        current_row += 1

    for c_idx, w in enumerate(col_widths):
        worksheet.set_column(c_idx, c_idx, w)

    insert_centered_logo(worksheet, num_cols, col_widths)

    worksheet.freeze_panes(header_row + 1, 0)
    workbook.close()
    output.seek(0)
    file_data = output.getvalue()

    filename = f"Employees_Without_Development_Plan_{fields.Date.today()}.xlsx"
    attachment = env['ir.attachment'].create({
        'name': filename,
        'type': 'binary',
        'datas': base64.b64encode(file_data),
        'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'res_model': 'hr.employee',
        'res_id': 0,
    })

    return {
        'type': 'ir.actions.act_url',
        'url': f'/web/content/{attachment.id}?download=true',
        'target': 'self',
    }


def export_discussion_excel_file(env, domain=None, include_summary=None):
    """
    Generates a professionally formatted Excel spreadsheet (.xlsx) for Career Discussions.
    """
    if domain is None:
        domain = []
    include_status_summary = _should_include_status_summary(domain=domain, include_summary=include_summary)
    records = env['hr.career.discussion'].search(domain, order='discussion_date desc, id desc')

    output = io.BytesIO()
    workbook = xlsxwriter.Workbook(output, {'in_memory': True})
    worksheet = workbook.add_worksheet('Career Discussions')
    worksheet.hide_gridlines(0)

    styles = setup_workbook_styles(workbook)

    headers = [
        'No.', 'Reference', 'Employee ID', 'Employee Name',
        'Department', 'Current Role', 'Job Grade',
        'Conducting Manager', 'Discussion Date', 'Discussion Type',
        'Agreed Actions', 'Status'
    ]
    num_cols = len(headers)
    last_col_idx = num_cols - 1

    # Top spacing for logo
    worksheet.set_row(0, 20)
    worksheet.set_row(1, 20)
    worksheet.set_row(2, 25)
    worksheet.set_row(3, 15)

    # Header Titles
    worksheet.set_row(4, 24)
    worksheet.merge_range(4, 0, 4, last_col_idx, 'BUNNA BANK S.C.', styles['title'])
    worksheet.set_row(5, 20)
    worksheet.merge_range(5, 0, 5, last_col_idx, 'CAREER MANAGEMENT - CAREER DISCUSSIONS REPORT', styles['subtitle'])

    now_str = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
    worksheet.set_row(6, 16)
    worksheet.merge_range(6, 0, 6, last_col_idx, f"Generated On: {now_str}  |  Total Records: {len(records)}", styles['meta'])

    # Table Header (Row 8)
    header_row = 8
    worksheet.set_row(header_row, 28)
    for c_idx, h_text in enumerate(headers):
        worksheet.write(header_row, c_idx, h_text, styles['th'])

    # Track counts for summary KPI
    status_counts = {
        'draft': 0,
        'waiting_employee': 0,
        'disagreed': 0,
        'confirmed': 0,
    }

    current_row = header_row + 1
    col_widths = [6, 16, 14, 25, 25, 22, 14, 25, 16, 25, 15, 18]

    for idx, rec in enumerate(records, 1):
        is_alt = (idx % 2 == 0)
        c_left = styles['cell_left_alt'] if is_alt else styles['cell_left']
        c_center = styles['cell_center_alt'] if is_alt else styles['cell_center']

        emp = rec.employee_id
        emp_id_code = emp.identification_id or getattr(emp, 'barcode', '') or ''
        emp_name = emp.name or ''
        curr_dept = rec.department_id.name or (emp.department_id.name if emp.department_id else '')
        curr_role = rec.job_id.name or (emp.job_id.name if emp.job_id else '')
        curr_grade = (
            rec.job_grade_id.grade_name
            if rec.job_grade_id and hasattr(rec.job_grade_id, 'grade_name')
            else (rec.job_grade_id.name if rec.job_grade_id else '')
        )
        manager_name = rec.manager_id.name or (emp.parent_id.name if emp.parent_id else '')
        disc_date = rec.discussion_date.strftime('%Y-%m-%d') if rec.discussion_date else ''
        disc_type = dict(rec._fields['discussion_type'].selection).get(rec.discussion_type, '') if rec.discussion_type else ''
        actions_cnt = len(rec.action_line_ids)
        status_label = dict(rec._fields['state'].selection).get(rec.state, rec.state or '')

        if rec.state in status_counts:
            status_counts[rec.state] += 1

        row_vals = [
            (idx, c_center),
            (rec.name or '', c_center),
            (emp_id_code, c_center),
            (emp_name, c_left),
            (curr_dept, c_left),
            (curr_role, c_left),
            (curr_grade, c_center),
            (manager_name, c_left),
            (disc_date, c_center),
            (disc_type, c_left),
            (actions_cnt, c_center),
            (status_label, c_center),
        ]

        worksheet.set_row(current_row, 20)
        for c_idx, (val, fmt) in enumerate(row_vals):
            worksheet.write(current_row, c_idx, val, fmt)

        current_row += 1

    # Insert KPI Summary Block only when printing unfiltered ('All') status view
    if include_status_summary:
        kpis = [
            ("Total Career Discussions", len(records)),
            ("Draft", status_counts.get('draft', 0)),
            ("Pending Employee Acknowledgment", status_counts.get('waiting_employee', 0)),
            ("Clarification Requested", status_counts.get('disagreed', 0)),
            ("Acknowledged & Confirmed", status_counts.get('confirmed', 0)),
        ]
        current_row = _write_status_summary_block(
            worksheet, current_row, styles, kpis, label_col=1, val_col=2, merge_end_col=3
        )

    for c_idx, w in enumerate(col_widths):
        worksheet.set_column(c_idx, c_idx, w)

    insert_centered_logo(worksheet, num_cols, col_widths)

    worksheet.freeze_panes(header_row + 1, 0)
    workbook.close()
    output.seek(0)
    file_data = output.getvalue()

    filename = f"Career_Discussions_Report_{fields.Date.today()}.xlsx"
    attachment = env['ir.attachment'].create({
        'name': filename,
        'type': 'binary',
        'datas': base64.b64encode(file_data),
        'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'res_model': 'hr.career.discussion',
        'res_id': 0,
    })

    return {
        'type': 'ir.actions.act_url',
        'url': f'/web/content/{attachment.id}?download=true',
        'target': 'self',
    }


def export_career_map_excel(env, domain=None):
    """
    Generates a professionally formatted Excel report for All Career Map (hr.job positions).
    Columns: Job Position, Department, Job Grade, Map Status, Career Path(s).
    """
    if xlsxwriter is None:
        raise ImportError("xlsxwriter is not installed.")

    records = env['hr.job'].search(domain or [])
    output = io.BytesIO()
    workbook = xlsxwriter.Workbook(output, {'in_memory': True})
    styles = setup_workbook_styles(workbook)
    worksheet = workbook.add_worksheet('Career Map')

    # Column definitions: (header, field_callable, width)
    columns = [
        ('Job Position',  lambda r: r.name or '',                       40),
        ('Department',    lambda r: r.department_id.name or '',          28),
        ('Job Grade',     lambda r: (r.grade.display_name or r.grade.grade_name or '') if r.grade else '', 14),
        ('Map Status',    lambda r: dict({
                              'created': 'Map Created',
                              'pending': 'Pending Approval',
                              'not_created': 'Not Created',
                          }).get(r.career_map_status, r.career_map_status or ''), 18),
        ('Career Path(s)', lambda r: r.career_path_names or '',          40),
    ]
    num_cols = len(columns)
    last_col_idx = num_cols - 1
    col_widths = [c[2] for c in columns]

    # Top spacing for centered corporate logo (Rows 0-3)
    worksheet.set_row(0, 20)
    worksheet.set_row(1, 20)
    worksheet.set_row(2, 25)
    worksheet.set_row(3, 15)

    # Header Titles (Rows 4, 5, 6)
    worksheet.set_row(4, 24)
    worksheet.merge_range(4, 0, 4, last_col_idx, 'BUNNA BANK S.C.', styles['title'])
    worksheet.set_row(5, 20)
    worksheet.merge_range(5, 0, 5, last_col_idx, 'CAREER MANAGEMENT - CAREER MAP REPORT', styles['subtitle'])

    # Bank-wide status statistics
    Job = env['hr.job']
    total_bank_positions = Job.search_count([('active', '=', True)])
    total_created = Job.search_count([('active', '=', True), ('career_map_status', '=', 'created')])
    total_pending = Job.search_count([('active', '=', True), ('career_map_status', '=', 'pending')])
    total_not_created = Job.search_count([('active', '=', True), ('career_map_status', '=', 'not_created')])

    now_str = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
    if len(records) != total_bank_positions:
        meta_str = f"Generated On: {now_str}  |  Exported: {len(records)} of {total_bank_positions} Total Positions"
    else:
        meta_str = f"Generated On: {now_str}  |  Total Positions: {total_bank_positions}"
    worksheet.set_row(6, 16)
    worksheet.merge_range(6, 0, 6, last_col_idx, meta_str, styles['meta'])

    # Row 7 spacing
    worksheet.set_row(7, 10)

    # Table Header row (Row 8)
    header_row = 8
    worksheet.set_row(header_row, 28)
    for c_idx, (label, _, _w) in enumerate(columns):
        worksheet.write(header_row, c_idx, label, styles['th'])

    # Data rows — alternate shading
    alt = workbook.add_format({'bg_color': '#FFF5F5', 'font_size': 10, 'border': 1,
                                'border_color': '#E0C0C0', 'valign': 'vcenter'})
    normal = workbook.add_format({'font_size': 10, 'border': 1,
                                   'border_color': '#E0C0C0', 'valign': 'vcenter'})

    current_row = header_row + 1
    for i, rec in enumerate(records):
        fmt = alt if i % 2 else normal
        worksheet.set_row(current_row, 18)
        for c_idx, (_lbl, fn, _w) in enumerate(columns):
            worksheet.write(current_row, c_idx, fn(rec), fmt)
        current_row += 1

    # KPI Summary block
    current_row += 2
    worksheet.merge_range(current_row, 1, current_row, 3, 'SUMMARY BY STATUS (BANK-WIDE)', styles['kpi_header'])
    current_row += 1
    kpis = [
        ('Total Job Positions',          total_bank_positions),
        ('Map Created',                  total_created),
        ('Pending Approval',             total_pending),
        ('Positions Without Career Map', total_not_created),
    ]
    if len(records) != total_bank_positions:
        kpis.append(('Exported Positions (Filtered)', len(records)))

    for label, val in kpis:
        worksheet.write(current_row, 1, label, styles['kpi_label'])
        worksheet.write(current_row, 2, val, styles['kpi_val'])
        current_row += 1

    for c_idx, w in enumerate(col_widths):
        worksheet.set_column(c_idx, c_idx, w)

    insert_centered_logo(worksheet, num_cols, col_widths)
    worksheet.freeze_panes(header_row + 1, 0)
    workbook.close()
    output.seek(0)
    file_data = output.getvalue()

    filename = f"Career_Map_Report_{fields.Date.today()}.xlsx"
    attachment = env['ir.attachment'].create({
        'name': filename,
        'type': 'binary',
        'datas': base64.b64encode(file_data),
        'mimetype': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'res_model': 'hr.job',
        'res_id': 0,
    })
    return {
        'type': 'ir.actions.act_url',
        'url': f'/web/content/{attachment.id}?download=true',
        'target': 'self',
    }
