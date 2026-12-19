# -*- coding: utf-8 -*-
import base64
import html
import io
import json
import logging
import math
import re
import secrets
import textwrap
import xml.etree.ElementTree as ET
import zipfile
from xml.sax.saxutils import escape as xml_escape

from markupsafe import Markup, escape
from odoo import http, fields, _, SUPERUSER_ID
from odoo.addons.web.controllers.binary import Binary
from odoo.http import request, Response
from odoo.tools.misc import file_open

_logger = logging.getLogger(__name__)


class _SafeFormatDict(dict):
    def __missing__(self, key):
        return ''


class KmsLmsStreamController(http.Controller):

    def _build_watermark_text(self, company, classification_name, doc_name, user):
        cur_env = (company.env if company else None) or (user.env if user else request.env)
        emp = cur_env['hr.employee'].sudo().search([
            ('user_id', '=', user.id),
            '|', ('company_id', '=', company.id if company else False), ('company_id', '=', False),
        ], limit=1) or user.sudo().employee_id
        emp_name = emp.name if emp else user.name
        emp_ident = (emp.identification_id if emp and emp.identification_id else '') or str(emp.id if emp else user.id)
        dept_name = emp.department_id.name if emp and emp.department_id else 'N/A'
        ou_rec = False
        if emp:
            ou_rec = emp.default_operating_unit_id or (emp.operating_unit_ids[:1] if 'operating_unit_ids' in emp._fields else False)
        ou_name = ou_rec.name if ou_rec else (company.name if company else 'Organization')
        now_str = fields.Datetime.now().strftime("%Y-%m-%d %H:%M UTC")
        pattern = (
            company.kms_watermark_pattern if company and company.kms_watermark_pattern
            else "{user} ({identification_id}) | {operating_unit} | {department} | {company} | {classification} | {timestamp}"
        )
        has_id_token = any(t in pattern for t in ('{identification_id}', '{emp_number}', '{user_id}', '{employee_id}'))
        user_display = emp_name if has_id_token else f"{emp_name} ({emp_ident})"
        mapping = _SafeFormatDict({
            'company': company.name if company else 'Organization',
            'classification': classification_name or 'CONTROLLED',
            'user': user_display,
            'name': user_display,
            'login': user.login or '',
            'identification_id': emp_ident,
            'emp_number': emp_ident,
            'user_id': emp_ident,
            'employee_id': emp_ident,
            'operating_unit': ou_name,
            'ou': ou_name,
            'branch': ou_name,
            'department': dept_name,
            'dept': dept_name,
            'timestamp': now_str,
            'document': doc_name or '',
        })
        try:
            rendered = pattern.format_map(mapping)
            rendered = re.sub(r'\(\s*\)', '', rendered)
            rendered = re.sub(r'\s*\|\s*\|\s*', ' | ', rendered).strip(' |')
            return rendered or f"{emp_name} ({emp_ident}) | {ou_name} | {dept_name} | {now_str}"
        except Exception:
            return f"{emp_name} ({emp_ident}) | {ou_name} | {dept_name} | {now_str}"

    def _get_logo_bytes(self, company=None):
        """Return Bunna Bank / company logo image bytes cleanly for per-page watermarking."""
        if company and getattr(company, 'logo', False):
            try:
                return base64.b64decode(company.logo)
            except Exception:
                pass
        try:
            with file_open('bunna_kms_lms/static/src/img/bunna_bank_official_logo.png', 'rb') as fp:
                return fp.read()
        except Exception as e:
            _logger.debug("Fallback Bunna logo load skipped: %s", e)
            return b''

    def _prepare_logo_variant(self, logo_bytes, opacity=0.16):
        """Convert logo bytes to RGBA PNG scaled to target opacity via Pillow."""
        if not logo_bytes:
            return b''
        try:
            from PIL import Image
            img = Image.open(io.BytesIO(logo_bytes)).convert('RGBA')
            alpha = img.getchannel('A').point(lambda px: int(px * opacity))
            img.putalpha(alpha)
            buf = io.BytesIO()
            img.save(buf, format='PNG')
            return buf.getvalue()
        except Exception:
            return logo_bytes

    def _pdf_download_filename(self, filename, fallback_name='document'):
        base = re.sub(r'[\r\n"]+', '_', (filename or fallback_name).strip())
        stem = re.sub(r'\.[^./\\]{1,10}$', '', base) or fallback_name
        return f"{stem}.pdf"

    def _convert_to_pdf_bytes(self, raw_bytes, filename='', title='', fallback_text=''):
        """Convert non-PDF documents (.docx, .doc, .xlsx, .pptx, .txt, images) into multi-page PDF bytes."""
        if not raw_bytes:
            return raw_bytes
        if raw_bytes.startswith(b'%PDF'):
            return raw_bytes

        fname_low = (filename or '').lower()

        # 1. Image files -> fit onto crisp A4 PDF page via PyMuPDF
        img_sigs = (b'\x89PNG\r\n\x1a\n', b'\xff\xd8\xff', b'GIF8', b'BM', b'RIFF', b'II*\x00', b'MM\x00*')
        if raw_bytes.startswith(img_sigs) or fname_low.endswith(('.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp', '.tif', '.tiff')):
            try:
                import pymupdf
                out_doc = pymupdf.open()
                page = out_doc.new_page(width=595, height=842)
                page.insert_image(pymupdf.Rect(36, 48, 559, 780), stream=raw_bytes, keep_proportion=True)
                pdf_bytes = out_doc.write()
                out_doc.close()
                return pdf_bytes
            except Exception as e:
                _logger.warning("Image-to-PDF conversion failed: %s", e)

        # 2. Extract paragraphs / tables from Office XML (.docx / .xlsx / .pptx) or text-based formats
        flow_blocks = []  # tuples: ('heading'|'para'|'table', data)
        if raw_bytes.startswith(b'PK'):
            try:
                with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                    names = zf.namelist()
                    if 'word/document.xml' in names:
                        root = ET.fromstring(zf.read('word/document.xml'))
                        w_ns = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
                        body_el = root.find(f'{w_ns}body')
                        body = body_el if body_el is not None else root
                        for child in body:
                            if child.tag == f'{w_ns}p':
                                txt = ''.join(t.text for t in child.iter(f'{w_ns}t') if t.text).strip()
                                if txt:
                                    pstyle = child.find(f'.//{w_ns}pStyle')
                                    is_h = bool(pstyle is not None and 'Heading' in (pstyle.attrib.get(f'{w_ns}val', '') or ''))
                                    flow_blocks.append(('heading' if is_h else 'para', txt))
                            elif child.tag == f'{w_ns}tbl':
                                rows = []
                                for tr in child.findall(f'.//{w_ns}tr'):
                                    row = []
                                    for tc in tr.findall(f'.//{w_ns}tc'):
                                        cell_txt = ' '.join(
                                            ''.join(t.text for t in p.iter(f'{w_ns}t') if t.text).strip()
                                            for p in tc.findall(f'.//{w_ns}p')
                                        ).strip()
                                        row.append(cell_txt)
                                    if any(row):
                                        rows.append(row)
                                if rows:
                                    flow_blocks.append(('table', rows))
                    elif any(n.startswith('xl/worksheets/sheet') for n in names):
                        shared = []
                        if 'xl/sharedStrings.xml' in names:
                            s_root = ET.fromstring(zf.read('xl/sharedStrings.xml'))
                            for si in s_root:
                                shared.append(''.join(t.text for t in si.iter() if t.tag.endswith('}t') and t.text))
                        for n in sorted(n for n in names if re.match(r'^xl/worksheets/sheet\d+\.xml$', n)):
                            sh_root = ET.fromstring(zf.read(n))
                            rows = []
                            for r_el in sh_root.iter():
                                if r_el.tag.endswith('}row'):
                                    row = []
                                    for c_el in r_el:
                                        if c_el.tag.endswith('}c'):
                                            t_attr = c_el.attrib.get('t')
                                            v_el = next((ch for ch in c_el if ch.tag.endswith('}v')), None)
                                            val = v_el.text if v_el is not None and v_el.text is not None else ''
                                            if t_attr == 's' and val.isdigit() and int(val) < len(shared):
                                                val = shared[int(val)]
                                            row.append(val)
                                    if any(row):
                                        rows.append(row[:8])
                            if rows:
                                flow_blocks.append(('heading', n.rsplit('/', 1)[-1]))
                                flow_blocks.append(('table', rows))
                    elif any(n.startswith('ppt/slides/slide') for n in names):
                        for n in sorted(n for n in names if re.match(r'^ppt/slides/slide\d+\.xml$', n)):
                            sl_root = ET.fromstring(zf.read(n))
                            lines = [t.text.strip() for t in sl_root.iter() if t.tag.endswith('}t') and t.text and t.text.strip()]
                            if lines:
                                flow_blocks.append(('heading', n.rsplit('/', 1)[-1]))
                                for ln in lines:
                                    flow_blocks.append(('para', ln))
            except Exception as e:
                _logger.warning("ZIP/Office conversion fallback for %s: %s", filename, e)

        if not flow_blocks:
            text_body = (fallback_text or '').strip()
            if not text_body:
                try:
                    decoded = raw_bytes.decode('utf-8', errors='ignore')
                    if fname_low.endswith(('.html', '.htm')):
                        decoded = re.sub(r'<[^>]+>', ' ', decoded)
                    elif raw_bytes.startswith(b'{\\rtf'):
                        decoded = re.sub(r'\\[a-zA-Z]+\d*\s?|[{}]', ' ', decoded)
                    printable = re.findall(r'[\x20-\x7e\r\n\t\u00a0-\uffef]{4,}', decoded)
                    text_body = '\n'.join(printable)
                except Exception:
                    text_body = ''
            if title:
                flow_blocks.append(('heading', title))
            for para in (text_body or _("Controlled Document: %s") % (filename or title or 'Document')).splitlines():
                if para.strip():
                    flow_blocks.append(('para', para.strip()))

        try:
            from reportlab.lib import colors
            from reportlab.lib.pagesizes import A4
            from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
            from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

            buf = io.BytesIO()
            doc = SimpleDocTemplate(
                buf,
                pagesize=A4,
                leftMargin=40,
                rightMargin=40,
                topMargin=42,
                bottomMargin=52,
            )
            styles = getSampleStyleSheet()
            h_style = ParagraphStyle('KmsHead', parent=styles['Heading2'], fontSize=12, spaceBefore=8, spaceAfter=6)
            p_style = ParagraphStyle('KmsBody', parent=styles['Normal'], fontSize=9.5, leading=13.5, spaceAfter=5)
            cell_style = ParagraphStyle('KmsCell', parent=styles['Normal'], fontSize=8, leading=10.5)

            story = []
            if title and (not flow_blocks or flow_blocks[0][1] != title):
                story.append(Paragraph(xml_escape(title), h_style))
                story.append(Spacer(1, 6))

            for kind, payload in flow_blocks:
                if kind == 'heading':
                    story.append(Paragraph(xml_escape(payload), h_style))
                elif kind == 'para':
                    story.append(Paragraph(xml_escape(payload), p_style))
                elif kind == 'table':
                    max_cols = max((len(r) for r in payload), default=1)
                    norm_rows = []
                    for row in payload:
                        padded = list(row[:8]) + [''] * max(0, min(max_cols, 8) - len(row[:8]))
                        norm_rows.append([Paragraph(xml_escape(c), cell_style) for c in padded])
                    col_w = (A4[0] - 80) / max(1, min(max_cols, 8))
                    tbl = Table(norm_rows, colWidths=[col_w] * min(max_cols, 8), repeatRows=1)
                    tbl.setStyle(TableStyle([
                        ('GRID', (0, 0), (-1, -1), 0.4, colors.grey),
                        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#f1f5f9')),
                        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
                        ('TOPPADDING', (0, 0), (-1, -1), 4),
                        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
                    ]))
                    story.append(tbl)
                    story.append(Spacer(1, 8))

            doc.build(story or [Paragraph(xml_escape(title or filename or 'Document'), p_style)])
            return buf.getvalue()
        except Exception as e:
            _logger.warning("ReportLab PDF conversion fallback: %s", e)
            return raw_bytes

    def _build_protected_pdf_wrapper(self, pkg, nonce_b64, ciphertext_b64, title, kms_base_url, company=None, user=None):
        """
        FR-KMS-017: Build a real .pdf container containing ZERO plaintext content, an embedded
        AES-256-GCM encrypted payload (kms_vault_payload.json), and a one-click session-bound
        auto-unlock button linking directly to /kms/protected/viewer.
        """
        import pymupdf

        base_url = (kms_base_url or '').rstrip('/')
        viewer_url = f"{base_url}/kms/protected/viewer?pkg={pkg.pkg_uuid}"
        opener_url = f"{base_url}/kms/protected/opener"
        payload_bytes = json.dumps({
            'v': 1,
            'pkg': pkg.pkg_uuid,
            'nonce': nonce_b64,
            'ciphertext': ciphertext_b64,
            'title': title or pkg.resource_name,
            'kms_url': base_url,
        }).encode('utf-8')

        pdf_doc = pymupdf.open()
        page = pdf_doc.new_page(width=595, height=842)
        rect = page.rect

        # Header banner
        page.draw_rect(pymupdf.Rect(0, 0, rect.width, 96), color=(0.06, 0.09, 0.16), fill=(0.06, 0.09, 0.16))
        logo_bytes = self._get_logo_bytes(company)
        if logo_bytes:
            try:
                page.insert_image(pymupdf.Rect(36, 22, 108, 72), stream=logo_bytes, keep_proportion=True)
            except Exception:
                pass
        page.insert_text(
            pymupdf.Point(124, 44),
            "BUNNA BANK KMS — SESSION-LOCKED ENCRYPTED PDF",
            fontsize=13, fontname="hebo", color=(1, 1, 1),
        )
        page.insert_text(
            pymupdf.Point(124, 64),
            "FR-KMS-017 | AES-256-GCM Zero-Plaintext Protected Container",
            fontsize=9.5, fontname="helv", color=(0.75, 0.85, 0.98),
        )

        # Green security badge + document metadata
        page.draw_rect(pymupdf.Rect(42, 122, 305, 146), color=(0.08, 0.33, 0.18), fill=(0.08, 0.33, 0.18))
        page.insert_text(pymupdf.Point(52, 138), "PROTECTED BY ACTIVE KMS SESSION", fontsize=9.5, fontname="hebo", color=(0.86, 0.99, 0.91))

        safe_doc_title = (title or pkg.resource_name or 'Protected Document')[:110]
        page.insert_textbox(
            pymupdf.Rect(42, 162, rect.width - 42, 220),
            safe_doc_title,
            fontsize=18, fontname="hebo", color=(0.07, 0.10, 0.16),
        )

        recip = user.name if user else (pkg.user_id.name or 'Authorized Recipient')
        info_lines = [
            f"Authorized Recipient: {recip}",
            f"Organization: {company.name if company else 'Organization'}",
            f"Package Reference: {pkg.pkg_uuid}",
            f"Protected File: {pkg.file_name or safe_doc_title}",
        ]
        y = 228
        for line in info_lines:
            page.insert_text(pymupdf.Point(42, y), line, fontsize=10, fontname="helv", color=(0.25, 0.32, 0.42))
            y += 18

        # Security notice box
        page.draw_rect(pymupdf.Rect(42, 312, rect.width - 42, 458), color=(0.80, 0.84, 0.90), fill=(0.96, 0.97, 0.99))
        notice = (
            "Zero-Password Automatic Protection (Identity & Device Locked):\n\n"
            "This PDF stores zero plaintext document content. Its watermarked content is "
            "encrypted with AES-256-GCM inside this file (attachment: kms_vault_payload.json) and "
            "cryptographically bound to your Bunna KMS user identity and origin download device.\n\n"
            "Click below from your logged-in browser (or upload via KMS -> Open Protected File) "
            "to decrypt automatically with no password. Opening on another device or as another user is denied."
        )
        page.insert_textbox(pymupdf.Rect(56, 324, rect.width - 56, 452), notice, fontsize=9.5, fontname="helv", color=(0.15, 0.20, 0.28))

        # Primary clickable auto-unlock button inside the PDF
        btn_rect = pymupdf.Rect(42, 476, 340, 516)
        page.draw_rect(btn_rect, color=(0.15, 0.39, 0.92), fill=(0.15, 0.39, 0.92))
        page.insert_text(pymupdf.Point(64, 501), "Open Automatically in Bunna KMS Viewer", fontsize=11.5, fontname="hebo", color=(1, 1, 1))
        page.insert_link({"kind": pymupdf.LINK_URI, "from": btn_rect, "uri": viewer_url})

        # Fallback link for manual upload via KMS Protected File Opener
        opener_rect = pymupdf.Rect(42, 532, rect.width - 42, 570)
        page.insert_textbox(
            opener_rect,
            f"Or upload this PDF via KMS -> Open Protected File:\n{opener_url}",
            fontsize=9.5, fontname="helv", color=(0.15, 0.39, 0.92),
        )
        page.insert_link({"kind": pymupdf.LINK_URI, "from": opener_rect, "uri": opener_url})

        # Embed AES-256-GCM encrypted payload inside the PDF attachment table
        pdf_doc.embfile_add(
            "kms_vault_payload.json",
            payload_bytes,
            filename="kms_vault_payload.json",
            desc="Bunna KMS AES-256-GCM Encrypted Document Payload",
        )
        pdf_bytes = pdf_doc.write(
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            owner_pw=secrets.token_hex(16),
            user_pw="",
            permissions=int(pymupdf.PDF_PERM_ACCESSIBILITY),
        )
        pdf_doc.close()
        return pdf_bytes

    def _deliver_protected_download(
        self, res_model, res_id, resource_name, fallback_code, subsystem,
        raw_bytes, src_name, fallback_text, wm_text, company, user, version_label='v1.0',
    ):
        """Shared FR-KMS-014..017 download pipeline for governed documents and digital library items."""
        enc_enabled = bool(company and company.kms_enable_download_encryption)
        wm_active = bool(company and company.kms_enable_download_watermark)
        output_bytes = self._apply_watermark_and_encryption(
            raw_bytes,
            wm_text if wm_active else '',
            encrypt=False,
            company=company,
            filename=src_name,
            title=resource_name,
            fallback_text=fallback_text,
        )

        if enc_enabled:
            ip_addr = request.httprequest.headers.get('X-Forwarded-For') or request.httprequest.remote_addr or ''
            bind_dev = bool(getattr(company, 'kms_bind_download_to_device', True))
            raw_device_token = request.httprequest.cookies.get('kms_device_token') or ''
            is_new_device_cookie = False
            if bind_dev and not raw_device_token:
                raw_device_token = secrets.token_urlsafe(32)
                is_new_device_cookie = True

            pkg, nonce_b64, ciphertext_b64 = request.env['kms.protected.package'].sudo().create_encrypted_package(
                output_bytes,
                user=user,
                company=company,
                res_model=res_model,
                res_id=res_id,
                resource_name=resource_name,
                file_name=src_name,
                ip_address=str(ip_addr),
                device_token=raw_device_token if bind_dev else '',
            )
            kms_base = request.httprequest.url_root.rstrip('/')
            stem = re.sub(r'\.[^./\\]{1,10}$', '', re.sub(r'[\r\n"]+', '_', src_name)) or fallback_code
            container_bytes = self._build_protected_pdf_wrapper(
                pkg, nonce_b64, ciphertext_b64, resource_name, kms_base, company=company, user=user
            )
            dl_filename = f"{stem}_Protected.pdf"

            request.env['kms.lms.audit.log'].log_event(
                action='download',
                subsystem=subsystem,
                res_model=res_model,
                res_id=res_id,
                document_name=resource_name,
                version_label=version_label,
                company_id=company.id,
                details=f"Session & device-bound AES-256-GCM PDF wrapper delivered to {user.name} (pkg={pkg.pkg_uuid}, device_bound={pkg.device_bound}, watermark={wm_active}).",
            )
            resp = Response(container_bytes, headers=[
                ('Content-Type', 'application/pdf'),
                ('Content-Disposition', f'attachment; filename="{dl_filename}"'),
                ('Content-Length', len(container_bytes)),
            ])
            if is_new_device_cookie:
                resp.set_cookie(
                    'kms_device_token',
                    raw_device_token,
                    max_age=365 * 24 * 3600,
                    httponly=True,
                    samesite='Lax',
                )
            return resp

        is_pdf_out = bool(output_bytes and output_bytes.startswith(b'%PDF'))
        filename = self._pdf_download_filename(src_name, fallback_code) if is_pdf_out else (src_name or fallback_code)
        request.env['kms.lms.audit.log'].log_event(
            action='download',
            subsystem=subsystem,
            res_model=res_model,
            res_id=res_id,
            document_name=resource_name,
            version_label=version_label,
            company_id=company.id,
            details=f"Unencrypted watermarked download delivered to {user.name} (watermark={wm_active}, encrypted=False).",
        )
        return Response(output_bytes, headers=[
            ('Content-Type', 'application/pdf' if is_pdf_out else 'application/octet-stream'),
            ('Content-Disposition', f'attachment; filename="{filename}"'),
            ('Content-Length', len(output_bytes)),
        ])

    def _apply_watermark_and_encryption(
        self, raw_bytes, watermark_text='', encrypt=False, company=None, filename='', title='', fallback_text=''
    ):
        """
        FR-KMS-014, FR-KMS-015:
        Converts any supported document (.pdf, .docx, .doc, .xlsx, .pptx, .txt, images) into PDF,
        stamps Bunna Bank logo + policy-ordered watermark onto EVERY page, and applies optional AES-256 encryption.
        """
        if not raw_bytes:
            return raw_bytes
        pdf_bytes = self._convert_to_pdf_bytes(raw_bytes, filename=filename, title=title, fallback_text=fallback_text)
        if not pdf_bytes or not pdf_bytes.startswith(b'%PDF'):
            return pdf_bytes

        output_bytes = pdf_bytes
        logo_bytes = self._get_logo_bytes(company)
        center_logo = self._prepare_logo_variant(logo_bytes, opacity=0.14) if logo_bytes else b''
        footer_logo = self._prepare_logo_variant(logo_bytes, opacity=0.92) if logo_bytes else b''

        try:
            import pymupdf
            pdf_doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
            for page in pdf_doc:
                try:
                    page.wrap_contents()
                except Exception:
                    pass
                rect = page.rect
                cx = rect.x0 + rect.width * 0.5
                cy = rect.y0 + rect.height * 0.5

                # 1. Center semi-transparent Bunna Bank logo on every page (compact)
                if center_logo:
                    logo_w = min(rect.width * 0.16, 92.0)
                    logo_h = logo_w * 0.55
                    logo_rect = pymupdf.Rect(cx - logo_w / 2, cy - logo_h / 2, cx + logo_w / 2, cy + logo_h / 2)
                    try:
                        page.insert_image(logo_rect, stream=center_logo, keep_proportion=True, overlay=True)
                    except Exception as e:
                        _logger.debug("Center logo stamp skipped: %s", e)

                # 2. Single-line inclined diagonal watermark text (35 deg bottom-left -> top-right)
                if watermark_text:
                    single_line = ' '.join(watermark_text.split())
                    theta_deg = 35.0
                    rad = math.radians(theta_deg)
                    max_diag = min(rect.width / math.cos(rad), rect.height / math.sin(rad)) * 0.80
                    fs = 9.0
                    tw_base = pymupdf.get_text_length(single_line, fontname="helv", fontsize=fs)
                    if tw_base > max_diag and tw_base > 0:
                        fs = max(5.2, round(fs * (max_diag / tw_base), 2))
                    tw = pymupdf.get_text_length(single_line, fontname="helv", fontsize=fs)
                    start_pt = pymupdf.Point(
                        cx - (tw / 2.0) * math.cos(rad),
                        cy + (tw / 2.0) * math.sin(rad),
                    )
                    try:
                        page.insert_text(
                            start_pt,
                            single_line,
                            fontsize=fs,
                            fontname="helv",
                            color=(0.64, 0.64, 0.64),
                            morph=(start_pt, pymupdf.Matrix(theta_deg)),
                            overlay=True,
                        )
                    except Exception as e:
                        _logger.debug("Inclined text watermark skipped: %s", e)

                # 3. Compact footer strip on every page: Bunna Logo FIRST, then ordered policy watermark text
                footer_y0 = rect.y1 - 24
                footer_y1 = rect.y1 - 6
                text_x0 = rect.x0 + 24
                if footer_logo:
                    badge_rect = pymupdf.Rect(rect.x0 + 24, footer_y0, rect.x0 + 52, footer_y1)
                    try:
                        page.insert_image(badge_rect, stream=footer_logo, keep_proportion=True, overlay=True)
                        text_x0 = rect.x0 + 58
                    except Exception as e:
                        _logger.debug("Footer logo stamp skipped: %s", e)

                if watermark_text:
                    text_box = pymupdf.Rect(text_x0, footer_y0 + 1, rect.x1 - 24, footer_y1)
                    try:
                        page.insert_textbox(
                            text_box,
                            watermark_text,
                            fontsize=6.5,
                            color=(0.38, 0.16, 0.16),
                            align=pymupdf.TEXT_ALIGN_LEFT,
                            overlay=True,
                        )
                    except Exception:
                        page.insert_text(
                            pymupdf.Point(text_x0, rect.y1 - 12),
                            watermark_text[:135],
                            fontsize=6.5,
                            color=(0.38, 0.16, 0.16),
                            overlay=True,
                        )

            if encrypt:
                owner_pw = secrets.token_hex(16)
                perms = int(pymupdf.PDF_PERM_ACCESSIBILITY | pymupdf.PDF_PERM_PRINT)
                u_pw = encrypt if isinstance(encrypt, str) else ""
                output_bytes = pdf_doc.write(
                    encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw=owner_pw, user_pw=u_pw, permissions=perms
                )
            else:
                output_bytes = pdf_doc.write()
            pdf_doc.close()
            return output_bytes
        except Exception as e:
            _logger.info("PyMuPDF unavailable (%s); applying ReportLab + PyPDF2 watermark.", e)

        # Fallback (and primary when PyMuPDF is not installed): ReportLab + PyPDF2 + PIL
        try:
            import PyPDF2
            from reportlab.pdfgen import canvas as rl_canvas
            from reportlab.lib.utils import ImageReader
            from PIL import Image as PILImage

            center_logo_rl = self._prepare_logo_variant(logo_bytes, opacity=0.10) if logo_bytes else b''
            footer_logo_rl = self._prepare_logo_variant(logo_bytes, opacity=0.88) if logo_bytes else b''

            center_img_reader = None
            center_aspect = 0.55
            if center_logo_rl:
                try:
                    pil_c = PILImage.open(io.BytesIO(center_logo_rl))
                    if pil_c.width:
                        center_aspect = pil_c.height / float(pil_c.width)
                    center_img_reader = ImageReader(io.BytesIO(center_logo_rl))
                except Exception:
                    center_img_reader = None

            footer_img_reader = None
            footer_aspect = 0.55
            if footer_logo_rl:
                try:
                    pil_f = PILImage.open(io.BytesIO(footer_logo_rl))
                    if pil_f.width:
                        footer_aspect = pil_f.height / float(pil_f.width)
                    footer_img_reader = ImageReader(io.BytesIO(footer_logo_rl))
                except Exception:
                    footer_img_reader = None

            reader = PyPDF2.PdfReader(io.BytesIO(pdf_bytes))
            if reader.is_encrypted:
                dec_ok = False
                for candidate_pw in (['', encrypt] if isinstance(encrypt, str) and encrypt else ['']):
                    try:
                        if reader.decrypt(candidate_pw):
                            dec_ok = True
                            break
                    except Exception:
                        continue
                if not dec_ok:
                    raise ValueError("Source PDF is password-protected and could not be decrypted for re-watermarking.")
            writer = PyPDF2.PdfWriter()
            overlay_cache = {}
            single_line = ' '.join((watermark_text or '').split())

            for page in reader.pages:
                w = float(page.mediabox.width or 595.0)
                h = float(page.mediabox.height or 842.0)
                dim_key = (round(w, 1), round(h, 1))
                if dim_key not in overlay_cache:
                    ov_buf = io.BytesIO()
                    c = rl_canvas.Canvas(ov_buf, pagesize=(w, h))

                    # 1. Soft center Bunna Bank logo (non-distracting opacity=0.10)
                    if center_img_reader:
                        logo_w = min(w * 0.22, 130.0)
                        logo_h = logo_w * center_aspect
                        c.drawImage(
                            center_img_reader,
                            (w - logo_w) / 2.0,
                            (h - logo_h) / 2.0,
                            width=logo_w,
                            height=logo_h,
                            mask='auto',
                        )

                    # 2. Centered Bank Stamp Watermark (multi-line stamp box in the middle of the page)
                    if single_line:
                        import textwrap
                        parts = [p.strip() for p in single_line.split('|') if p.strip()]
                        stamp_lines = []
                        if len(parts) >= 4:
                            # Format: Line 1: Name, ID | Line 2: Operating Unit | Line 3: Department | Line 4: Date & Time (one line)
                            stamp_lines.append(parts[0])
                            stamp_lines.append(parts[1])
                            for wrapped in textwrap.wrap(parts[2], width=34):
                                stamp_lines.append(wrapped)
                            stamp_lines.append(parts[-1])
                        else:
                            stamp_lines = textwrap.wrap(single_line, width=34) or [single_line]

                        c.saveState()
                        c.translate(w / 2.0, h / 2.0)
                        c.rotate(18)

                        fs_head = 16.0
                        fs_body = 14.0
                        line_gap = 19.0
                        max_box_w = min(w * 0.68, 360.0)
                        # Scale down slightly only if a single line is still wider than max_box_w
                        widest = max(
                            [c.stringWidth(stamp_lines[0], 'Helvetica-Bold', fs_head)]
                            + [c.stringWidth(ln, 'Helvetica', fs_body) for ln in stamp_lines[1:]]
                        )
                        if widest > (max_box_w - 28.0) and widest > 0:
                            scale = max(0.72, (max_box_w - 28.0) / widest)
                            fs_head = round(fs_head * scale, 2)
                            fs_body = round(fs_body * scale, 2)
                            line_gap = round(line_gap * scale, 2)
                            widest = widest * scale

                        box_w = min(max_box_w, max(widest + 32.0, 210.0))
                        box_h = len(stamp_lines) * line_gap + 22.0

                        # Double-border stamp frame
                        try:
                            c.setStrokeColorRGB(0.32, 0.14, 0.14, alpha=0.34)
                            c.setFillColorRGB(0.32, 0.14, 0.14, alpha=0.36)
                        except TypeError:
                            c.setStrokeColorRGB(0.62, 0.54, 0.54)
                            c.setFillColorRGB(0.62, 0.54, 0.54)

                        c.setLineWidth(1.5)
                        c.roundRect(-box_w / 2.0, -box_h / 2.0, box_w, box_h, 8.0, stroke=1, fill=0)
                        c.setLineWidth(0.6)
                        c.roundRect(-box_w / 2.0 + 3.5, -box_h / 2.0 + 3.5, box_w - 7.0, box_h - 7.0, 6.0, stroke=1, fill=0)

                        top_y = (box_h / 2.0) - 11.0 - (line_gap * 0.72)
                        for idx, ln in enumerate(stamp_lines):
                            if idx == 0:
                                c.setFont('Helvetica-Bold', fs_head)
                            else:
                                c.setFont('Helvetica', fs_body)
                            c.drawCentredString(0, top_y - idx * line_gap, ln)
                        c.restoreState()

                    # 3. Sleek footer strip: hairline + Bunna logo + traceability metadata
                    c.saveState()
                    c.setStrokeColorRGB(0.86, 0.86, 0.88)
                    c.setLineWidth(0.5)
                    c.line(24, 24, w - 24, 24)
                    text_x = 24.0
                    if footer_img_reader:
                        fh = 13.0
                        fw = min(fh / max(footer_aspect, 0.2), 28.0)
                        fh = fw * footer_aspect
                        c.drawImage(
                            footer_img_reader,
                            24.0,
                            9.0 + (13.0 - fh) / 2.0,
                            width=fw,
                            height=fh,
                            mask='auto',
                        )
                        text_x = 24.0 + fw + 6.0
                    if single_line:
                        f_fs = 6.8
                        avail_w = max(w - text_x - 24.0, 120.0)
                        f_sw = c.stringWidth(single_line, 'Helvetica', f_fs)
                        if f_sw > avail_w and f_sw > 0:
                            f_fs = max(4.8, round(f_fs * (avail_w / f_sw), 2))
                        c.setFont('Helvetica', f_fs)
                        c.setFillColorRGB(0.33, 0.11, 0.11)
                        c.drawString(text_x, 12.5, single_line)
                    c.restoreState()

                    c.save()
                    ov_buf.seek(0)
                    overlay_cache[dim_key] = PyPDF2.PdfReader(ov_buf).pages[0]

                page.merge_page(overlay_cache[dim_key])
                writer.add_page(page)

            if encrypt:
                u_pw = encrypt if isinstance(encrypt, str) else ""
                writer.encrypt(user_password=u_pw, owner_password=secrets.token_hex(16), use_128bit=True)
            out_buf = io.BytesIO()
            writer.write(out_buf)
            return out_buf.getvalue()
        except Exception as rl_err:
            _logger.warning("ReportLab + PyPDF2 watermark fallback failed: %s", rl_err)

        return output_bytes

    def _rasterize_pdf_to_protected_html(self, pdf_bytes, title, wm_text='', fallback_text='', allow_download_url='', auto_unlocked_for=''):
        """Rasterize PDF pages into protected HTML images without leaking raw PDF binary to browser plugins."""
        safe_title = html.escape(title or '')
        safe_wm = html.escape(wm_text or '')
        body_parts = []
        if pdf_bytes and pdf_bytes.startswith(b'%PDF'):
            try:
                import pymupdf
                pdf_doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
                for idx, page in enumerate(pdf_doc[:80]):
                    pix = page.get_pixmap(dpi=140, alpha=False)
                    img_b64 = base64.b64encode(pix.tobytes("png")).decode("ascii")
                    body_parts.append(
                        f'<div class="page-wrap"><img src="data:image/png;base64,{img_b64}" alt="Page {idx + 1}" draggable="false"/><div class="page-overlay">{safe_wm}</div></div>'
                    )
                pdf_doc.close()
            except Exception as e:
                _logger.warning("Protected PDF rasterizer failed: %s", e)

        if not body_parts:
            text_content = html.escape(fallback_text or _("Protected document preview."))
            body_parts.append(f'<div class="text-wrap"><pre>{text_content}</pre></div>')

        pages_html = "\n".join(body_parts)
        if auto_unlocked_for:
            right_badge = f'<span class="badge-unlocked">AUTO-DECRYPTED FOR {html.escape(auto_unlocked_for)}</span>'
        elif allow_download_url:
            right_badge = f'<a href="{html.escape(allow_download_url)}" style="color:#fff;background:#0d6efd;padding:6px 12px;border-radius:4px;text-decoration:none;font-size:13px;font-weight:600;">Download Protected Copy</a>'
        else:
            right_badge = '<span class="badge-vo">VIEW-ONLY (DOWNLOAD DISABLED)</span>'
        return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"/><title>{safe_title} - Protected Viewer</title>
