# -*- coding: utf-8 -*-
import io
import os
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import (
    HRFlowable,
    Image,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

MAROON = colors.HexColor('#541718')
NAVY = colors.HexColor('#1F4E79')
TINT_MAROON = colors.HexColor('#F4ECEC')
SUMMARY_BG = colors.HexColor('#EFE8E8')
ZEBRA_BG = colors.HexColor('#FAFAFA')
BORDER_GRAY = colors.HexColor('#D9D9D9')
TEXT_DARK = colors.HexColor('#222222')
TEXT_MUTED = colors.HexColor('#555555')

BADGE_COLORS = {
    'green': (colors.HexColor('#E2EFDA'), colors.HexColor('#274E13')),
    'blue': (colors.HexColor('#D9E1F2'), colors.HexColor('#1F4E79')),
    'amber': (colors.HexColor('#FFF2CC'), colors.HexColor('#7F6000')),
    'red': (colors.HexColor('#FCE4D6'), colors.HexColor('#9C0006')),
    'muted': (colors.HexColor('#EDEDED'), colors.HexColor('#555555')),
}


class NumberedPdfCanvas(canvas.Canvas):
    """Canvas that renders a consistent footer with 'Page X of Y' across all pages."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self._draw_footer(total_pages)
            super().showPage()
        super().save()

    def _draw_footer(self, total_pages):
        width, _height = self._pagesize
        margin = 8 * mm
        y = 7 * mm
        self.saveState()
        self.setStrokeColor(colors.HexColor('#CCCCCC'))
        self.setLineWidth(0.5)
        self.line(margin, y + 3.5 * mm, width - margin, y + 3.5 * mm)
        self.setFont('Helvetica', 7.5)
        self.setFillColor(colors.HexColor('#666666'))
        self.drawString(
            margin, y,
            "Confidential - Bunna Bank S.C. People & Performance Development Directorate (PPDD)",
        )
        self.drawRightString(width - margin, y, f"Page {self._pageNumber} of {total_pages}")
        self.restoreState()


def make_styles():
    """Return shared ParagraphStyle objects for fast, crisp corporate tables."""
    return {
        'bank_title': ParagraphStyle(
            'BankTitle', fontName='Helvetica-Bold', fontSize=12.5, leading=15,
            textColor=MAROON, alignment=TA_CENTER,
        ),
        'report_title': ParagraphStyle(
            'ReportTitle', fontName='Helvetica-Bold', fontSize=10.5, leading=13,
            textColor=NAVY, alignment=TA_CENTER, spaceBefore=1,
        ),
        'meta': ParagraphStyle(
            'Meta', fontName='Helvetica-Oblique', fontSize=7.8, leading=10,
            textColor=TEXT_MUTED, alignment=TA_CENTER, spaceBefore=2,
        ),
        'section_title': ParagraphStyle(
            'SectionTitle', fontName='Helvetica-Bold', fontSize=10, leading=13,
            textColor=MAROON, alignment=TA_LEFT,
        ),
        'th_left': ParagraphStyle(
            'ThLeft', fontName='Helvetica-Bold', fontSize=7.4, leading=9.2,
            textColor=colors.white, alignment=TA_LEFT,
        ),
        'th_center': ParagraphStyle(
            'ThCenter', fontName='Helvetica-Bold', fontSize=7.4, leading=9.2,
            textColor=colors.white, alignment=TA_CENTER,
        ),
        'th_right': ParagraphStyle(
            'ThRight', fontName='Helvetica-Bold', fontSize=7.4, leading=9.2,
            textColor=colors.white, alignment=TA_RIGHT,
        ),
        'td_left': ParagraphStyle(
            'TdLeft', fontName='Helvetica', fontSize=7.3, leading=9.2,
            textColor=TEXT_DARK, alignment=TA_LEFT,
        ),
        'td_bold': ParagraphStyle(
            'TdBold', fontName='Helvetica-Bold', fontSize=7.3, leading=9.2,
            textColor=TEXT_DARK, alignment=TA_LEFT,
        ),
        'td_center': ParagraphStyle(
            'TdCenter', fontName='Helvetica', fontSize=7.3, leading=9.2,
            textColor=TEXT_DARK, alignment=TA_CENTER,
        ),
        'td_right': ParagraphStyle(
            'TdRight', fontName='Helvetica', fontSize=7.3, leading=9.2,
            textColor=TEXT_DARK, alignment=TA_RIGHT,
        ),
        'td_right_bold': ParagraphStyle(
            'TdRightBold', fontName='Helvetica-Bold', fontSize=7.3, leading=9.2,
            textColor=TEXT_DARK, alignment=TA_RIGHT,
        ),
        'sum_left': ParagraphStyle(
            'SumLeft', fontName='Helvetica-Bold', fontSize=7.5, leading=9.5,
            textColor=MAROON, alignment=TA_LEFT,
        ),
        'sum_center': ParagraphStyle(
            'SumCenter', fontName='Helvetica-Bold', fontSize=7.5, leading=9.5,
            textColor=MAROON, alignment=TA_CENTER,
        ),
        'sum_right': ParagraphStyle(
            'SumRight', fontName='Helvetica-Bold', fontSize=7.5, leading=9.5,
            textColor=MAROON, alignment=TA_RIGHT,
        ),
    }


def p(text, style):
    """Safely convert text into a wrapped ReportLab Paragraph."""
    return Paragraph(escape('' if text is None else str(text)), style)


def build_corporate_banner(logo_path, bank_title, report_title, meta_line, usable_width, styles):
    """Build corporate Bunna Bank header flowables with logo and maroon underline."""
    logo_cell = ''
    if logo_path and os.path.exists(logo_path):
        try:
            logo_cell = Image(logo_path, width=18 * mm, height=16 * mm, kind='proportional')
        except Exception:
            logo_cell = ''
    center_block = [
        p(bank_title, styles['bank_title']),
        p(report_title, styles['report_title']),
    ]
    if meta_line:
        center_block.append(p(meta_line, styles['meta']))
    side_w = 20 * mm
    banner_tbl = Table(
        [[logo_cell, center_block, '']],
        colWidths=[side_w, usable_width - 2 * side_w, side_w],
    )
    banner_tbl.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('ALIGN', (0, 0), (0, 0), 'LEFT'),
        ('ALIGN', (1, 0), (1, 0), 'CENTER'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0),
        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
        ('TOPPADDING', (0, 0), (-1, -1), 0),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]))
    return [
        banner_tbl,
        HRFlowable(width='100%', thickness=2.2, color=MAROON, spaceBefore=0, spaceAfter=8),
    ]


def build_data_table(data_rows, col_widths, header_color=MAROON, has_summary=False, spans=None, badge_specs=None):
    """Build a corporate styled ReportLab Table with repeating header, zebra rows, and optional badges."""
    tbl = Table(data_rows, colWidths=col_widths, repeatRows=1)
    cmds = [
        ('BACKGROUND', (0, 0), (-1, 0), header_color),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('GRID', (0, 0), (-1, -1), 0.4, BORDER_GRAY),
        ('LINEBELOW', (0, 0), (-1, 0), 0.8, header_color),
        ('LEFTPADDING', (0, 0), (-1, -1), 3.5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 3.5),
        ('TOPPADDING', (0, 0), (-1, -1), 3.5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3.5),
    ]
    last_body_row = len(data_rows) - 2 if has_summary else len(data_rows) - 1
    for r_idx in range(1, last_body_row + 1):
        if r_idx % 2 == 0:
            cmds.append(('BACKGROUND', (0, r_idx), (-1, r_idx), ZEBRA_BG))
    if has_summary and len(data_rows) > 1:
        sum_row = len(data_rows) - 1
        cmds.extend([
            ('BACKGROUND', (0, sum_row), (-1, sum_row), SUMMARY_BG),
            ('LINEABOVE', (0, sum_row), (-1, sum_row), 1.4, MAROON),
        ])
    for sp in (spans or []):
        cmds.append(('SPAN', sp[0], sp[1]))
    for r_idx, c_idx, tone in (badge_specs or []):
        bg, fg = BADGE_COLORS.get(tone, BADGE_COLORS['muted'])
        cmds.append(('BACKGROUND', (c_idx, r_idx), (c_idx, r_idx), bg))
        cmds.append(('TEXTCOLOR', (c_idx, r_idx), (c_idx, r_idx), fg))
    tbl.setStyle(TableStyle(cmds))
    return tbl


def create_pdf_buffer(is_landscape=True):
    """Create BytesIO buffer, SimpleDocTemplate, and usable width."""
    buf = io.BytesIO()
    pagesize = landscape(A4) if is_landscape else A4
    margin_lr = 8 * mm
    doc = SimpleDocTemplate(
        buf,
        pagesize=pagesize,
        leftMargin=margin_lr,
        rightMargin=margin_lr,
        topMargin=9 * mm,
        bottomMargin=13 * mm,
        title='Bunna Bank Succession Management Report',
    )
    return buf, doc, pagesize[0] - 2 * margin_lr
