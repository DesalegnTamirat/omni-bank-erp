# -*- coding: utf-8 -*-

import os
from datetime import datetime

from openpyxl.drawing.image import Image as OpenpyxlImage
from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, OneCellAnchor
from openpyxl.drawing.xdr import XDRPositiveSize2D
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.utils.units import pixels_to_EMU

from odoo import models


class HrBunnaExcelReportMixin(models.AbstractModel):
    """Shared Bunna Bank Excel formatting helpers (header banner, centered logo,
    maroon table headers, borders, and auto-fitted columns)."""
    _name = 'hr.bunna.excel.report.mixin'
    _description = 'Bunna Bank Standardized Excel Report Mixin'

    def _get_bunna_logo_path(self):
        """Return path to the official Bunna Bank header logo matching bank report templates."""
        here = os.path.dirname(__file__)
        candidates = [
            os.path.abspath(os.path.join(here, '..', 'static', 'src', 'img', 'bunna_report_header_logo.png')),
            os.path.abspath(os.path.join(here, '..', '..', 'hr_employee_custom', 'static', 'src', 'img', 'bunna_report_header_logo.png')),
            os.path.abspath(os.path.join(here, '..', '..', 'custom_recruitment', 'static', 'src', 'img', 'bunna_bank_official_logo.png')),
            os.path.abspath(os.path.join(here, '..', '..', 'competency_management', 'static', 'src', 'img', 'bunna_bank_official_logo.png')),
        ]
        for path in candidates:
            if os.path.exists(path):
                return path
        return False

    def _build_period_string(self):
        date_from = getattr(self, 'date_from', False)
        date_to = getattr(self, 'date_to', False)
        if date_from and date_to:
            return f"Reporting Period: {date_from} To {date_to}"
        if date_from:
            return f"Reporting Period: From {date_from}"
        if date_to:
            return f"Reporting Period: Up To {date_to}"
        return "Reporting Period: All Periods"

    def _build_metadata_parts(self):
        now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        parts = [f"Generated on: {now_str}"]
        prepared_by = getattr(self, 'prepared_by', False) or (self.env.user.name if self.env.user else '')
        if prepared_by:
            parts.append(f"Prepared By: {prepared_by}")
        dept = getattr(self, 'department_id', False)
        if dept:
            parts.append(f"Directorate / Dept: {dept.name}")
        ou = getattr(self, 'operating_unit_id', False)
        if ou:
            parts.append(f"Branch / OU: {ou.name}")
        return parts

    def _apply_header_banner(self, ws, main_title, sub_title, max_col, period_str=None, meta_parts=None):
        """Build centered header banner matching Bunna Bank report template."""
        ws.row_dimensions[1].height = 20
        ws.row_dimensions[2].height = 20
        ws.row_dimensions[3].height = 25
        ws.row_dimensions[4].height = 15

        ws.row_dimensions[5].height = 24
        ws.merge_cells(start_row=5, start_column=1, end_row=5, end_column=max_col)
        cell_m = ws.cell(5, 1, main_title)
        cell_m.font = Font(name='Arial', size=14, bold=True, color='000000')
        cell_m.alignment = Alignment(horizontal='center', vertical='center')

        ws.row_dimensions[6].height = 20
        ws.merge_cells(start_row=6, start_column=1, end_row=6, end_column=max_col)
        cell_s = ws.cell(6, 1, sub_title)
        cell_s.font = Font(name='Arial', size=12, bold=True, color='000000')
        cell_s.alignment = Alignment(horizontal='center', vertical='center')

        ws.row_dimensions[7].height = 18
        ws.merge_cells(start_row=7, start_column=1, end_row=7, end_column=max_col)
        cell_p = ws.cell(7, 1, period_str or self._build_period_string())
        cell_p.font = Font(name='Arial', size=11, bold=False, color='222222')
        cell_p.alignment = Alignment(horizontal='center', vertical='center')

        meta = meta_parts if meta_parts is not None else self._build_metadata_parts()
        ws.row_dimensions[8].height = 18
        ws.merge_cells(start_row=8, start_column=1, end_row=8, end_column=max_col)
        cell_g = ws.cell(8, 1, " | ".join(meta))
        cell_g.font = Font(name='Arial', size=10, italic=True, color='444444')
        cell_g.alignment = Alignment(horizontal='center', vertical='center')

        ws.row_dimensions[9].height = 10

    def _add_centered_logo(self, ws, max_col, img_width=180, img_height=70):
        """Position Bunna logo centered horizontally across columns 1..max_col."""
        logo_path = self._get_bunna_logo_path()
        if not logo_path or not os.path.exists(logo_path):
            return

        col_widths_px = []
        for c in range(1, max_col + 1):
            letter = get_column_letter(c)
            dim = ws.column_dimensions.get(letter)
            w = dim.width if (dim and dim.width) else 13
            col_widths_px.append(int(w * 7.5 + 5))

        total_px = sum(col_widths_px)
        logo_left_px = max(0, (total_px / 2.0) - (img_width / 2.0))

        cum_px = 0
        anchor_col = 0
        anchor_col_off = 0
        for idx, c_px in enumerate(col_widths_px):
            if cum_px + c_px > logo_left_px:
                anchor_col = idx
                anchor_col_off = int(logo_left_px - cum_px)
                break
            cum_px += c_px

        try:
            marker = AnchorMarker(
                col=anchor_col,
                colOff=pixels_to_EMU(anchor_col_off),
                row=0,
                rowOff=pixels_to_EMU(6),
            )
            size = XDRPositiveSize2D(pixels_to_EMU(img_width), pixels_to_EMU(img_height))
            img = OpenpyxlImage(logo_path)
            img.anchor = OneCellAnchor(_from=marker, ext=size)
            ws.add_image(img)
        except Exception:
            try:
                img = OpenpyxlImage(logo_path)
                img.width = img_width
                img.height = img_height
                center_letter = get_column_letter(max(1, (max_col + 1) // 2))
                ws.add_image(img, f"{center_letter}1")
            except Exception:
                pass

    def _get_table_styles(self):
        """Return standard fonts, borders, and fills matching Bunna Bank theme."""
        header_fill = PatternFill(start_color='6A1A24', end_color='6A1A24', fill_type='solid')
        total_fill = PatternFill(start_color='E8EFE5', end_color='E8EFE5', fill_type='solid')
        zebra_fill = PatternFill(start_color='FDFCF7', end_color='FDFCF7', fill_type='solid')

        header_font = Font(name='Arial', size=10, bold=True, color='FFFFFF')
        data_font = Font(name='Arial', size=10, color='000000')
        total_font = Font(name='Arial', size=10, bold=True, color='1E2917')

        thin_side = Side(border_style='thin', color='D3D3D3')
        data_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

        header_border_side = Side(border_style='thin', color='FFFFFF')
        header_border = Border(
            left=header_border_side, right=header_border_side,
            top=header_border_side, bottom=header_border_side,
        )
        total_top = Side(border_style='thin', color='6A1A24')
        total_bottom = Side(border_style='double', color='6A1A24')
        total_border = Border(left=thin_side, right=thin_side, top=total_top, bottom=total_bottom)

        return {
            'header_fill': header_fill,
            'total_fill': total_fill,
            'zebra_fill': zebra_fill,
            'header_font': header_font,
            'data_font': data_font,
            'total_font': total_font,
            'data_border': data_border,
            'header_border': header_border,
            'total_border': total_border,
            'align_center': Alignment(horizontal='center', vertical='center', wrap_text=True),
            'align_left': Alignment(horizontal='left', vertical='center', wrap_text=True),
            'align_right': Alignment(horizontal='right', vertical='center'),
        }

    def _style_header_row(self, ws, row_idx, columns, styles=None, height=28):
        styles = styles or self._get_table_styles()
        ws.row_dimensions[row_idx].height = height
        for col_idx, col_name in enumerate(columns, 1):
            cell = ws.cell(row_idx, col_idx, col_name)
            cell.fill = styles['header_fill']
            cell.font = styles['header_font']
            cell.alignment = styles['align_center']
            cell.border = styles['header_border']

    def _write_table_row(self, ws, row_idx, row_data, styles=None, center_cols=(), right_cols=(), int_cols=(), float_cols=(), is_total=False, zebra=False):
        styles = styles or self._get_table_styles()
        ws.row_dimensions[row_idx].height = 22 if is_total else 20
        for col_i, val in enumerate(row_data, 1):
            cell = ws.cell(row_idx, col_i, val)
            cell.font = styles['total_font'] if is_total else styles['data_font']
            cell.border = styles['total_border'] if is_total else styles['data_border']
            if is_total:
                cell.fill = styles['total_fill']
            elif zebra:
                cell.fill = styles['zebra_fill']

            if col_i in int_cols:
                cell.alignment = styles['align_right']
                cell.number_format = '#,##0'
            elif col_i in float_cols:
                cell.alignment = styles['align_right']
                cell.number_format = '#,##0.00'
            elif col_i in right_cols:
                cell.alignment = styles['align_right']
            elif col_i in center_cols:
                cell.alignment = styles['align_center']
            else:
                cell.alignment = styles['align_left']

    def _auto_fit_columns(self, ws, max_col=None, min_row=10):
        """Auto-fit column widths with comfortable padding and add centered logo."""
        for col in ws.columns:
            max_len = 0
            col_letter = get_column_letter(col[0].column)
            for cell in col:
                if cell.row >= min_row and cell.value is not None:
                    val_str = str(cell.value)
                    if val_str.startswith('='):
                        val_str = '123456.78'
                    max_len = max(max_len, len(val_str))
            ws.column_dimensions[col_letter].width = min(max(max_len + 4, 13), 45)

        if max_col:
            self._add_centered_logo(ws, max_col)