<style>
body {{ margin:0; font-family:system-ui,-apple-system,sans-serif; background:#1b2029; color:#fff; user-select:none; -webkit-user-select:none; }}
.topbar {{ position:sticky; top:0; z-index:20; display:flex; align-items:center; justify-content:space-between; padding:10px 18px; background:#11151c; border-bottom:1px solid #303846; }}
.badge-vo {{ background:#b45309; color:#fff; padding:4px 10px; border-radius:4px; font-size:12px; font-weight:600; }}
.badge-unlocked {{ background:#166534; color:#dcfce7; padding:4px 10px; border-radius:4px; font-size:12px; font-weight:600; }}
.wm-banner {{ position:sticky; top:45px; z-index:19; background:#262d38; color:#f0b429; padding:6px 18px; font-size:12px; text-align:center; border-bottom:1px solid #303846; }}
.viewer-body {{ padding:20px; display:flex; flex-direction:column; align-items:center; gap:18px; }}
.page-wrap {{ position:relative; max-width:920px; width:100%; background:#fff; box-shadow:0 4px 20px rgba(0,0,0,0.45); }}
.page-wrap img {{ width:100%; display:block; pointer-events:none; }}
.page-overlay {{ position:absolute; inset:0; pointer-events:all; background:transparent; display:flex; align-items:flex-end; justify-content:center; padding:8px; color:rgba(120,0,0,0.22); font-size:11px; }}
.text-wrap {{ max-width:900px; width:100%; background:#fff; color:#111; padding:28px; border-radius:4px; }}
.text-wrap pre {{ white-space:pre-wrap; word-break:break-word; font-family:inherit; margin:0; line-height:1.5; }}
@media print {{ body {{ display:none !important; }} }}
</style>
<script>
document.addEventListener('contextmenu', e => e.preventDefault());
document.addEventListener('keydown', e => {{
  if ((e.ctrlKey || e.metaKey) && ['s','p','u','c'].includes((e.key || '').toLowerCase())) {{
    e.preventDefault();
  }}
}});
</script></head>
<body>
<div class="topbar"><strong>{safe_title}</strong>{right_badge}</div>
<div class="wm-banner">{safe_wm}</div>
<div class="viewer-body">{pages_html}</div>
</body></html>"""

    def _render_view_only_html(self, title, wm_text, raw_bytes, fallback_text='', company=None, filename='', allow_download_url='', auto_unlocked_for=''):
        """Render rasterized pages in browser without exposing raw unencrypted PDF/DOCX bytes to browser plugins."""
        watermarked_pdf = self._apply_watermark_and_encryption(
            raw_bytes, wm_text, encrypt=False, company=company, filename=filename, title=title, fallback_text=fallback_text
        )
        return self._rasterize_pdf_to_protected_html(
            watermarked_pdf, title, wm_text=wm_text, fallback_text=fallback_text,
            allow_download_url=allow_download_url, auto_unlocked_for=auto_unlocked_for,
        )

    @http.route('/kms/document/view/<int:doc_id>', type='http', auth='user')
    def view_secure_document(self, doc_id, raw_inline=0, **kwargs):
        """Secure browser viewer for governed documents (supports non-downloadable View-Only rendering)."""
        doc = request.env['kms.document'].sudo().browse(doc_id)
        if not doc.exists():
            return request.not_found()

        allowed, reason = doc._check_document_access(user=request.env.user, check_download=False)
        if not allowed:
            request.env['kms.lms.audit.log'].log_event(
                action='denied', subsystem='kms_doc', res_model='kms.document',
                res_id=doc.id, document_name=doc.name, company_id=doc.company_id.id, details=reason,
            )
            return Response(f"Access Denied: {html.escape(reason)}", status=403)

        if doc.state in ('draft', 'review') and doc.active_file:
            file_binary = doc.active_file
        else:
            file_binary = (doc.current_version_id and doc.current_version_id.file_binary) or doc.active_file
        if not file_binary:
            return request.not_found()

        raw_bytes = base64.b64decode(file_binary)
        company = doc.company_id or request.env.company
        wm_text = self._build_watermark_text(
            company, doc.classification_id.name if doc.classification_id else 'GOVERNED', doc.name, request.env.user
        )

        # Enforce View-Only rasterized viewer whenever download is restricted
        can_dl, _dl_reason = doc._check_document_access(user=request.env.user, check_download=True)
        if not can_dl:
            if str(raw_inline) == '1':
                request.env['kms.lms.audit.log'].log_event(
                    action='denied', subsystem='kms_doc', res_model='kms.document',
                    res_id=doc.id, document_name=doc.name, company_id=company.id,
                    details="Blocked unencrypted raw inline PDF request.",
                )
                return Response("Access Denied: Raw unencrypted PDF stream is disabled by security policy.", status=403)
            request.env['kms.lms.audit.log'].log_event(
                action='view', subsystem='kms_doc', res_model='kms.document',
                res_id=doc.id, document_name=doc.name, version_label=doc.current_version_number or 'Draft',
                company_id=company.id,
                details="Opened secure rasterized browser viewer.",
            )
            page_html = self._render_view_only_html(
                doc.name, wm_text, raw_bytes, fallback_text=doc.extracted_text or doc.summary,
                company=company, filename=doc.active_file_name or doc.name,
                allow_download_url=(f"/kms/document/download/{doc.id}" if can_dl else ''),
            )
            return Response(page_html, headers=[('Content-Type', 'text/html; charset=utf-8'), ('Cache-Control', 'no-store')])

        if str(raw_inline) == '1':
            rendered_pdf = self._apply_watermark_and_encryption(
                raw_bytes,
                wm_text if company.kms_enable_download_watermark else '',
                encrypt=False,
                company=company,
                filename=doc.active_file_name or doc.name,
                title=doc.name,
                fallback_text=doc.extracted_text or doc.summary,
            )
            headers = [
                ('Content-Type', 'application/pdf'),
                ('Content-Disposition', 'inline'),
                ('X-Content-Type-Options', 'nosniff'),
                ('Content-Length', len(rendered_pdf)),
            ]
            return Response(rendered_pdf, headers=headers)

        request.env['kms.lms.audit.log'].log_event(
            action='view', subsystem='kms_doc', res_model='kms.document',
            res_id=doc.id, document_name=doc.name, version_label=doc.current_version_number or 'Draft',
            company_id=company.id, details="Opened standard secure viewer.")

        embed = str(kwargs.get('embed', '0')) == '1'
        safe_title = html.escape(doc.name or '')
        safe_wm = html.escape(wm_text)
        download_btn = f'<a href="/kms/document/download/{doc.id}" style="color:#fff;background:#0d6efd;padding:6px 12px;border-radius:4px;text-decoration:none;font-size:13px;">Download Protected PDF</a>'
        viewer_src = f"/kms/document/view/{doc.id}?raw_inline=1#toolbar=0&navpanes=0"
        topbar_html = '' if embed else f'<div class="topbar"><strong>{safe_title}</strong><div>{download_btn}</div></div>'
        iframe_h = 'calc(100vh - 30px)' if embed else 'calc(100vh - 82px)'
        page_html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"/><title>{safe_title} - Secure Viewer</title>
<style>
body {{ margin:0; font-family:system-ui,-apple-system,sans-serif; background:#1f242d; color:#fff; user-select:none; }}
.topbar {{ display:flex; align-items:center; justify-content:space-between; padding:10px 18px; background:#151921; border-bottom:1px solid #303846; }}
.wm-banner {{ background:#262d38; color:#f0b429; padding:5px 18px; font-size:12px; text-align:center; border-bottom:1px solid #303846; }}
iframe {{ width:100%; height:{iframe_h}; border:none; background:#fff; }}
@media print {{ body {{ display:none !important; }} }}
</style></head>
<body oncontextmenu="return false;">
{topbar_html}
<div class="wm-banner">{safe_wm}</div>
<iframe src="{viewer_src}"></iframe>
</body></html>"""
        return Response(page_html, headers=[('Content-Type', 'text/html; charset=utf-8')])

    @http.route('/kms/document/version/view/<int:ver_id>', type='http', auth='user')
    def view_document_version_snapshot(self, ver_id, raw_inline=0, **kwargs):
        """KMS #1: Allow Admin/HR/KMLID/Owner/Reviewer to inspect what any previous or current version looked like."""
        ver = request.env['kms.document.version'].sudo().browse(ver_id)
        if not ver.exists() or not ver.file_binary:
            return request.not_found()
        doc = ver.document_id
        user = request.env.user
        is_priv = (
            user._is_superuser()
            or user.has_group('base.group_system')
            or user.has_group('bunna_kms_lms.group_kms_lms_content_owner')
            or user.has_group('bunna_kms_lms.group_kms_lms_kmlid')
            or user.has_group('bunna_kms_lms.group_kms_lms_manager')
            or user.has_group('bunna_kms_lms.group_kms_lms_auditor')
            or user == doc.author_id
            or user == doc.reviewer_id
        )
        if not is_priv:
            return Response("Access Denied: Only Administrators, HR/KM Reviewers, or Content Owners can inspect version history.", status=403)
        raw_bytes = base64.b64decode(ver.file_binary)
        company = doc.company_id or request.env.company
        wm_text = self._build_watermark_text(
            company, f"{doc.classification_id.name if doc.classification_id else 'GOVERNED'} [{ver.version_number}]",
            doc.name, user,
        )
        if str(raw_inline) == '1':
            rendered_pdf = self._apply_watermark_and_encryption(
                raw_bytes, wm_text, encrypt=False, company=company,
                filename=ver.file_name or doc.name, title=f"{doc.name} ({ver.version_number})",
                fallback_text=ver.change_summary or doc.summary,
            )
            return Response(rendered_pdf, headers=[('Content-Type', 'application/pdf'), ('Content-Disposition', 'inline'), ('Content-Length', len(rendered_pdf))])
        page_html = self._render_view_only_html(
            f"{doc.name} — {ver.version_number} ({ver.state})",
            wm_text, raw_bytes, fallback_text=ver.change_summary or doc.summary,
            company=company, filename=ver.file_name or doc.name,
        )
        return Response(page_html, headers=[('Content-Type', 'text/html; charset=utf-8'), ('Cache-Control', 'no-store')])

    @http.route('/kms/document/version/download/<int:ver_id>', type='http', auth='user', methods=['GET', 'POST'])
    def download_version_snapshot(self, ver_id, dl_token='', **kwargs):
        """Access-verified, watermarked (and optionally encrypted) download for a specific document version."""
        ver = request.env['kms.document.version'].sudo().browse(ver_id)
        if not ver.exists() or not ver.file_binary:
            return request.not_found()
        doc = ver.document_id
        user = request.env.user
        is_priv = ver.with_user(user)._is_privileged_version_user()
        if not is_priv and ver != doc.current_version_id:
            request.env['kms.lms.audit.log'].log_event(
                action='denied',
                subsystem='kms_doc',
                res_model='kms.document',
                res_id=doc.id,
                document_name=doc.name,
                version_label=ver.version_number or 'v1.0',
                company_id=doc.company_id.id,
                details='Unauthorized attempt to download historical document version.',
            )
            return Response("Access Denied: Only Administrators, HR/KM Reviewers, or Content Owners can download historical document versions.", status=403)
        return self._serve_document_download(
            doc,
            ver.file_binary,
            ver.file_name or f"{doc.document_code}_{ver.version_number}",
            version_label=ver.version_number or 'v1.0',
            version_id=ver.id,
            dl_token=dl_token,
            fallback_text=ver.change_summary or doc.extracted_text or doc.summary,
            **kwargs,
        )

    @http.route('/kms/document/download/<int:doc_id>', type='http', auth='user', methods=['GET', 'POST'])
    def download_watermarked_document(self, doc_id, dl_token='', **kwargs):
        """
        KMS #2: Access-verified download.
        If document.is_encrypted is True, requires user-set PDF open password (via wizard token or web prompt)
        and locks the PDF with AES-256 user_pw. If False, delivers unencrypted watermarked PDF.
        """
        doc = request.env['kms.document'].sudo().browse(doc_id)
        if not doc.exists():
            return request.not_found()

        if doc.state in ('draft', 'review') and doc.active_file:
            file_binary = doc.active_file
            src_name = doc.active_file_name or f"{doc.document_code}_{doc.name}"
        else:
            file_binary = (doc.current_version_id and doc.current_version_id.file_binary) or doc.active_file
            src_name = (doc.current_version_id and doc.current_version_id.file_name) or doc.active_file_name or f"{doc.document_code}_{doc.name}"
        if not file_binary:
            return request.not_found()

        return self._serve_document_download(
            doc,
            file_binary,
            src_name,
            version_label=doc.current_version_number or 'v1.0',
            dl_token=dl_token,
            fallback_text=doc.extracted_text or doc.summary,
            **kwargs,
        )

    def _serve_document_download(self, doc, file_binary, src_name, version_label='v1.0', version_id=None, dl_token='', fallback_text='', **kwargs):
        """Shared download pipeline enforcing ACLs, optional password encryption, dynamic watermarking, and audit logging."""
        allowed, reason = doc._check_document_access(user=request.env.user, check_download=True)
        if not allowed:
            request.env['kms.lms.audit.log'].log_event(
                action='denied',
                subsystem='kms_doc',
                res_model='kms.document',
                res_id=doc.id,
                document_name=doc.name,
                version_label=version_label,
                company_id=doc.company_id.id,
                details=reason,
            )
            return Response(f"Access Denied: {html.escape(reason)}", status=403)

        action_url = f'/kms/document/version/download/{version_id}' if version_id else f'/kms/document/download/{doc.id}'
        user_pw = ''
        if doc.is_encrypted:
            if dl_token:
                tok_domain = [
                    ('token', '=', dl_token),
                    ('document_id', '=', doc.id),
                    ('user_id', '=', request.env.user.id),
                ]
                if version_id:
                    tok_domain.append(('version_id', '=', version_id))
                tok = request.env['kms.document.download.token'].sudo().search(tok_domain, limit=1)
                if tok:
                    user_pw = tok.pdf_password
            elif request.httprequest.method == 'POST':
                pw1 = kwargs.get('pdf_password', '')
                pw2 = kwargs.get('confirm_password', '')
                err = ''
                if not pw1 or len(pw1) < 4:
                    err = 'Password must be at least 4 characters long.'
                elif pw1 != pw2:
                    err = 'Passwords do not match.'
                if err:
                    csrf_val = html.escape(request.csrf_token())
                    return Response(self._render_password_prompt_html(doc.name, err, csrf_val, action_url=action_url), headers=[('Content-Type', 'text/html; charset=utf-8')])
                user_pw = pw1

            if not user_pw:
                csrf_val = html.escape(request.csrf_token())
                return Response(self._render_password_prompt_html(doc.name, '', csrf_val, action_url=action_url), headers=[('Content-Type', 'text/html; charset=utf-8')])

        raw_bytes = base64.b64decode(file_binary)
        company = doc.company_id or request.env.company
        wm_text = self._build_watermark_text(
            company, doc.classification_id.name if doc.classification_id else 'CONTROLLED', doc.name, request.env.user
        )
        wm_active = bool(company and company.kms_enable_download_watermark)
        output_bytes = self._apply_watermark_and_encryption(
            raw_bytes,
            wm_text if wm_active else '',
            encrypt=user_pw if doc.is_encrypted else False,
            company=company,
            filename=src_name,
            title=doc.name,
            fallback_text=fallback_text,
        )
        is_pdf_out = bool(output_bytes and output_bytes.startswith(b'%PDF'))
        filename = self._pdf_download_filename(src_name, doc.document_code or f'doc_{doc.id}') if is_pdf_out else src_name
        doc.sudo().write({'download_count': doc.download_count + 1})
        request.env['kms.lms.audit.log'].log_event(
            action='download',
            subsystem='kms_doc',
            res_model='kms.document',
            res_id=doc.id,
            document_name=doc.name,
            version_label=version_label or doc.current_version_number or 'v1.0',
            company_id=company.id,
            details=f"Downloaded by {request.env.user.name} (encrypted={bool(doc.is_encrypted)}, watermark={wm_active}, version={version_label}).",
        )
        return Response(output_bytes, headers=[
            ('Content-Type', 'application/pdf' if is_pdf_out else 'application/octet-stream'),
            ('Content-Disposition', f'attachment; filename="{filename}"'),
            ('Content-Length', len(output_bytes)),
        ])

    def _render_password_prompt_html(self, doc_title, error_msg, csrf_val, action_url=''):
        err_html = f'<div class="err">{html.escape(error_msg)}</div>' if error_msg else ''
        return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"/><title>Set Download Password - {html.escape(doc_title)}</title>
<style>
body {{ margin:0; font-family:system-ui,-apple-system,sans-serif; background:#0f172a; color:#e2e8f0; display:flex; align-items:center; justify-content:center; min-height:100vh; }}
.card {{ max-width:440px; width:100%; background:#1e293b; border:1px solid #334155; border-radius:10px; padding:28px; box-shadow:0 12px 32px rgba(0,0,0,0.45); }}
h2 {{ margin:0 0 8px 0; font-size:19px; }}
p {{ font-size:13.5px; color:#cbd5e1; line-height:1.5; }}
.err {{ background:#7f1d1d; color:#fecaca; border:1px solid #ef4444; padding:10px; border-radius:6px; font-size:13px; margin-bottom:12px; }}
label {{ display:block; font-size:13px; margin-top:10px; color:#cbd5e1; }}
input[type=password] {{ width:100%; padding:10px; margin-top:5px; background:#0f172a; border:1px solid #475569; border-radius:6px; color:#fff; box-sizing:border-box; }}
button {{ margin-top:18px; background:#2563eb; color:#fff; border:none; padding:10px 18px; border-radius:6px; font-size:14px; font-weight:600; cursor:pointer; width:100%; }}
</style></head>
<body><div class="card">
  <h2>Set Password to Download</h2>
  <p>Document <b>{html.escape(doc_title)}</b> requires encryption. Set an open password that will be asked whenever anyone opens the downloaded PDF.</p>
  {err_html}
  <form method="POST"{f' action="{html.escape(action_url)}"' if action_url else ''}>
    <input type="hidden" name="csrf_token" value="{csrf_val}"/>
    <label>Open Password (min 4 characters)</label>
    <input type="password" name="pdf_password" required="required" minlength="4" autofocus="autofocus"/>
    <label>Confirm Password</label>
    <input type="password" name="confirm_password" required="required" minlength="4"/>
    <button type="submit">Encrypt &amp; Download PDF</button>
  </form>
</div></body></html>"""

    @http.route('/kms/library/view/<int:lib_id>', type='http', auth='user')
    def view_library_material(self, lib_id, raw_inline=0, **kwargs):
        lib = request.env['kms.digital.library'].sudo().browse(lib_id)
        if not lib.exists():
            return request.not_found()

        allowed, reason = lib._check_library_access(user=request.env.user, check_download=False)
        if not allowed:
            request.env['kms.lms.audit.log'].log_event(
                action='denied', subsystem='kms_lib', res_model='kms.digital.library',
                res_id=lib.id, document_name=lib.title, company_id=lib.company_id.id, details=reason,
            )
            return Response(f"Access Denied: {html.escape(reason)}", status=403)

        if not lib.file_binary:
            if lib.external_url:
                return request.redirect(lib.external_url)
            return request.not_found()

        raw_bytes = base64.b64decode(lib.file_binary)
        company = lib.company_id or request.env.company
        wm_text = self._build_watermark_text(company, 'DIGITAL LIBRARY', lib.title, request.env.user)
        can_dl_lib, _dl_reason = lib._check_library_access(user=request.env.user, check_download=True)
        if lib.view_only or not can_dl_lib:
            if str(raw_inline) == '1':
                return Response("Access Denied: Raw unencrypted PDF stream is disabled.", status=403)
            page_html = self._render_view_only_html(
                lib.title, wm_text, raw_bytes, fallback_text=lib.extracted_text or lib.abstract,
                company=company, filename=lib.file_name or lib.title,
                allow_download_url='',
            )
            return Response(page_html, headers=[('Content-Type', 'text/html; charset=utf-8'), ('Cache-Control', 'no-store')])

        if str(raw_inline) == '1':
            rendered_pdf = self._apply_watermark_and_encryption(
                raw_bytes,
                wm_text if company.kms_enable_download_watermark else '',
                encrypt=False,
                company=company,
                filename=lib.file_name or lib.title,
                title=lib.title,
                fallback_text=lib.extracted_text or lib.abstract,
            )
            headers = [
                ('Content-Type', 'application/pdf'),
                ('Content-Disposition', 'inline'),
                ('Content-Length', len(rendered_pdf)),
            ]
            return Response(rendered_pdf, headers=headers)

        safe_title = html.escape(lib.title or '')
        wm_text = html.escape(wm_text)
        dl_btn = f'<a href="/kms/library/download/{lib.id}" style="color:#fff;background:#0d6efd;padding:6px 12px;border-radius:4px;text-decoration:none;font-size:13px;">Download Protected PDF</a>'
        page_html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"/><title>{safe_title}</title>
<style>
body {{ margin:0; font-family:system-ui,-apple-system,sans-serif; background:#1f242d; color:#fff; user-select:none; }}
.topbar {{ display:flex; align-items:center; justify-content:space-between; padding:10px 18px; background:#151921; border-bottom:1px solid #303846; }}
.wm-banner {{ background:#262d38; color:#93c5fd; padding:5px 18px; font-size:12px; text-align:center; border-bottom:1px solid #303846; }}
iframe {{ width:100%; height:calc(100vh - 82px); border:none; background:#fff; }}
</style></head>
<body oncontextmenu="return false;">
<div class="topbar"><strong>{safe_title}</strong><div>{dl_btn}</div></div>
<div class="wm-banner">{wm_text}</div>
<iframe src="/kms/library/view/{lib.id}?raw_inline=1#toolbar=0"></iframe>
</body></html>"""
        return Response(page_html, headers=[('Content-Type', 'text/html; charset=utf-8')])

    @http.route('/kms/library/download/<int:lib_id>', type='http', auth='user', methods=['GET', 'POST'])
    def download_library_material(self, lib_id, dl_token='', **kwargs):
        lib = request.env['kms.digital.library'].sudo().browse(lib_id)
        if not lib.exists() or not lib.file_binary:
            return request.not_found()

        allowed, reason = lib._check_library_access(user=request.env.user, check_download=True)
        if not allowed:
            request.env['kms.lms.audit.log'].log_event(
                action='denied', subsystem='kms_lib', res_model='kms.digital.library',
                res_id=lib.id, document_name=lib.title, company_id=lib.company_id.id, details=reason,
            )
            return Response(f"Access Denied: {html.escape(reason)}", status=403)

        user_pw = ''
        if lib.is_encrypted:
            action_url = f'/kms/library/download/{lib.id}'
            if dl_token:
                tok = request.env['kms.document.download.token'].sudo().search([
                    ('token', '=', dl_token),
                    ('library_id', '=', lib.id),
                    ('user_id', '=', request.env.user.id),
                ], limit=1)
                if tok:
                    user_pw = tok.pdf_password
            elif request.httprequest.method == 'POST':
                pw1 = kwargs.get('pdf_password', '')
                pw2 = kwargs.get('confirm_password', '')
                err = ''
                if not pw1 or len(pw1) < 4:
                    err = 'Password must be at least 4 characters long.'
                elif pw1 != pw2:
                    err = 'Passwords do not match.'
                if err:
                    csrf_val = html.escape(request.csrf_token())
                    return Response(self._render_password_prompt_html(lib.title, err, csrf_val, action_url=action_url), headers=[('Content-Type', 'text/html; charset=utf-8')])
                user_pw = pw1
            if not user_pw:
                csrf_val = html.escape(request.csrf_token())
                return Response(self._render_password_prompt_html(lib.title, '', csrf_val, action_url=action_url), headers=[('Content-Type', 'text/html; charset=utf-8')])

        raw_bytes = base64.b64decode(lib.file_binary)
        company = lib.company_id or request.env.company
        wm_text = self._build_watermark_text(company, 'DIGITAL LIBRARY', lib.title, request.env.user)
        src_name = lib.file_name or lib.title
        wm_active = bool(company and company.kms_enable_download_watermark)
        output_bytes = self._apply_watermark_and_encryption(
            raw_bytes,
            wm_text if wm_active else '',
            encrypt=user_pw if lib.is_encrypted else False,
            company=company,
            filename=src_name,
            title=lib.title,
            fallback_text=lib.extracted_text or lib.abstract,
        )
        is_pdf_out = bool(output_bytes and output_bytes.startswith(b'%PDF'))
        filename = self._pdf_download_filename(src_name, f'library_{lib.id}') if is_pdf_out else src_name
        lib.sudo().write({'download_count': lib.download_count + 1})
        request.env['kms.lms.audit.log'].log_event(
            action='download',
            subsystem='kms_lib',
            res_model='kms.digital.library',
            res_id=lib.id,
            document_name=lib.title,
            company_id=company.id,
            details=f"Digital library material downloaded by {request.env.user.name}.",
        )
        return Response(output_bytes, headers=[
            ('Content-Type', 'application/pdf' if is_pdf_out else 'application/octet-stream'),
            ('Content-Disposition', f'attachment; filename="{filename}"'),
            ('Content-Length', len(output_bytes)),
        ])

    @http.route('/lms/video/stream/<int:video_id>', type='http', auth='user')
    def stream_internal_video(self, video_id, quality=None, **kwargs):
        """
        FR-LMS-004, FR-LMS-005: Internal Video Hosting with adaptive-bitrate rendition support and HTTP Range streaming.
        """
        asset = request.env['lms.video.asset'].sudo().browse(video_id)
        if not asset.exists() or not asset.video_file:
            return request.not_found()

        if asset.company_id and request.env.user.company_ids and asset.company_id not in request.env.user.company_ids and not request.env.user.has_group('base.group_system'):
            return Response("Access Denied", status=403)

        binary_data, _fname = asset.get_stream_binary(quality=quality)
        raw_bytes = base64.b64decode(binary_data)
        file_size = len(raw_bytes)
        range_header = request.httprequest.headers.get('Range', None)

        request.env['kms.lms.audit.log'].log_event(
            action='stream_video',
            subsystem='lms_course',
            res_model='lms.video.asset',
            res_id=asset.id,
            document_name=asset.name,
            company_id=asset.company_id.id,
            details=f"Video stream chunk ({quality or asset.resolution}) requested by {request.env.user.name}."
        )

        if not range_header:
            return Response(raw_bytes, headers=[
                ('Content-Type', 'video/mp4'),
                ('Content-Length', file_size),
                ('Accept-Ranges', 'bytes'),
                ('Cache-Control', 'no-store'),
            ])

        try:
            byte_range = range_header.split('=')[1]
            start_str, end_str = byte_range.split('-')
            start = int(start_str) if start_str else 0
            end = int(end_str) if end_str else file_size - 1
            if end >= file_size:
                end = file_size - 1
            chunk_length = (end - start) + 1
            chunk_data = raw_bytes[start:end + 1]
            return Response(chunk_data, status=206, headers=[
                ('Content-Type', 'video/mp4'),
                ('Content-Range', f'bytes {start}-{end}/{file_size}'),
                ('Content-Length', chunk_length),
                ('Accept-Ranges', 'bytes'),
                ('Cache-Control', 'no-store'),
            ])
        except Exception:
            return Response(raw_bytes, headers=[('Content-Type', 'video/mp4')])

    @http.route('/lms/lesson/progress', type='jsonrpc', auth='user')
    def update_lesson_progress(self, enrollment_id, lesson_id, current_seconds=0, completed=False, **kwargs):
        """
        FR-LMS-007, FR-LMS-008, FR-LMS-009:
        Server-side anti-skip enforcement, continuous watch validation, resume persistence,
        and sequential lesson completion.
        """
        enrollment = request.env['lms.enrollment'].browse(int(enrollment_id))
        lesson = request.env['lms.lesson'].browse(int(lesson_id))
        if not enrollment.exists() or not lesson.exists():
            return {'ok': False, 'error': 'Invalid enrollment or lesson.'}

        emp = request.env.user.employee_id or request.env['hr.employee'].sudo().search([('user_id', '=', request.env.user.id)], limit=1)
        if not request.env.user.has_group('bunna_kms_lms.group_kms_lms_manager') and (not emp or enrollment.employee_id != emp):
            return {'ok': False, 'error': 'Access denied.'}

        expected_duration = lesson.video_asset_id._effective_duration_seconds() if lesson.video_asset_id else (lesson.duration_minutes * 60)
        client_dur = float(kwargs.get('video_duration') or 0)
        if lesson.video_asset_id and lesson.video_asset_id.duration_seconds == 300 and client_dur >= 1:
            rounded_dur = max(1, int(round(client_dur)))
            lesson.video_asset_id.sudo().write({'duration_seconds': rounded_dur})
            expected_duration = rounded_dur

        sec = max(0, int(current_seconds or 0))
        company = enrollment.company_id or request.env.company
        anti_skip = bool(company.lms_enforce_anti_skip and not lesson.can_skip)

        if anti_skip:
            allowed_ceiling = (enrollment.max_watched_seconds or 0) + 12
            if sec > allowed_ceiling:
                return {
                    'ok': False,
                    'blocked_skip': True,
                    'max_watched_seconds': enrollment.max_watched_seconds,
                    'error': 'Fast-forward / skipping is disabled for protected video lessons.',
                }

        new_max = max(enrollment.max_watched_seconds or 0, sec)
        vals = {
            'last_video_seconds': sec,
            'max_watched_seconds': new_max,
            'total_watch_seconds': (enrollment.total_watch_seconds or 0) + 10,
        }
        if enrollment.state == 'enrolled':
            vals['state'] = 'in_progress'
        enrollment.sudo().write(vals)
        if lesson.video_asset_id:
            request.env['lms.video.watch.progress'].record_progress(
                lesson.video_asset_id.id, request.env.user.id, sec, anti_skip=anti_skip,
            )

        next_action = False
        if completed:
            already_completed = lesson in enrollment.completed_lesson_ids
            if anti_skip and lesson.lesson_type == 'video' and not already_completed:
                if expected_duration > 0 and new_max < int(expected_duration * 0.90):
                    return {
                        'ok': False,
                        'error': (
                            f"Please watch at least 90% of the video before completing this lesson "
                            f"({new_max} / {expected_duration} sec recorded)."
                        ),
                        'max_watched_seconds': new_max,
                    }
            if not already_completed:
                enrollment.record_lesson_completion(lesson.id)
            next_action = enrollment._post_completion_next_action(lesson)

        return {
            'ok': True,
            'progress_percentage': enrollment.progress_percentage,
            'max_watched_seconds': enrollment.max_watched_seconds,
            'last_video_seconds': enrollment.last_video_seconds,
            'state': enrollment.state,
            'current_lesson_id': enrollment.current_lesson_id.id if enrollment.current_lesson_id else False,
            'video_duration': expected_duration,
            'next_action': next_action,
        }

    @http.route('/lms/assessment/violation', type='jsonrpc', auth='user')
    def report_assessment_violation(self, attempt_id, violation_type='tab_switch', question_id=False, device_info='', **kwargs):
        """FR-LMS-024..026: Immediate server-side disqualification when tab-switch, blur, or copy violation is detected."""
        attempt = request.env['lms.assessment.attempt'].sudo().browse(int(attempt_id))
        if not attempt.exists():
            return {'ok': False, 'error': 'Attempt not found.'}
        emp = request.env.user.employee_id or request.env['hr.employee'].sudo().search([('user_id', '=', request.env.user.id)], limit=1)
        if not emp or attempt.employee_id != emp:
            return {'ok': False, 'error': 'Unauthorized attempt user.'}
        attempt.action_record_violation(
            violation_type=violation_type,
            question_id=int(question_id) if question_id else False,
            device_info=device_info,
        )
        return {'ok': True, 'state': attempt.state}

    @http.route('/kms/video/progress', type='http', auth='user', methods=['POST'], csrf=False)
    def save_shared_video_progress(self, **kwargs):
        """Persist per-user video resume position & max-watched timestamp (supports fetch & sendBeacon)."""
        try:
            raw_body = request.httprequest.get_data(as_text=True) or '{}'
            payload = json.loads(raw_body)
        except Exception:
            payload = dict(kwargs or {})

        video_id = int(payload.get('video_id') or 0)
        current_seconds = float(payload.get('current_seconds') or 0.0)
        enrollment_id = int(payload.get('enrollment_id') or 0)
        lesson_id = int(payload.get('lesson_id') or 0)

        company = request.env.company
        anti_skip = bool(company.lms_enforce_anti_skip)

        if enrollment_id and lesson_id:
            enr = request.env['lms.enrollment'].browse(enrollment_id)
            les = request.env['lms.lesson'].browse(lesson_id)
            if enr.exists() and les.exists():
                enr_company = enr.company_id or company
                anti_skip = bool(enr_company.lms_enforce_anti_skip and not les.can_skip)
                res_enr = self.update_lesson_progress(enrollment_id, lesson_id, current_seconds=current_seconds, completed=False)
                if video_id:
                    request.env['lms.video.watch.progress'].record_progress(video_id, request.env.user.id, current_seconds, anti_skip=anti_skip)
                return Response(json.dumps(res_enr), headers=[('Content-Type', 'application/json')])

        if not video_id:
            return Response(json.dumps({'ok': False, 'error': 'Missing video_id'}), status=400, headers=[('Content-Type', 'application/json')])

        res = request.env['lms.video.watch.progress'].record_progress(
            video_id, request.env.user.id, current_seconds, anti_skip=anti_skip,
        )
        return Response(json.dumps(res), headers=[('Content-Type', 'application/json')])

    @http.route('/kms_lms/video/open/<int:video_id>', type='http', auth='user')
    def route_shared_video_link(self, video_id, source='kms', enrollment_id=None, **kwargs):
        """
        FR-KMS-010 & FR-LMS-010: Single video repository router.
        Routes to protected KMS video viewer (from Library/Document) or LMS enrollment player (from Course).
        """
        asset = request.env['lms.video.asset'].sudo().browse(video_id)
        if not asset.exists() or not asset.video_file:
            return request.not_found()

        user = request.env.user
        company = asset.company_id or request.env.company
        if company and user.company_ids and company not in user.company_ids and not user.has_group('base.group_system'):
            request.env['kms.lms.audit.log'].log_event(
                action='denied', subsystem='kms_lib', res_model='lms.video.asset',
                res_id=asset.id, document_name=asset.name, company_id=company.id,
                details="Cross-company video access denied.",
            )
            return Response("Access Denied: Organization restriction.", status=403)

        if source == 'lms':
            if asset.usage_scope == 'kms':
                request.env['kms.lms.audit.log'].log_event(
                    action='denied', subsystem='lms_course', res_model='lms.video.asset',
                    res_id=asset.id, document_name=asset.name, company_id=company.id,
                    details="Video is scoped strictly to KMS and not permitted in LMS player.",
                )
                return Response("Access Denied: Video not scoped for LMS.", status=403)
            if enrollment_id:
                return request.redirect(f'/odoo/lms.enrollment/{int(enrollment_id)}')
        else:
            if asset.usage_scope == 'lms':
                request.env['kms.lms.audit.log'].log_event(
                    action='denied', subsystem='kms_lib', res_model='lms.video.asset',
                    res_id=asset.id, document_name=asset.name, company_id=company.id,
                    details="Video is scoped strictly to LMS courses and cannot open in KMS viewer.",
                )
                return Response("Access Denied: Video is restricted to LMS Course enrollment.", status=403)

        wm_text = html.escape(self._build_watermark_text(company, 'VIDEO STREAM', asset.name, user))
        safe_title = html.escape(asset.name or '')
        enforce_anti_skip = bool(company and company.lms_enforce_anti_skip)
        video_controls_attr = '' if enforce_anti_skip else 'controls controlsList="nodownload"'
        saved_prog = request.env['lms.video.watch.progress'].get_user_progress(asset.id, user.id)
        resume_sec = float(saved_prog.get('last_seconds') or 0.0)
        max_sec = max(float(saved_prog.get('max_watched_seconds') or 0.0), resume_sec)

        warn_div = '<div id="kmsSkipWarn" class="warn"></div>' if enforce_anti_skip else ''
        locked_bar_html = """
  <div id="kmsLockedBar" class="locked-bar">
    <button type="button" id="kmsBtnPlay" class="lbtn">▶ Play</button>
    <button type="button" id="kmsBtnRew" class="lbtn" title="Rewind 10s">⏪ -10s</button>
    <div id="kmsTrack" class="track" title="Watched progress (you may seek backward only)">
      <div id="kmsTrackMax" class="track-max"></div>
      <div id="kmsTrackCur" class="track-cur"></div>
    </div>
    <span id="kmsTime" class="time-lbl">0:00 / 0:00</span>
    <button type="button" id="kmsBtnMute" class="lbtn" title="Mute / Unmute">🔊</button>
    <button type="button" id="kmsBtnFs" class="lbtn" title="Fullscreen">⛶</button>
    <span class="lock-tag">🔒 1x Sequential Mode</span>
  </div>""" if enforce_anti_skip else ''
        anti_skip_flag = 'true' if enforce_anti_skip else 'false'
        video_player_script = f"""
<script>
(function() {{
  var vid = document.getElementById('kmsStreamVideo');
  var warn = document.getElementById('kmsSkipWarn');
  var badge = document.getElementById('kmsResumeBadge');
  var btnPlay = document.getElementById('kmsBtnPlay');
  var btnRew = document.getElementById('kmsBtnRew');
  var track = document.getElementById('kmsTrack');
  var trackMax = document.getElementById('kmsTrackMax');
  var trackCur = document.getElementById('kmsTrackCur');
  var timeLbl = document.getElementById('kmsTime');
  var btnMute = document.getElementById('kmsBtnMute');
  var btnFs = document.getElementById('kmsBtnFs');
  if (!vid) return;
  var enforceAntiSkip = {anti_skip_flag};
  var maxWatched = {max_sec:.2f};
  var resumeAt = {resume_sec:.2f};
  var resumed = false;
  var lastSavedAt = 0;
  var lastWallMs = Date.now();

  function fmt(sec) {{
    sec = Math.max(0, Math.floor(sec || 0));
    var m = Math.floor(sec / 60);
    var s = sec % 60;
    return m + ':' + (s < 10 ? '0' : '') + s;
  }}
  function refreshUi() {{
    var dur = vid.duration || 0;
    var cur = vid.currentTime || 0;
    if (btnPlay) btnPlay.textContent = vid.paused ? '▶ Play' : '⏸ Pause';
    if (btnMute) btnMute.textContent = vid.muted ? '🔇' : '🔊';
    if (timeLbl) timeLbl.textContent = fmt(cur) + ' / ' + fmt(dur);
    if (dur > 0) {{
      if (trackMax) trackMax.style.width = Math.min(100, (Math.max(maxWatched, cur) / dur) * 100) + '%';
      if (trackCur) trackCur.style.width = Math.min(100, (cur / dur) * 100) + '%';
    }}
  }}
  function showWarn(msg) {{
    if (!warn) return;
    warn.textContent = msg;
    warn.style.display = 'block';
    clearTimeout(warn._t);
    warn._t = setTimeout(function() {{ warn.style.display = 'none'; }}, 3500);
  }}
  function lockRate() {{
    if (!enforceAntiSkip) return;
    if (vid.playbackRate !== 1.0) {{
      vid.playbackRate = 1.0;
      showWarn('Fast-forward playback speed is disabled. Normal 1x streaming enforced.');
    }}
    if (vid.defaultPlaybackRate !== 1.0) {{
      vid.defaultPlaybackRate = 1.0;
    }}
  }}
  function clampForward() {{
    if (!enforceAntiSkip) return false;
    if (vid.currentTime > maxWatched + 0.5) {{
      vid.currentTime = maxWatched;
      showWarn('Skipping forward is disabled. Please watch the video sequentially.');
      refreshUi();
      return true;
    }}
    return false;
  }}
  function applyResume() {{
    if (resumed) return;
    resumed = true;
    lastWallMs = Date.now();
    if (resumeAt > 0 && (!vid.duration || resumeAt < vid.duration - 1.0)) {{
      try {{
        vid.currentTime = resumeAt;
        if (badge) {{
          badge.textContent = 'Resumed at ' + fmt(resumeAt);
          badge.style.display = 'inline-block';
        }}
      }} catch (_e) {{}}
    }}
    refreshUi();
  }}
  function saveProgress(useBeacon) {{
    var cur = vid.currentTime || 0;
    if (cur <= 0 && maxWatched <= 0) return;
    var payload = JSON.stringify({{
      video_id: {asset.id},
      current_seconds: cur
    }});
    if (useBeacon && navigator.sendBeacon) {{
      navigator.sendBeacon('/kms/video/progress', new Blob([payload], {{type: 'application/json'}}));
      return;
    }}
    fetch('/kms/video/progress', {{
      method: 'POST',
      headers: {{'Content-Type': 'application/json'}},
      body: payload,
      keepalive: true
    }}).catch(function() {{}});
  }}

  if (enforceAntiSkip) {{
    vid.removeAttribute('controls');
    vid.addEventListener('click', function() {{
      if (vid.paused) vid.play().catch(function() {{}}); else vid.pause();
    }});
    if (btnPlay) btnPlay.addEventListener('click', function() {{
      if (vid.paused) vid.play().catch(function() {{}}); else vid.pause();
    }});
    if (btnRew) btnRew.addEventListener('click', function() {{
      vid.currentTime = Math.max(0, (vid.currentTime || 0) - 10);
      lastWallMs = Date.now();
      refreshUi();
    }});
    if (btnMute) btnMute.addEventListener('click', function() {{
      vid.muted = !vid.muted;
      refreshUi();
    }});
    if (btnFs) btnFs.addEventListener('click', function() {{
      var box = vid.parentElement;
      if (document.fullscreenElement) {{
        document.exitFullscreen().catch(function() {{}});
      }} else if (box && box.requestFullscreen) {{
        box.requestFullscreen().catch(function() {{}});
      }}
    }});
    if (track) track.addEventListener('click', function(ev) {{
      if (!vid.duration) return;
      var rect = track.getBoundingClientRect();
      var pct = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
      var target = pct * vid.duration;
      if (target <= maxWatched) {{
        vid.currentTime = target;
        lastWallMs = Date.now();
        refreshUi();
      }} else {{
        showWarn('Skipping forward is disabled. You can only seek within watched sections.');
      }}
    }});
    document.addEventListener('keydown', function(ev) {{
      if (ev.key === 'ArrowRight' || ev.key === 'End' || ev.key === 'PageUp' || ev.key === 'PageDown' || ev.key === 'l' || ev.key === 'L' || ev.key === '>' || ev.key === 'MediaFastForward') {{
        ev.preventDefault();
        ev.stopPropagation();
        showWarn('Keyboard fast-forward/skipping is disabled.');
      }}
    }}, true);
    setInterval(function() {{
      lockRate();
      clampForward();
      refreshUi();
    }}, 250);
  }}

  vid.addEventListener('loadedmetadata', applyResume);
  vid.addEventListener('canplay', function() {{
    if (!resumed || (resumeAt > 0 && vid.currentTime < 1 && (!vid.duration || resumeAt < vid.duration - 1.0))) {{
      resumed = false;
      applyResume();
    }}
    refreshUi();
  }}, {{once: true}});
  vid.addEventListener('ratechange', lockRate);
  vid.addEventListener('play', function() {{ lastWallMs = Date.now(); lockRate(); refreshUi(); }});
  vid.addEventListener('pause', function() {{ saveProgress(false); refreshUi(); }});
  vid.addEventListener('seeking', clampForward);
  vid.addEventListener('seeked', clampForward);
  vid.addEventListener('timeupdate', function() {{
    lockRate();
    var now = Date.now();
    var cur = vid.currentTime || 0;
    var elapsedSec = Math.max(0.0, (now - lastWallMs) / 1000.0);
    lastWallMs = now;
    if (enforceAntiSkip && cur > maxWatched + Math.min(1.25, elapsedSec + 0.5)) {{
      vid.currentTime = maxWatched;
      showWarn('Skipping forward is disabled. Please watch the video sequentially.');
      refreshUi();
      return;
    }}
    if (cur > maxWatched) {{
      maxWatched = cur;
    }}
    refreshUi();
    if (now - lastSavedAt >= 4000) {{
      lastSavedAt = now;
      saveProgress(false);
    }}
  }});
  vid.addEventListener('ended', function() {{ saveProgress(false); refreshUi(); }});
  window.addEventListener('pagehide', function() {{ saveProgress(true); }});
  window.addEventListener('beforeunload', function() {{ saveProgress(true); }});
}})();
</script>"""
        page_html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"/><title>{safe_title} - KMS Secure Video</title>
<style>
body {{ margin:0; font-family:system-ui,-apple-system,sans-serif; background:#11151c; color:#fff; user-select:none; }}
.topbar {{ padding:10px 18px; background:#151921; border-bottom:1px solid #303846; display:flex; justify-content:space-between; align-items:center; }}
.wm {{ background:#262d38; color:#f0b429; padding:5px 16px; font-size:12px; text-align:center; }}
.wrap {{ position:relative; max-width:980px; margin:20px auto; }}
video {{ width:100%; max-height:74vh; background:#000; border-radius:6px 6px 0 0; display:block; }}
.locked-bar {{ display:flex; align-items:center; gap:10px; background:#1e293b; padding:10px 14px; border-radius:0 0 6px 6px; border-top:1px solid #334155; }}
.lbtn {{ background:#334155; color:#fff; border:none; border-radius:4px; padding:5px 10px; font-size:12.5px; cursor:pointer; white-space:nowrap; }}
.lbtn:hover {{ background:#475569; }}
.track {{ position:relative; flex:1; height:10px; background:#0f172a; border-radius:5px; cursor:pointer; overflow:hidden; }}
.track-max {{ position:absolute; top:0; left:0; height:100%; background:#3b82f6; opacity:0.4; width:0%; }}
.track-cur {{ position:absolute; top:0; left:0; height:100%; background:#2563eb; width:0%; }}
.time-lbl {{ font-size:12px; color:#cbd5e1; min-width:86px; text-align:center; }}
.lock-tag {{ font-size:11px; color:#fbbf24; white-space:nowrap; }}
.warn {{ display:none; margin-top:10px; padding:10px 14px; border-radius:6px; background:#78350f; color:#fef3c7; border:1px solid #f59e0b; font-size:13px; }}
.resume-pill {{ display:none; margin-left:10px; background:#1d4ed8; color:#fff; padding:2px 8px; border-radius:10px; font-size:11px; }}
.overlay {{ position:fixed; bottom:18px; right:24px; color:rgba(255,255,255,0.45); font-size:11px; pointer-events:none; }}
</style></head>
<body oncontextmenu="return false;">
<div class="topbar"><strong>{safe_title}<span id="kmsResumeBadge" class="resume-pill"></span></strong><span>KMS Protected Video Viewer</span></div>
<div class="wm">{wm_text}</div>
<div class="wrap">
  <video id="kmsStreamVideo" {video_controls_attr} disablePictureInPicture src="/lms/video/stream/{asset.id}?quality=720p"></video>
  {locked_bar_html}
  {warn_div}
</div>
<div class="overlay">{wm_text}</div>
{video_player_script}
</body></html>"""
        request.env['kms.lms.audit.log'].log_event(
            action='view', subsystem='kms_lib', res_model='lms.video.asset',
            res_id=asset.id, document_name=asset.name, company_id=company.id,
            details=f"Shared video opened via {source} router by {user.name}.",
        )
        return Response(page_html, headers=[('Content-Type', 'text/html; charset=utf-8'), ('Cache-Control', 'no-store')])

    @http.route('/kms/protected/viewer', type='http', auth='user')
    def open_protected_package_viewer(self, pkg='', **kwargs):
        """
        FR-KMS-017: Seamless automatic decryption tied strictly to the active authenticated
        recipient's Odoo session. Zero password prompt for the intended recipient; fails with 403 for others.
        """
        pkg_rec = request.env['kms.protected.package'].sudo().search([('pkg_uuid', '=', pkg)], limit=1)
        if not pkg_rec.exists():
            return Response("Access Denied: Invalid or unrecognized encrypted package.", status=403)

        raw_device_token = request.httprequest.cookies.get('kms_device_token') or ''
        ok, reason = pkg_rec.verify_recipient_and_access(request.env.user, device_token=raw_device_token)
        if not ok:
            request.env['kms.lms.audit.log'].log_event(
                action='denied',
                subsystem='kms_doc' if pkg_rec.res_model == 'kms.document' else 'kms_lib',
                res_model=pkg_rec.res_model,
                res_id=pkg_rec.res_id,
                document_name=pkg_rec.resource_name,
                company_id=pkg_rec.company_id.id,
                details=f"Blocked protected file open attempt by {request.env.user.name} (pkg={pkg_rec.pkg_uuid}): {reason}",
            )
            return Response(f"<h3>Access Denied</h3><p>{html.escape(reason)}</p>", status=403, headers=[('Content-Type', 'text/html; charset=utf-8')])

        company = pkg_rec.company_id or request.env.company
        raw_bytes = b''
        fallback_text = ''
        src_name = pkg_rec.file_name or pkg_rec.resource_name
        cls_label = 'PROTECTED'
        if pkg_rec.res_model == 'kms.document':
            doc = request.env['kms.document'].sudo().browse(pkg_rec.res_id)
            file_b64 = (doc.current_version_id and doc.current_version_id.file_binary) or doc.active_file
            raw_bytes = base64.b64decode(file_b64) if file_b64 else b''
            fallback_text = doc.extracted_text or doc.summary
            cls_label = doc.classification_id.name if doc.classification_id else 'PROTECTED'
        elif pkg_rec.res_model == 'kms.digital.library':
            lib = request.env['kms.digital.library'].sudo().browse(pkg_rec.res_id)
            raw_bytes = base64.b64decode(lib.file_binary) if lib.file_binary else b''
            fallback_text = lib.extracted_text or lib.abstract
            cls_label = 'DIGITAL LIBRARY'

        pkg_rec.sudo().write({'last_opened_at': fields.Datetime.now()})
        wm_text = self._build_watermark_text(company, cls_label, pkg_rec.resource_name, request.env.user)
        request.env['kms.lms.audit.log'].log_event(
            action='view',
            subsystem='kms_doc' if pkg_rec.res_model == 'kms.document' else 'kms_lib',
            res_model=pkg_rec.res_model,
            res_id=pkg_rec.res_id,
            document_name=pkg_rec.resource_name,
            company_id=company.id,
            details=f"Automatically unlocked protected download via active session for {request.env.user.name} (pkg={pkg_rec.pkg_uuid}).",
        )
        page_html = self._render_view_only_html(
            pkg_rec.resource_name,
            wm_text if company.kms_enable_download_watermark else '',
            raw_bytes,
            fallback_text=fallback_text,
            company=company,
            filename=src_name,
            auto_unlocked_for=request.env.user.name,
        )
        return Response(page_html, headers=[('Content-Type', 'text/html; charset=utf-8'), ('Cache-Control', 'no-store')])

    @http.route('/kms/protected/opener', type='http', auth='user', methods=['GET', 'POST'])
    def upload_and_open_protected_file(self, **kwargs):
        """FR-KMS-017: KMS built-in Protected File Vault Opener decrypting uploaded _Protected.pdf files directly."""
        error_msg = ''
        if request.httprequest.method == 'POST':
            uploaded = request.httprequest.files.get('protected_file')
            if not uploaded:
                error_msg = 'Please select a downloaded *_Protected.pdf file.'
            else:
                try:
                    raw_upload = uploaded.read()
                    payload = None
                    if raw_upload.startswith(b'%PDF'):
                        import pymupdf
                        pdf_doc = pymupdf.open(stream=raw_upload, filetype='pdf')
                        try:
                            if 'kms_vault_payload.json' in pdf_doc.embfile_names():
                                payload = json.loads(pdf_doc.embfile_get('kms_vault_payload.json').decode('utf-8'))
                        finally:
                            pdf_doc.close()
                    if not payload:
                        raise ValueError("Missing encrypted KMS vault payload (expected *_Protected.pdf).")
                    pkg = request.env['kms.protected.package'].sudo().search([('pkg_uuid', '=', payload.get('pkg'))], limit=1)
                    if not pkg.exists():
                        raise ValueError("Unrecognized or revoked encrypted package.")
                    raw_device_token = request.httprequest.cookies.get('kms_device_token') or ''
                    decrypted_bytes = pkg.decrypt_ciphertext_for_user(
                        request.env.user,
                        payload.get('nonce', ''),
                        payload.get('ciphertext', ''),
                        device_token=raw_device_token,
                    )
                    company = pkg.company_id or request.env.company
                    wm_text = self._build_watermark_text(company, 'VAULT DECRYPTED', pkg.resource_name, request.env.user)
                    request.env['kms.lms.audit.log'].log_event(
                        action='view',
                        subsystem='kms_doc' if pkg.res_model == 'kms.document' else 'kms_lib',
                        res_model=pkg.res_model,
                        res_id=pkg.res_id,
                        document_name=pkg.resource_name,
                        company_id=company.id,
                        details=f"Decrypted uploaded protected file container for {request.env.user.name} (pkg={pkg.pkg_uuid}).",
                    )
                    page_html = self._rasterize_pdf_to_protected_html(
                        decrypted_bytes,
                        pkg.resource_name,
                        wm_text=wm_text,
                        auto_unlocked_for=request.env.user.name,
                    )
                    return Response(page_html, headers=[('Content-Type', 'text/html; charset=utf-8'), ('Cache-Control', 'no-store')])
                except Exception as exc:
                    error_msg = str(exc)
                    request.env['kms.lms.audit.log'].log_event(
                        action='denied',
                        subsystem='kms_doc',
                        document_name=getattr(uploaded, 'filename', 'Protected File'),
                        details=f"Blocked Vault Opener decryption for {request.env.user.name}: {error_msg}",
                    )

        err_box = f'<div class="err">{html.escape(error_msg)}</div>' if error_msg else ''
        csrf_val = html.escape(request.csrf_token())
        page_html = f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"/><title>Bunna KMS - Open Protected File</title>
<style>
body {{ margin:0; font-family:system-ui,-apple-system,sans-serif; background:#0f172a; color:#e2e8f0; display:flex; align-items:center; justify-content:center; min-height:100vh; }}
.card {{ max-width:520px; width:100%; background:#1e293b; border:1px solid #334155; border-radius:10px; padding:28px; box-shadow:0 12px 32px rgba(0,0,0,0.45); }}
h2 {{ margin:0 0 8px 0; font-size:20px; }}
p {{ font-size:13.5px; color:#cbd5e1; line-height:1.5; }}
.err {{ background:#7f1d1d; color:#fecaca; border:1px solid #ef4444; padding:10px 12px; border-radius:6px; font-size:13px; margin-bottom:14px; }}
input[type=file] {{ width:100%; padding:12px; background:#0f172a; border:1px dashed #475569; border-radius:6px; color:#e2e8f0; margin:12px 0 18px 0; box-sizing:border-box; }}
button {{ background:#2563eb; color:#fff; border:none; padding:10px 18px; border-radius:6px; font-size:14px; font-weight:600; cursor:pointer; width:100%; }}
.back {{ display:inline-block; margin-top:12px; color:#93c5fd; font-size:12.5px; text-decoration:none; }}
</style></head>
<body>
<div class="card">
  <h2>Open KMS Protected File</h2>
  <p>Select a downloaded <code>*_Protected.pdf</code> file. Decryption is tied automatically to your verified Odoo account (<b>{html.escape(request.env.user.name)}</b>) and origin device — no password entry is required.</p>
  {err_box}
  <form method="POST" action="/kms/protected/opener" enctype="multipart/form-data">
    <input type="hidden" name="csrf_token" value="{csrf_val}"/>
    <input type="file" name="protected_file" accept=".pdf" required="required"/>
    <button type="submit">Verify Identity &amp; Open in KMS Viewer</button>
  </form>
  <a class="back" href="/odoo">← Return to Odoo Workspace</a>
</div>
</body></html>"""
        return Response(page_html, headers=[('Content-Type', 'text/html; charset=utf-8')])

    @http.route('/bunna_kms_lms/employee_avatar/<int:emp_id>', type='http', auth='user', methods=['GET'], readonly=True)
    def kms_lms_employee_avatar(self, emp_id):
        """Serve employee photo from employee_profile_photo, ir.attachment, or avatar_128 SVG fallback."""
        if not request.env.user.has_group('bunna_kms_lms.group_kms_lms_employee'):
            return Response("Access Denied", status=403)
        emp = request.env['hr.employee'].sudo().browse(emp_id).exists()
        if not emp:
            return request.not_found()

        raw_bytes = None
        # 1. Check custom employee_profile_photo table directly (since /web/image bypasses hr.employee.read)
        try:
            from odoo.addons.hr_employee_custom.models.employee_profile import _clean_b64
            request.env.cr.execute(
                """
                SELECT profile_picture
                FROM employee_profile_photo
                WHERE employee_id = %s
                  AND profile_picture IS NOT NULL
                  AND length(profile_picture) > 0
                LIMIT 1
                """,
                (emp.id,),
            )
            row = request.env.cr.fetchone()
            if row and row[0]:
                cleaned = _clean_b64(row[0])
                if cleaned:
                    raw_bytes = base64.b64decode(cleaned)
        except Exception as exc:
            _logger.debug("KMS avatar employee_profile_photo lookup skipped for emp %s: %s", emp.id, exc)

        # 2. Fallback to standard Odoo image attachment or initial-letter avatar_128 SVG
        if not raw_bytes:
            b64_data = emp.image_128 or emp.image_1920 or emp.avatar_128
            if b64_data:
                try:
                    raw_bytes = base64.b64decode(b64_data)
                except Exception:
                    raw_bytes = None

        if not raw_bytes:
            return request.not_found()

        if raw_bytes.startswith(b'\x89PNG'):
            mimetype = 'image/png'
        elif raw_bytes.startswith(b'GIF8'):
            mimetype = 'image/gif'
        elif raw_bytes.startswith(b'RIFF'):
            mimetype = 'image/webp'
        elif raw_bytes.lstrip().startswith((b'<svg', b'<?xml')):
            mimetype = 'image/svg+xml'
        else:
            mimetype = 'image/jpeg'

        return Response(
            raw_bytes,
            headers=[
                ('Content-Type', mimetype),
                ('Cache-Control', 'private, max-age=3600'),
            ],
        )


class KmsWatermarkedBinary(Binary):
    """
    Intercept standard Odoo /web/content binary downloads for governed KMS documents,
    document versions, and digital library files so no raw unwatermarked/unencrypted file leaks
    through BinaryField download links.
    """

    @http.route([
        '/web/content',
        '/web/content/<string:xmlid>',
        '/web/content/<string:xmlid>/<string:filename>',
        '/web/content/<int:id>',
        '/web/content/<int:id>/<string:filename>',
        '/web/content/<string:model>/<int:id>/<string:field>',
        '/web/content/<string:model>/<int:id>/<string:field>/<string:filename>',
    ], type='http', auth='public')
    def content_common(self, xmlid=None, model='ir.attachment', id=None, field='raw',
                       filename=None, filename_field='name', mimetype=None, unique=False,
                       download=False, access_token=None, nocache=False):
        kms_protected_fields = {
            'kms.document': ('active_file',),
            'kms.document.version': ('file_binary',),
            'kms.digital.library': ('file_binary',),
        }
        if id and model in kms_protected_fields and field in kms_protected_fields[model]:
            if request.env.user._is_public():
                return Response("Access Denied: Authentication required.", status=403)
            rec_id = int(id)
            ctrl = KmsLmsStreamController()
            if model == 'kms.document.version':
                return ctrl.download_version_snapshot(rec_id)
            if model == 'kms.digital.library':
                return ctrl.download_library_material(rec_id)
            return ctrl.download_watermarked_document(rec_id)

        return super().content_common(
            xmlid=xmlid, model=model, id=id, field=field,
            filename=filename, filename_field=filename_field, mimetype=mimetype,
            unique=unique, download=download, access_token=access_token, nocache=nocache,
        )
