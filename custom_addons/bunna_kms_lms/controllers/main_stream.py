# -*- coding: utf-8 -*-
import base64
import html
import io
import ipaddress
import json
import logging
import math
import os
import re
import secrets
import shutil
import tempfile
import textwrap
import uuid
from urllib.parse import urlparse
import defusedxml.ElementTree as ET
import zipfile


def xml_escape(val):
    """Escape text for ReportLab XML Paragraph without using xml.sax.saxutils."""
    return html.escape(str(val or ''), quote=False)

from markupsafe import Markup, escape
from odoo import http, fields, _, SUPERUSER_ID
from odoo.addons.web.controllers.binary import Binary
from odoo.http import request, Response
from odoo.tools.misc import file_open

from ..models.kms_large_storage import (
    LARGE_FILE_THRESHOLD_BYTES,
    allocate_media_path,
    cleanup_stale_tmp_files,
    extract_mp4_duration_from_path,
    get_filestore_root,
    get_tmp_root,
    resolve_large_path,
    sanitize_filename,
    sniff_mimetype_from_path,
)

STREAM_CHUNK_SIZE = 1024 * 1024  # 1 MiB streaming slice
MAX_INLINE_WATERMARK_BYTES = 100 * 1024 * 1024  # 100 MiB safe cap for in-memory PDF watermarking/rasterization
UPLOAD_CHUNK_SIZE = 16 * 1024 * 1024  # 16 MiB per HTTP upload chunk
ALLOWED_CHUNK_TARGET_MODELS = ('lms.video.asset', 'lms.video.rendition', 'kms.document', 'kms.digital.library')

_logger = logging.getLogger(__name__)


class _SafeFormatDict(dict):
    def __missing__(self, key):
        return ''


class KmsLmsStreamController(http.Controller):

    def _validate_safe_redirect_url(self, raw_url):
        """Validate external/relative redirect targets to prevent SSRF and unsafe URL redirects (CWE-918)."""
        url = (raw_url or '').strip()
        if not url or any(ch in url for ch in ('\r', '\n', '\t', '\x00', ' ')):
            return None
        # Relative same-origin path (block protocol-relative '//' and backslash bypasses)
        if url.startswith('/'):
            if url.startswith('//') or '\\' in url:
                return None
            return url
        if not url.startswith(('http://', 'https://')):
            url = f'https://{url}'
        parsed = urlparse(url)
        if parsed.scheme not in ('http', 'https'):
            return None
        host = (parsed.hostname or '').strip().lower()
        if not host or host in ('localhost', 'localhost.localdomain') or host.endswith('.localhost'):
            return None
        try:
            ip = ipaddress.ip_address(host)
            if (
                ip.is_private
                or ip.is_loopback
                or ip.is_link_local
                or ip.is_multicast
                or ip.is_reserved
                or ip.is_unspecified
            ):
                return None
        except ValueError:
            # Domain name rather than IP literal — reject bare single-label internal hostnames without a dot
            if '.' not in host:
                return None
        return url

    def _build_sidebar_context(self, items, videos, links, active_kind='', active_id=0, view_base=''):
        """Build auto-escaped QWeb context for the multi-media viewer left sidebar."""
        sidebar_items = []
        for it in (items or []):
            is_act = (active_kind == it.get('kind') and str(active_id) == str(it.get('id')))
            sidebar_items.append({
                'name': it.get('name') or 'File',
                'icon': '\U0001f3a5' if it.get('is_video') else '\U0001f4c4',
                'href': f"{view_base}?attachment_id={it['id']}" if it.get('kind') == 'attachment' else view_base,
                'active': is_act,
            })
        sidebar_videos = []
        for v in (videos or []):
            sidebar_videos.append({
                'name': v.name or v.video_filename or f'Video {v.id}',
                'href': f"{view_base}?video_id={v.id}",
                'active': (active_kind == 'video' and str(active_id) == str(v.id)),
            })
        sidebar_links = []
        for lnk in (links or []):
            safe_u = self._validate_safe_redirect_url(lnk.get('url'))
            if safe_u:
                sidebar_links.append({
                    'label': lnk.get('label') or safe_u,
                    'url': safe_u,
                })
        return sidebar_items, sidebar_videos, sidebar_links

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
                        for n in sorted(n for n in names if re.match(r'^xl/worksheets/sheet\d+\.xml$', n))[:3]:
                            sh_root = ET.fromstring(zf.read(n))
                            rows = []
                            truncated = False
                            for r_el in sh_root.iter():
                                if r_el.tag.endswith('}row'):
                                    if len(rows) >= 200:
                                        truncated = True
                                        break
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
                                if truncated:
                                    flow_blocks.append(('para', 'Preview truncated to the first 200 rows. Download the file to view the full spreadsheet.'))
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
<script src="/bunna_kms_lms/static/src/js/kms_doc_viewer.js"></script></head>
<body>
<div class="topbar"><strong>{safe_title}</strong>{right_badge}</div>
<div class="wm-banner">{safe_wm}</div>
<div class="viewer-body">{pages_html}</div>
</body></html>"""

    def _render_view_only_html(self, title, wm_text, raw_bytes, fallback_text='', company=None, filename='', allow_download_url='', auto_unlocked_for='', nav_html=''):
        """Render rasterized pages in browser without exposing raw unencrypted PDF/DOCX bytes to browser plugins."""
        watermarked_pdf = self._apply_watermark_and_encryption(
            raw_bytes, wm_text, encrypt=False, company=company, filename=filename, title=title, fallback_text=fallback_text
        )
        page_html = self._rasterize_pdf_to_protected_html(
            watermarked_pdf, title, wm_text=wm_text, fallback_text=fallback_text,
            allow_download_url=allow_download_url, auto_unlocked_for=auto_unlocked_for,
        )
        if nav_html:
            page_html = page_html.replace(
                '<div class="viewer-body">',
                f'<div style="display:flex;align-items:flex-start;min-height:calc(100vh - 82px);">{nav_html}<div class="viewer-body" style="flex:1;min-width:0;">',
                1,
            )
            page_html = page_html.replace('</body>', '</div></body>', 1)
        return page_html

    def _build_media_nav_html(self, items, videos, links, active_kind='', active_id=0, view_base='', download_all_url='', can_dl=False):
        """Render a clean left sidebar switcher for multi-attachment documents/library items."""
        total = len(items or []) + len(videos or []) + len(links or [])
        if total <= 1 and not videos:
            return ''

        def _row_style(is_act, active_bg):
            bg = active_bg if is_act else '#1e293b'
            border = '#60a5fa' if (is_act and active_bg == '#2563eb') else ('#38bdf8' if is_act else '#334155')
            return (
                f'display:flex;align-items:center;gap:7px;padding:7px 10px;border-radius:6px;'
                f'font-size:12.5px;text-decoration:none;color:#f1f5f9;background:{bg};'
                f'border:1px solid {border};line-height:1.3;word-break:break-word;'
            )

        sections = []
        zip_btn = ''
        if can_dl and download_all_url and len(items or []) > 1:
            zip_btn = (
                f'<a href="{html.escape(download_all_url)}" style="display:flex;align-items:center;'
                f'justify-content:center;gap:6px;padding:8px 12px;border-radius:6px;font-size:12.5px;'
                f'font-weight:600;text-decoration:none;color:#fff;background:#16a34a;margin-bottom:10px;">'
                f'&#128230; Download All (ZIP)</a>'
            )

        sec_hdr = (
            'font-size:10.5px;font-weight:700;text-transform:uppercase;letter-spacing:0.06em;'
            'color:#94a3b8;margin:10px 0 6px 2px;'
        )
        if items:
            file_rows = []
            for it in items:
                is_act = (active_kind == it.get('kind') and str(active_id) == str(it.get('id')))
                icon = '&#127909;' if it.get('is_video') else '&#128196;'
                label = html.escape(it.get('name') or 'File')
                href = f"{view_base}?attachment_id={it['id']}" if it.get('kind') == 'attachment' else view_base
                file_rows.append(f'<a href="{html.escape(href)}" style="{_row_style(is_act, "#2563eb")}"><span>{icon}</span><span>{label}</span></a>')
            sections.append(f'<div style="{sec_hdr}">Files ({len(items)})</div><div style="display:flex;flex-direction:column;gap:6px;">' + ''.join(file_rows) + '</div>')

        if videos:
            vid_rows = []
            for v in videos:
                is_act = (active_kind == 'video' and str(active_id) == str(v.id))
                label = html.escape(v.name or v.video_filename or f'Video {v.id}')
                href = f"{view_base}?video_id={v.id}"
                vid_rows.append(f'<a href="{html.escape(href)}" style="{_row_style(is_act, "#0284c7")}"><span>&#127909;</span><span>{label}</span></a>')
            sections.append(f'<div style="{sec_hdr}">Videos ({len(videos)})</div><div style="display:flex;flex-direction:column;gap:6px;">' + ''.join(vid_rows) + '</div>')

        if links:
            lnk_rows = []
            for lnk in links:
                u = (lnk.get('url') or '').strip()
                if not u:
                    continue
                if not u.startswith(('http://', 'https://', '/')):
                    u = f'https://{u}'
                label = html.escape(lnk.get('label') or u)
                lnk_rows.append(
                    f'<a href="{html.escape(u)}" target="_blank" rel="noopener noreferrer" '
                    f'style="display:flex;align-items:center;gap:7px;padding:7px 10px;border-radius:6px;'
                    f'font-size:12px;text-decoration:none;color:#93c5fd;background:#0f172a;'
                    f'border:1px solid #334155;line-height:1.3;word-break:break-all;">'
                    f'<span>&#128279;</span><span>{label}</span></a>'
                )
            if lnk_rows:
                sections.append(f'<div style="{sec_hdr}">External Links ({len(lnk_rows)})</div><div style="display:flex;flex-direction:column;gap:6px;">' + ''.join(lnk_rows) + '</div>')

        return (
            '<aside style="width:270px;min-width:270px;max-width:270px;background:#0f172a;'
            'border-right:1px solid #334155;padding:12px;box-sizing:border-box;overflow-y:auto;'
            'position:sticky;top:0;align-self:stretch;">'
            + zip_btn + ''.join(sections) + '</aside>'
        )

    def _render_video_viewer_html(self, title, wm_text, stream_url, download_url='', nav_html='', mimetype='video/mp4'):
        safe_title = html.escape(title or 'Video Preview')
        safe_wm = html.escape(wm_text or '')
        safe_src = html.escape(stream_url or '')
        safe_mime = html.escape(mimetype or 'video/mp4')
        right_ctrl = (
            f'<a href="{html.escape(download_url)}" style="color:#fff;background:#0d6efd;padding:6px 12px;'
            f'border-radius:4px;text-decoration:none;font-size:13px;font-weight:600;">Download Video</a>'
            if download_url else
            '<span style="background:#b45309;color:#fff;padding:4px 10px;border-radius:4px;font-size:12px;font-weight:600;">VIEW-ONLY (DOWNLOAD DISABLED)</span>'
        )
        controls_list = '' if download_url else 'controlsList="nodownload"'
        return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"/><title>{safe_title} - Video Viewer</title>
<style>
body {{ margin:0; font-family:system-ui,-apple-system,sans-serif; background:#11151c; color:#fff; display:flex; flex-direction:column; height:100vh; }}
.topbar {{ display:flex; align-items:center; justify-content:space-between; padding:10px 18px; background:#151921; border-bottom:1px solid #303846; }}
.wm-banner {{ background:#262d38; color:#f0b429; padding:6px 18px; font-size:12px; text-align:center; border-bottom:1px solid #303846; }}
.layout {{ flex:1; display:flex; min-height:0; }}
.main-pane {{ flex:1; min-width:0; overflow-y:auto; padding:24px 20px; display:flex; flex-direction:column; align-items:center; }}
.video-wrap {{ width:100%; max-width:1000px; }}
video {{ width:100%; max-height:74vh; background:#000; border-radius:6px; box-shadow:0 8px 30px rgba(0,0,0,0.55); display:block; }}
.wm-float {{ margin-top:10px; text-align:center; font-size:11.5px; color:rgba(255,255,255,0.55); }}
</style></head>
<body>
<div class="topbar"><strong>{safe_title}</strong>{right_ctrl}</div>
<div class="wm-banner">{safe_wm}</div>
<div class="layout">
  {nav_html}
  <div class="main-pane">
    <div class="video-wrap">
      <video controls {controls_list} disablePictureInPicture preload="metadata">
        <source src="{safe_src}" type="{safe_mime}"/>
        <source src="{safe_src}"/>
        Your browser does not support HTML5 video playback.
      </video>
      <div class="wm-float">{safe_wm}</div>
    </div>
  </div>
</div>
</body></html>"""

    def _serve_media_range(self, raw_bytes, mimetype='video/mp4', download_filename=''):
        file_size = len(raw_bytes)
        if download_filename:
            safe_name = re.sub(r'[\r\n"]+', '_', download_filename.strip()) or 'video.mp4'
            return Response(raw_bytes, headers=[
                ('Content-Type', mimetype or 'application/octet-stream'),
                ('Content-Disposition', f'attachment; filename="{safe_name}"'),
                ('Content-Length', file_size),
                ('Cache-Control', 'no-store'),
            ])
        range_header = request.httprequest.headers.get('Range', None)
        if not range_header:
            return Response(raw_bytes, headers=[
                ('Content-Type', mimetype or 'video/mp4'),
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
            chunk = raw_bytes[start:end + 1]
            return Response(chunk, status=206, headers=[
                ('Content-Type', mimetype or 'video/mp4'),
                ('Content-Range', f'bytes {start}-{end}/{file_size}'),
                ('Content-Length', len(chunk)),
                ('Accept-Ranges', 'bytes'),
                ('Cache-Control', 'no-store'),
            ])
        except Exception:
            return Response(raw_bytes, headers=[('Content-Type', mimetype or 'video/mp4')])

    def _serve_media_range_from_path(self, disk_path, mimetype='video/mp4', download_filename=''):
        """Stream a large file (including >5 GB videos/documents) directly from disk in 1 MB chunks with Range support."""
        if not disk_path or not os.path.isfile(disk_path):
            return request.not_found()
        file_size = os.path.getsize(disk_path)
        ctype = mimetype or 'application/octet-stream'

        def _iter_slice(path, start_pos, length):
            remaining = length
            with open(path, 'rb') as fp:
                fp.seek(start_pos)
                while remaining > 0:
                    data = fp.read(min(STREAM_CHUNK_SIZE, remaining))
                    if not data:
                        break
                    remaining -= len(data)
                    yield data

        if download_filename:
            safe_name = re.sub(r'[\r\n"]+', '_', download_filename.strip()) or 'download.bin'
            return Response(
                _iter_slice(disk_path, 0, file_size),
                status=200,
                direct_passthrough=True,
                headers=[
                    ('Content-Type', ctype),
                    ('Content-Disposition', f'attachment; filename="{safe_name}"'),
                    ('Content-Length', str(file_size)),
                    ('Accept-Ranges', 'bytes'),
                    ('Cache-Control', 'no-store'),
                ],
            )

        range_header = request.httprequest.headers.get('Range', None)
        if not range_header or '=' not in range_header:
            return Response(
                _iter_slice(disk_path, 0, file_size),
                status=200,
                direct_passthrough=True,
                headers=[
                    ('Content-Type', ctype),
                    ('Content-Length', str(file_size)),
                    ('Accept-Ranges', 'bytes'),
                    ('Cache-Control', 'no-store'),
                ],
            )

        try:
            byte_range = range_header.split('=', 1)[1].split(',', 1)[0].strip()
            start_str, end_str = byte_range.split('-', 1)
            if not start_str and end_str:
                suffix_len = int(end_str)
                start = max(0, file_size - suffix_len)
                end = max(0, file_size - 1)
            else:
                start = int(start_str) if start_str else 0
                end = int(end_str) if end_str else max(0, file_size - 1)
            if file_size == 0:
                start, end = 0, -1
            elif start < 0 or start >= file_size:
                return Response(
                    'Requested Range Not Satisfiable',
                    status=416,
                    headers=[('Content-Range', f'bytes */{file_size}')],
                )
            else:
                end = min(end, file_size - 1)
                if end < start:
                    end = file_size - 1
            chunk_len = max(0, (end - start) + 1)
            return Response(
                _iter_slice(disk_path, start, chunk_len),
                status=206,
                direct_passthrough=True,
                headers=[
                    ('Content-Type', ctype),
                    ('Content-Range', f'bytes {start}-{end}/{file_size}' if file_size else 'bytes */0'),
                    ('Content-Length', str(chunk_len)),
                    ('Accept-Ranges', 'bytes'),
                    ('Cache-Control', 'no-store'),
                ],
            )
        except Exception:
            return Response(
                _iter_slice(disk_path, 0, file_size),
                status=200,
                direct_passthrough=True,
                headers=[
                    ('Content-Type', ctype),
                    ('Content-Length', str(file_size)),
                    ('Accept-Ranges', 'bytes'),
                    ('Cache-Control', 'no-store'),
                ],
            )

    def _build_zip_download_response(self, items, zip_stem, title, wm_text, encrypt_pw, company, fallback_text=''):
        """Package 2+ files into a ZIP64 archive on disk and stream it without full RAM buffering."""
        used_names = {}
        wm_active = bool(company and company.kms_enable_download_watermark)
        tmp_fd, tmp_zip_path = tempfile.mkstemp(prefix='kms_zip_', suffix='.zip', dir=get_tmp_root(request.env))
        os.close(tmp_fd)
        try:
            with zipfile.ZipFile(tmp_zip_path, mode='w', compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
                for it in items:
                    src_name = re.sub(r'[\\/]+', '_', (it.get('name') or 'file').strip())
                    disk_path = it.get('disk_path')
                    fsize = it.get('file_size_bytes') or 0
                    if disk_path and os.path.isfile(disk_path) and (it.get('is_video') or fsize > MAX_INLINE_WATERMARK_BYTES):
                        entry_name = src_name
                        if entry_name in used_names:
                            used_names[entry_name] += 1
                            idx = used_names[entry_name]
                            if '.' in entry_name:
                                stem, ext = entry_name.rsplit('.', 1)
                                entry_name = f"{stem}_{idx}.{ext}"
                            else:
                                entry_name = f"{entry_name}_{idx}"
                        else:
                            used_names[entry_name] = 0
                        zf.write(disk_path, arcname=entry_name, compress_type=zipfile.ZIP_STORED)
                        continue

                    if disk_path and os.path.isfile(disk_path):
                        with open(disk_path, 'rb') as fp:
                            raw_bytes = fp.read()
                    else:
                        raw_bytes = base64.b64decode(it['datas']) if it.get('datas') else b''

                    if it.get('is_video'):
                        out_bytes = raw_bytes
                        entry_name = src_name
                    else:
                        out_bytes = self._apply_watermark_and_encryption(
                            raw_bytes,
                            wm_text if wm_active else '',
                            encrypt=encrypt_pw if encrypt_pw else False,
                            company=company,
                            filename=src_name,
                            title=title,
                            fallback_text=fallback_text,
                        )
                        is_pdf_out = bool(out_bytes and out_bytes.startswith(b'%PDF'))
                        entry_name = self._pdf_download_filename(src_name, 'file') if is_pdf_out else src_name
                    if entry_name in used_names:
                        used_names[entry_name] += 1
                        idx = used_names[entry_name]
                        if '.' in entry_name:
                            stem, ext = entry_name.rsplit('.', 1)
                            entry_name = f"{stem}_{idx}.{ext}"
                        else:
                            entry_name = f"{entry_name}_{idx}"
                    else:
                        used_names[entry_name] = 0
                    zf.writestr(entry_name, out_bytes)
        except Exception:
            if os.path.isfile(tmp_zip_path):
                try:
                    os.unlink(tmp_zip_path)
                except OSError:
                    pass
            raise

        zip_size = os.path.getsize(tmp_zip_path)
        safe_zip = re.sub(r'[^A-Za-z0-9._-]+', '_', (zip_stem or 'attachments').strip()) or 'attachments'
        if not safe_zip.lower().endswith('.zip'):
            safe_zip = f"{safe_zip}_attachments.zip"

        def _iter_and_cleanup(path):
            try:
                with open(path, 'rb') as fp:
                    while True:
                        chunk = fp.read(STREAM_CHUNK_SIZE)
                        if not chunk:
                            break
                        yield chunk
            finally:
                try:
                    if os.path.isfile(path):
                        os.unlink(path)
                except OSError:
                    pass

        return Response(
            _iter_and_cleanup(tmp_zip_path),
            direct_passthrough=True,
            headers=[
                ('Content-Type', 'application/zip'),
                ('Content-Disposition', f'attachment; filename="{safe_zip}"'),
                ('Content-Length', str(zip_size)),
                ('Cache-Control', 'no-store'),
            ],
        )

    @http.route('/kms/document/video/stream/<int:doc_id>/<int:video_id>', type='http', auth='user')
    def stream_document_video(self, doc_id, video_id, **kwargs):
        doc = request.env['kms.document'].sudo().browse(doc_id)
        asset = request.env['lms.video.asset'].sudo().browse(video_id)
        if not doc.exists() or not asset.exists() or not asset._has_video_content():
            return request.not_found()
        if asset not in doc._get_all_video_assets():
            return request.not_found()
        allowed, reason = doc._check_document_access(user=request.env.user, check_download=False)
        if not allowed:
            return Response(f"Access Denied: {html.escape(reason)}", status=403)
        src = asset.get_stream_source()
        if src.get('disk_path'):
            return self._serve_media_range_from_path(src['disk_path'], mimetype=src.get('mimetype') or 'video/mp4')
        raw_bytes = base64.b64decode(src['binary'])
        return self._serve_media_range(raw_bytes, mimetype=src.get('mimetype') or 'video/mp4')

    @http.route('/kms/document/video/download/<int:doc_id>/<int:video_id>', type='http', auth='user')
    def download_document_video(self, doc_id, video_id, **kwargs):
        doc = request.env['kms.document'].sudo().browse(doc_id)
        asset = request.env['lms.video.asset'].sudo().browse(video_id)
        if not doc.exists() or not asset.exists() or not asset._has_video_content():
            return request.not_found()
        if asset not in doc._get_all_video_assets():
            return request.not_found()
        allowed, reason = doc._check_document_access(user=request.env.user, check_download=True)
        if not allowed:
            request.env['kms.lms.audit.log'].log_event(
                action='denied', subsystem='kms_doc', res_model='kms.document',
                res_id=doc.id, document_name=doc.name, company_id=doc.company_id.id, details=reason,
            )
            return Response(f"Access Denied: {html.escape(reason)}", status=403)
        doc.sudo().write({'download_count': doc.download_count + 1})
        request.env['kms.lms.audit.log'].log_event(
            action='download', subsystem='kms_doc', res_model='kms.document',
            res_id=doc.id, document_name=doc.name, company_id=doc.company_id.id,
            details=f"Downloaded attached video '{asset.name}' by {request.env.user.name}.",
        )
        src = asset.get_stream_source()
        fname = src.get('filename') or asset.video_filename or f"{asset.name or 'video'}.mp4"
        if src.get('disk_path'):
            return self._serve_media_range_from_path(src['disk_path'], mimetype=src.get('mimetype') or 'video/mp4', download_filename=fname)
        raw_bytes = base64.b64decode(src['binary'])
        return self._serve_media_range(raw_bytes, mimetype=src.get('mimetype') or 'video/mp4', download_filename=fname)

    @http.route('/kms/document/attachment/stream/<int:doc_id>/<int:att_id>', type='http', auth='user')
    def stream_document_attachment(self, doc_id, att_id, **kwargs):
        doc = request.env['kms.document'].sudo().browse(doc_id)
        att = request.env['ir.attachment'].sudo().browse(att_id)
        if not doc.exists() or not att.exists() or not att._kms_has_content() or att not in doc.attachment_ids:
            return request.not_found()
        allowed, reason = doc._check_document_access(user=request.env.user, check_download=False)
        if not allowed:
            return Response(f"Access Denied: {html.escape(reason)}", status=403)
        disk_path = att._kms_get_disk_path()
        if disk_path:
            return self._serve_media_range_from_path(disk_path, mimetype=att.mimetype or 'video/mp4')
        raw_bytes = base64.b64decode(att.datas)
        return self._serve_media_range(raw_bytes, mimetype=att.mimetype or 'video/mp4')

    @http.route('/kms/library/video/stream/<int:lib_id>/<int:video_id>', type='http', auth='user')
    def stream_library_video(self, lib_id, video_id, **kwargs):
        lib = request.env['kms.digital.library'].sudo().browse(lib_id)
        asset = request.env['lms.video.asset'].sudo().browse(video_id)
        if not lib.exists() or not asset.exists() or not asset._has_video_content():
            return request.not_found()
        if asset not in lib._get_all_video_assets():
            return request.not_found()
        allowed, reason = lib._check_library_access(user=request.env.user, check_download=False)
        if not allowed:
            return Response(f"Access Denied: {html.escape(reason)}", status=403)
        src = asset.get_stream_source()
        if src.get('disk_path'):
            return self._serve_media_range_from_path(src['disk_path'], mimetype=src.get('mimetype') or 'video/mp4')
        raw_bytes = base64.b64decode(src['binary'])
        return self._serve_media_range(raw_bytes, mimetype=src.get('mimetype') or 'video/mp4')

    @http.route('/kms/library/video/download/<int:lib_id>/<int:video_id>', type='http', auth='user')
    def download_library_video(self, lib_id, video_id, **kwargs):
        lib = request.env['kms.digital.library'].sudo().browse(lib_id)
        asset = request.env['lms.video.asset'].sudo().browse(video_id)
        if not lib.exists() or not asset.exists() or not asset._has_video_content():
            return request.not_found()
        if asset not in lib._get_all_video_assets():
            return request.not_found()
        allowed, reason = lib._check_library_access(user=request.env.user, check_download=True)
        if not allowed:
            return Response(f"Access Denied: {html.escape(reason)}", status=403)
        lib.sudo().write({'download_count': lib.download_count + 1})
        src = asset.get_stream_source()
        fname = src.get('filename') or asset.video_filename or f"{asset.name or 'video'}.mp4"
        if src.get('disk_path'):
            return self._serve_media_range_from_path(src['disk_path'], mimetype=src.get('mimetype') or 'video/mp4', download_filename=fname)
        raw_bytes = base64.b64decode(src['binary'])
        return self._serve_media_range(raw_bytes, mimetype=src.get('mimetype') or 'video/mp4', download_filename=fname)

    @http.route('/kms/library/attachment/stream/<int:lib_id>/<int:att_id>', type='http', auth='user')
    def stream_library_attachment(self, lib_id, att_id, **kwargs):
        lib = request.env['kms.digital.library'].sudo().browse(lib_id)
        att = request.env['ir.attachment'].sudo().browse(att_id)
        if not lib.exists() or not att.exists() or not att._kms_has_content() or att not in lib.attachment_ids:
            return request.not_found()
        allowed, reason = lib._check_library_access(user=request.env.user, check_download=False)
        if not allowed:
            return Response(f"Access Denied: {html.escape(reason)}", status=403)
        disk_path = att._kms_get_disk_path()
        if disk_path:
            return self._serve_media_range_from_path(disk_path, mimetype=att.mimetype or 'video/mp4')
        raw_bytes = base64.b64decode(att.datas)
        return self._serve_media_range(raw_bytes, mimetype=att.mimetype or 'video/mp4')

    @http.route('/kms/document/view/<int:doc_id>', type='http', auth='user')
    def view_secure_document(self, doc_id, raw_inline=0, attachment_id=0, video_id=0, **kwargs):
        """Secure browser viewer for governed documents (supports multiple files, videos, links, and View-Only rendering)."""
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

        company = doc.company_id or request.env.company
        wm_text = self._build_watermark_text(
            company, doc.classification_id.name if doc.classification_id else 'GOVERNED', doc.name, request.env.user
        )
        can_dl, _dl_reason = doc._check_document_access(user=request.env.user, check_download=True)
        items = doc._get_all_download_items(include_datas=False)
        videos = doc._get_all_video_assets()
        links = doc._get_all_links()
        view_base = f'/kms/document/view/{doc.id}'
        dl_all_url = f'/kms/document/download/{doc.id}' if can_dl else ''

        # Explicit video_id selection OR video-only document
        vid_id_int = int(video_id) if str(video_id or '').isdigit() else 0
        if vid_id_int or (not items and videos):
            target_vid = videos.filtered(lambda v: v.id == vid_id_int)[:1] if vid_id_int else videos[:1]
            if not target_vid:
                return request.not_found()
            nav_html = self._build_media_nav_html(items, videos, links, active_kind='video', active_id=target_vid.id, view_base=view_base, download_all_url=dl_all_url, can_dl=can_dl)
            dl_url = f'/kms/document/video/download/{doc.id}/{target_vid.id}' if can_dl else ''
            page_html = self._render_video_viewer_html(
                f"{doc.name} — {target_vid.name}", wm_text,
                f'/kms/document/video/stream/{doc.id}/{target_vid.id}',
                download_url=dl_url, nav_html=nav_html,
            )
            return Response(page_html, headers=[('Content-Type', 'text/html; charset=utf-8'), ('Cache-Control', 'no-store')])

        if not items:
            if links:
                safe_u = self._validate_safe_redirect_url(links[0]['url'])
                if not safe_u:
                    return Response("Invalid or disallowed external link URL.", status=400)
                return request.redirect(safe_u, local=False)
            return request.not_found()

        att_id_int = int(attachment_id) if str(attachment_id or '').isdigit() else 0
        selected = next((it for it in items if it.get('kind') == 'attachment' and it.get('id') == att_id_int), None) if att_id_int else items[0]
        if not selected:
            selected = items[0]
        nav_html = self._build_media_nav_html(items, videos, links, active_kind=selected.get('kind'), active_id=selected.get('id'), view_base=view_base, download_all_url=dl_all_url, can_dl=can_dl)

        if selected.get('is_video') and selected.get('kind') == 'attachment':
            dl_url = f"/kms/document/download/{doc.id}?attachment_id={selected['id']}" if can_dl else ''
            page_html = self._render_video_viewer_html(
                f"{doc.name} — {selected.get('name')}", wm_text,
                f"/kms/document/attachment/stream/{doc.id}/{selected['id']}",
                download_url=dl_url, nav_html=nav_html, mimetype=selected.get('mimetype') or 'video/mp4',
            )
            return Response(page_html, headers=[('Content-Type', 'text/html; charset=utf-8'), ('Cache-Control', 'no-store')])

        sel_name = selected.get('name') or doc.name
        sel_dl_url = ''
        if can_dl:
            sel_dl_url = f"/kms/document/download/{doc.id}?attachment_id={selected['id']}" if selected.get('kind') == 'attachment' else f"/kms/document/download/{doc.id}"

        def _load_selected_bytes():
            if selected.get('kind') == 'attachment':
                att = request.env['ir.attachment'].sudo().browse(selected['id'])
                if not att.exists():
                    return b''
                disk_path = att._kms_get_disk_path()
                if disk_path:
                    if os.path.getsize(disk_path) > MAX_INLINE_WATERMARK_BYTES:
                        return None
                    with open(disk_path, 'rb') as fp:
                        return fp.read()
                return base64.b64decode(att.datas) if att.datas else b''
            if selected.get('kind') == 'version':
                ver = request.env['kms.document.version'].sudo().browse(selected['id'])
                return base64.b64decode(ver.file_binary) if ver.exists() and ver.file_binary else b''
            return base64.b64decode(doc.active_file) if doc.active_file else b''

        # Enforce View-Only rasterized viewer whenever download is restricted
        if not can_dl:
            if str(raw_inline) == '1':
                request.env['kms.lms.audit.log'].log_event(
                    action='denied', subsystem='kms_doc', res_model='kms.document',
                    res_id=doc.id, document_name=doc.name, company_id=company.id,
                    details="Blocked unencrypted raw inline PDF request.",
                )
                return Response("Access Denied: Raw unencrypted PDF stream is disabled by security policy.", status=403)
            raw_bytes = _load_selected_bytes()
            fb_text = (doc.extracted_text or doc.summary) if raw_bytes is not None else _(
                "This file exceeds 100 MB and cannot be rasterized inline in the browser."
            )
            request.env['kms.lms.audit.log'].log_event(
                action='view', subsystem='kms_doc', res_model='kms.document',
                res_id=doc.id, document_name=doc.name, version_label=doc.current_version_number or 'Draft',
                company_id=company.id,
                details="Opened secure rasterized browser viewer.",
            )
            page_html = self._render_view_only_html(
                doc.name, wm_text, raw_bytes or b'', fallback_text=fb_text,
                company=company, filename=sel_name,
                allow_download_url='',
                nav_html=nav_html,
            )
            return Response(page_html, headers=[('Content-Type', 'text/html; charset=utf-8'), ('Cache-Control', 'no-store')])

        if str(raw_inline) == '1':
            raw_bytes = _load_selected_bytes()
            if raw_bytes is None:
                return Response(
                    "File exceeds 100 MB inline preview limit. Please use the Download button.",
                    status=200,
                    headers=[('Content-Type', 'text/plain; charset=utf-8')],
                )
            rendered_pdf = self._apply_watermark_and_encryption(
                raw_bytes,
                wm_text if company.kms_enable_download_watermark else '',
                encrypt=False,
                company=company,
                filename=sel_name,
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

        att_qs = f"&attachment_id={selected['id']}" if selected.get('kind') == 'attachment' else ''
        embed = str(kwargs.get('embed', '0')) == '1'
        viewer_src = f"/kms/document/view/{doc.id}?raw_inline=1{att_qs}#toolbar=0&navpanes=0"
        if nav_html:
            sidebar_items, sidebar_videos, sidebar_links = self._build_sidebar_context(
                items, videos, links, active_kind=selected.get('kind'), active_id=selected.get('id'), view_base=view_base,
            )
            page_html = request.env['ir.qweb']._render('bunna_kms_lms.kms_multimedia_secure_viewer', {
                'title': doc.name or '',
                'wm_text': wm_text or '',
                'sel_dl_url': sel_dl_url,
                'dl_all_url': dl_all_url,
                'can_dl': can_dl,
                'sidebar_items': sidebar_items,
                'sidebar_videos': sidebar_videos,
                'sidebar_links': sidebar_links,
                'viewer_src': viewer_src,
            })
            return Response(page_html, headers=[('Content-Type', 'text/html; charset=utf-8'), ('Cache-Control', 'no-store')])
        iframe_h = 'calc(100vh - 30px)' if embed else 'calc(100vh - 82px)'
        page_html = request.env['ir.qweb']._render('bunna_kms_lms.kms_document_secure_viewer', {
            'embed': embed,
            'doc_id': doc.id,
            'doc_title': doc.name or '',
            'wm_text': wm_text,
            'viewer_src': viewer_src,
            'iframe_h': iframe_h,
        })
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
    def download_watermarked_document(self, doc_id, dl_token='', attachment_id=0, **kwargs):
        """
        KMS #2: Access-verified download.
        Downloads a single file directly, or packages 2+ files into a ZIP archive.
        If document.is_encrypted is True, requires user-set PDF open password (via wizard token or web prompt)
        and locks PDFs with AES-256 user_pw.
        """
        doc = request.env['kms.document'].sudo().browse(doc_id)
        if not doc.exists():
            return request.not_found()

        items = doc._get_all_download_items()
        att_id_int = int(attachment_id) if str(attachment_id or '').isdigit() else 0
        if att_id_int:
            items = [it for it in items if it.get('kind') == 'attachment' and it.get('id') == att_id_int]
        if not items:
            return request.not_found()

        if len(items) == 1:
            single = items[0]
            disk_path = single.get('disk_path')
            fsize = single.get('file_size_bytes') or 0
            if single.get('is_video') or (disk_path and fsize > MAX_INLINE_WATERMARK_BYTES):
                allowed, reason = doc._check_document_access(user=request.env.user, check_download=True)
                if not allowed:
                    return Response(f"Access Denied: {html.escape(reason)}", status=403)
                doc.sudo().write({'download_count': doc.download_count + 1})
                request.env['kms.lms.audit.log'].log_event(
                    action='download', subsystem='kms_doc', res_model='kms.document',
                    res_id=doc.id, document_name=doc.name, company_id=doc.company_id.id,
                    details=f"Downloaded large attachment '{single['name']}' by {request.env.user.name}.",
                )
                if disk_path and os.path.isfile(disk_path):
                    return self._serve_media_range_from_path(
                        disk_path,
                        mimetype=single.get('mimetype') or 'application/octet-stream',
                        download_filename=single['name'],
                    )
                return self._serve_media_range(
                    base64.b64decode(single['datas']),
                    mimetype=single.get('mimetype') or 'video/mp4',
                    download_filename=single['name'],
                )
            file_bin = single.get('datas')
            if not file_bin and disk_path and os.path.isfile(disk_path):
                with open(disk_path, 'rb') as fp:
                    file_bin = base64.b64encode(fp.read())
            return self._serve_document_download(
                doc,
                file_bin,
                single['name'],
                version_label=doc.current_version_number or 'v1.0',
                dl_token=dl_token,
                fallback_text=doc.extracted_text or doc.summary,
                **kwargs,
            )

        # Multiple files -> ZIP download with ACL & optional password encryption on PDFs
        allowed, reason = doc._check_document_access(user=request.env.user, check_download=True)
        if not allowed:
            request.env['kms.lms.audit.log'].log_event(
                action='denied', subsystem='kms_doc', res_model='kms.document',
                res_id=doc.id, document_name=doc.name, company_id=doc.company_id.id, details=reason,
            )
            return Response(f"Access Denied: {html.escape(reason)}", status=403)

        user_pw = ''
        if doc.is_encrypted:
            action_url = f'/kms/document/download/{doc.id}'
            if dl_token:
                tok = request.env['kms.document.download.token'].sudo().search([
                    ('token', '=', dl_token),
                    ('document_id', '=', doc.id),
                    ('user_id', '=', request.env.user.id),
                ], limit=1)
                if tok:
                    user_pw = tok.pdf_password
            elif request.httprequest.method == 'POST':
                pw1 = kwargs.get('pdf_password', '')
                pw2 = kwargs.get('confirm_password', '')
                if not pw1 or len(pw1) < 4 or pw1 != pw2:
                    err = 'Password must be at least 4 characters long.' if (not pw1 or len(pw1) < 4) else 'Passwords do not match.'
                    csrf_val = html.escape(request.csrf_token())
                    return Response(self._render_password_prompt_html(doc.name, err, csrf_val, action_url=action_url), headers=[('Content-Type', 'text/html; charset=utf-8')])
                user_pw = pw1
            if not user_pw:
                csrf_val = html.escape(request.csrf_token())
                return Response(self._render_password_prompt_html(doc.name, '', csrf_val, action_url=action_url), headers=[('Content-Type', 'text/html; charset=utf-8')])

        company = doc.company_id or request.env.company
        wm_text = self._build_watermark_text(
            company, doc.classification_id.name if doc.classification_id else 'CONTROLLED', doc.name, request.env.user
        )
        doc.sudo().write({'download_count': doc.download_count + 1})
        request.env['kms.lms.audit.log'].log_event(
            action='download', subsystem='kms_doc', res_model='kms.document',
            res_id=doc.id, document_name=doc.name, version_label=doc.current_version_number or 'v1.0',
            company_id=company.id,
            details=f"Downloaded ZIP bundle ({len(items)} files) by {request.env.user.name}.",
        )
        return self._build_zip_download_response(
            items, doc.document_code or doc.name, doc.name, wm_text,
            user_pw if doc.is_encrypted else '', company, fallback_text=doc.extracted_text or doc.summary,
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
    def view_library_material(self, lib_id, raw_inline=0, attachment_id=0, video_id=0, **kwargs):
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

        company = lib.company_id or request.env.company
        wm_text = self._build_watermark_text(company, 'DIGITAL LIBRARY', lib.title, request.env.user)
        can_dl_lib, _dl_reason = lib._check_library_access(user=request.env.user, check_download=True)
        items = lib._get_all_download_items(include_datas=False)
        videos = lib._get_all_video_assets()
        links = lib._get_all_links()
        view_base = f'/kms/library/view/{lib.id}'
        dl_all_url = f'/kms/library/download/{lib.id}' if can_dl_lib else ''

        vid_id_int = int(video_id) if str(video_id or '').isdigit() else 0
        if vid_id_int or (not items and videos):
            target_vid = videos.filtered(lambda v: v.id == vid_id_int)[:1] if vid_id_int else videos[:1]
            if not target_vid:
                return request.not_found()
            nav_html = self._build_media_nav_html(items, videos, links, active_kind='video', active_id=target_vid.id, view_base=view_base, download_all_url=dl_all_url, can_dl=can_dl_lib)
            dl_url = f'/kms/library/video/download/{lib.id}/{target_vid.id}' if can_dl_lib else ''
            page_html = self._render_video_viewer_html(
                f"{lib.title} — {target_vid.name}", wm_text,
                f'/kms/library/video/stream/{lib.id}/{target_vid.id}',
                download_url=dl_url, nav_html=nav_html,
            )
            return Response(page_html, headers=[('Content-Type', 'text/html; charset=utf-8'), ('Cache-Control', 'no-store')])

        if not items:
            if links:
                safe_u = self._validate_safe_redirect_url(links[0]['url'])
                if not safe_u:
                    return Response("Invalid or disallowed external link URL.", status=400)
                return request.redirect(safe_u, local=False)
            return request.not_found()

        att_id_int = int(attachment_id) if str(attachment_id or '').isdigit() else 0
        selected = next((it for it in items if it.get('kind') == 'attachment' and it.get('id') == att_id_int), None) if att_id_int else items[0]
        if not selected:
            selected = items[0]
        nav_html = self._build_media_nav_html(items, videos, links, active_kind=selected.get('kind'), active_id=selected.get('id'), view_base=view_base, download_all_url=dl_all_url, can_dl=can_dl_lib)

        if selected.get('is_video') and selected.get('kind') == 'attachment':
            dl_url = f"/kms/library/download/{lib.id}?attachment_id={selected['id']}" if can_dl_lib else ''
            page_html = self._render_video_viewer_html(
                f"{lib.title} — {selected.get('name')}", wm_text,
                f"/kms/library/attachment/stream/{lib.id}/{selected['id']}",
                download_url=dl_url, nav_html=nav_html, mimetype=selected.get('mimetype') or 'video/mp4',
            )
            return Response(page_html, headers=[('Content-Type', 'text/html; charset=utf-8'), ('Cache-Control', 'no-store')])

        sel_name = selected.get('name') or lib.title
        sel_dl_url = ''
        if can_dl_lib:
            sel_dl_url = f"/kms/library/download/{lib.id}?attachment_id={selected['id']}" if selected.get('kind') == 'attachment' else f"/kms/library/download/{lib.id}"

        def _load_lib_selected_bytes():
            if selected.get('kind') == 'attachment':
                att = request.env['ir.attachment'].sudo().browse(selected['id'])
                if not att.exists():
                    return b''
                disk_path = att._kms_get_disk_path()
                if disk_path:
                    if os.path.getsize(disk_path) > MAX_INLINE_WATERMARK_BYTES:
                        return None
                    with open(disk_path, 'rb') as fp:
                        return fp.read()
                return base64.b64decode(att.datas) if att.datas else b''
            return base64.b64decode(lib.file_binary) if lib.file_binary else b''

        if lib.view_only or not can_dl_lib:
            if str(raw_inline) == '1':
                return Response("Access Denied: Raw unencrypted PDF stream is disabled.", status=403)
            raw_bytes = _load_lib_selected_bytes()
            fb_text = (lib.extracted_text or lib.abstract) if raw_bytes is not None else _(
                "This file exceeds 100 MB and cannot be rasterized inline in the browser."
            )
            page_html = self._render_view_only_html(
                lib.title, wm_text, raw_bytes or b'', fallback_text=fb_text,
                company=company, filename=sel_name,
                allow_download_url='',
                nav_html=nav_html,
            )
            return Response(page_html, headers=[('Content-Type', 'text/html; charset=utf-8'), ('Cache-Control', 'no-store')])

        if str(raw_inline) == '1':
            raw_bytes = _load_lib_selected_bytes()
            if raw_bytes is None:
                return Response(
                    "File exceeds 100 MB inline preview limit. Please use the Download button.",
                    status=200,
                    headers=[('Content-Type', 'text/plain; charset=utf-8')],
                )
            rendered_pdf = self._apply_watermark_and_encryption(
                raw_bytes,
                wm_text if company.kms_enable_download_watermark else '',
                encrypt=False,
                company=company,
                filename=sel_name,
                title=lib.title,
                fallback_text=lib.extracted_text or lib.abstract,
            )
            headers = [
                ('Content-Type', 'application/pdf'),
                ('Content-Disposition', 'inline'),
                ('Content-Length', len(rendered_pdf)),
            ]
            return Response(rendered_pdf, headers=headers)

        att_qs = f"&attachment_id={selected['id']}" if selected.get('kind') == 'attachment' else ''
        if nav_html:
            viewer_src = f"/kms/library/view/{lib.id}?raw_inline=1{att_qs}#toolbar=0&navpanes=0"
            sidebar_items, sidebar_videos, sidebar_links = self._build_sidebar_context(
                items, videos, links, active_kind=selected.get('kind'), active_id=selected.get('id'), view_base=view_base,
            )
            page_html = request.env['ir.qweb']._render('bunna_kms_lms.kms_multimedia_secure_viewer', {
                'title': lib.title or '',
                'wm_text': wm_text or '',
                'sel_dl_url': sel_dl_url,
                'dl_all_url': dl_all_url,
                'can_dl': can_dl_lib,
                'sidebar_items': sidebar_items,
                'sidebar_videos': sidebar_videos,
                'sidebar_links': sidebar_links,
                'viewer_src': viewer_src,
            })
            return Response(page_html, headers=[('Content-Type', 'text/html; charset=utf-8'), ('Cache-Control', 'no-store')])

        page_html = request.env['ir.qweb']._render('bunna_kms_lms.kms_library_secure_viewer', {
            'lib_id': lib.id,
            'lib_title': lib.title or '',
            'wm_text': wm_text,
        })
        return Response(page_html, headers=[('Content-Type', 'text/html; charset=utf-8')])

    @http.route('/kms/library/download/<int:lib_id>', type='http', auth='user', methods=['GET', 'POST'])
    def download_library_material(self, lib_id, dl_token='', attachment_id=0, **kwargs):
        lib = request.env['kms.digital.library'].sudo().browse(lib_id)
        if not lib.exists():
            return request.not_found()

        items = lib._get_all_download_items()
        att_id_int = int(attachment_id) if str(attachment_id or '').isdigit() else 0
        if att_id_int:
            items = [it for it in items if it.get('kind') == 'attachment' and it.get('id') == att_id_int]
        if not items:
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

        company = lib.company_id or request.env.company
        wm_text = self._build_watermark_text(company, 'DIGITAL LIBRARY', lib.title, request.env.user)
        lib.sudo().write({'download_count': lib.download_count + 1})

        if len(items) > 1:
            request.env['kms.lms.audit.log'].log_event(
                action='download', subsystem='kms_lib', res_model='kms.digital.library',
                res_id=lib.id, document_name=lib.title, company_id=company.id,
                details=f"Digital library ZIP bundle ({len(items)} files) downloaded by {request.env.user.name}.",
            )
            return self._build_zip_download_response(
                items, lib.title, lib.title, wm_text,
                user_pw if lib.is_encrypted else '', company, fallback_text=lib.extracted_text or lib.abstract,
            )

        single = items[0]
        src_name = single.get('name') or lib.title
        disk_path = single.get('disk_path')
        fsize = single.get('file_size_bytes') or 0
        if single.get('is_video') or (disk_path and fsize > MAX_INLINE_WATERMARK_BYTES):
            request.env['kms.lms.audit.log'].log_event(
                action='download', subsystem='kms_lib', res_model='kms.digital.library',
                res_id=lib.id, document_name=lib.title, company_id=company.id,
                details=f"Digital library large file '{src_name}' downloaded by {request.env.user.name}.",
            )
            if disk_path and os.path.isfile(disk_path):
                return self._serve_media_range_from_path(
                    disk_path,
                    mimetype=single.get('mimetype') or 'application/octet-stream',
                    download_filename=src_name,
                )
            raw_bytes = base64.b64decode(single['datas'])
            return self._serve_media_range(raw_bytes, mimetype=single.get('mimetype') or 'video/mp4', download_filename=src_name)

        if disk_path and os.path.isfile(disk_path):
            with open(disk_path, 'rb') as fp:
                raw_bytes = fp.read()
        else:
            raw_bytes = base64.b64decode(single['datas'])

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
        Supports >5 GB videos streamed directly from disk with constant RAM.
        """
        asset = request.env['lms.video.asset'].sudo().browse(video_id)
        if not asset.exists() or not asset._has_video_content():
            return request.not_found()

        if asset.company_id and request.env.user.company_ids and asset.company_id not in request.env.user.company_ids and not request.env.user.has_group('base.group_system'):
            return Response("Access Denied", status=403)

        request.env['kms.lms.audit.log'].log_event(
            action='stream_video',
            subsystem='lms_course',
            res_model='lms.video.asset',
            res_id=asset.id,
            document_name=asset.name,
            company_id=asset.company_id.id,
            details=f"Video stream chunk ({quality or asset.resolution}) requested by {request.env.user.name}."
        )

        src = asset.get_stream_source(quality=quality)
        if src.get('disk_path'):
            return self._serve_media_range_from_path(src['disk_path'], mimetype=src.get('mimetype') or 'video/mp4')

        raw_bytes = base64.b64decode(src['binary'])
        return self._serve_media_range(raw_bytes, mimetype=src.get('mimetype') or 'video/mp4')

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

    @http.route('/kms/video/progress', type='http', auth='user', methods=['POST'], csrf=True)
    def save_shared_video_progress(self, **kwargs):
        """Persist per-user video resume position & max-watched timestamp (supports fetch & sendBeacon)."""
        payload = dict(kwargs or {})
        if not payload.get('video_id'):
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
        if not asset.exists() or not asset._has_video_content():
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
        csrf_token = html.escape(request.csrf_token())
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
<body>
<div class="topbar"><strong>{safe_title}<span id="kmsResumeBadge" class="resume-pill"></span></strong><span>KMS Protected Video Viewer</span></div>
<div class="wm">{wm_text}</div>
<div class="wrap">
  <video id="kmsStreamVideo" {video_controls_attr} disablePictureInPicture data-video-id="{asset.id}" data-anti-skip="{anti_skip_flag}" data-max-watched="{max_sec:.2f}" data-resume-at="{resume_sec:.2f}" data-csrf-token="{csrf_token}" src="/lms/video/stream/{asset.id}?quality=720p"></video>
  {locked_bar_html}
  {warn_div}
</div>
<div class="overlay">{wm_text}</div>
<script src="/bunna_kms_lms/static/src/js/kms_video_player.js"></script>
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
            denied_html = request.env['ir.qweb']._render('bunna_kms_lms.kms_access_denied_page', {
                'reason': reason,
            })
            return Response(denied_html, status=403, headers=[('Content-Type', 'text/html; charset=utf-8')])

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

    @http.route('/kms_lms/idp/certificate/preview/<int:line_id>', type='http', auth='user', readonly=True)
    def idp_certificate_preview(self, line_id, **kwargs):
        """Stream an IDP-linked Earned LMS Certificate PDF inline (without forcing download)."""
        line = request.env['hr.career.idp.line'].browse(line_id)
        if not line.exists():
            return request.not_found()
        try:
            line.check_access('read')
        except Exception:
            return Response("Access Denied.", status=403)
        cert = line.sudo().lms_certificate_id
        if not cert:
            return request.not_found()
        if cert.status == 'revoked':
            return Response("This certificate has been revoked.", status=403)
        pdf_bytes, _ext = request.env['ir.actions.report'].sudo()._render_qweb_pdf(
            'bunna_kms_lms.action_report_lms_certificate',
            res_ids=[cert.id],
        )
        safe_name = re.sub(r'[^A-Za-z0-9._-]+', '_', cert.certificate_number or f'LMS_Cert_{cert.id}')
        return Response(
            pdf_bytes,
            headers=[
                ('Content-Type', 'application/pdf'),
                ('Content-Disposition', f'inline; filename="Certificate_{safe_name}.pdf"'),
                ('X-Content-Type-Options', 'nosniff'),
                ('Cache-Control', 'no-store'),
            ],
        )

    # -------------------------------------------------------------------------
    # CHUNKED LARGE-FILE UPLOAD (>5 GB) FOR KMS DOCUMENTS & LMS VIDEOS
    # -------------------------------------------------------------------------
    def _validate_upload_id(self, upload_id):
        if not upload_id or not re.fullmatch(r'[0-9a-f]{32}', str(upload_id)):
            return None, None
        tmp_dir = get_tmp_root(request.env)
        meta_path = os.path.join(tmp_dir, f'{upload_id}.json')
        part_path = os.path.join(tmp_dir, f'{upload_id}.part')
        if not os.path.isfile(meta_path):
            return None, None
        return meta_path, part_path

    @http.route('/kms_lms/upload/init', type='jsonrpc', auth='user', methods=['POST'])
    def chunk_upload_init(self, filename='', file_size=0, target_model='', res_id=0, mimetype='', **kwargs):
        if target_model not in ALLOWED_CHUNK_TARGET_MODELS:
            return {'ok': False, 'error': _('Unsupported upload target model.')}
        Model = request.env[target_model]
        try:
            target_res_id = int(res_id) if str(res_id or '').isdigit() else 0
        except Exception:
            target_res_id = 0
        try:
            if target_res_id:
                Model.browse(target_res_id).check_access('write')
            else:
                Model.check_access('create')
        except Exception as exc:
            return {'ok': False, 'error': str(exc)}

        safe_name = sanitize_filename(filename)
        if target_model in ('lms.video.asset', 'lms.video.rendition'):
            lower_fn = (filename or '').lower()
            if any(bad in lower_fn for bad in ('youtube.com', 'youtu.be', 'vimeo.com', 'http://', 'https://')):
                return {'ok': False, 'error': _('External video URLs are prohibited.')}

        expected_size = int(file_size or 0)
        if expected_size <= 0:
            return {'ok': False, 'error': _('Cannot upload an empty file.')}

        company = request.env.company
        max_mb = company.kms_max_upload_size_mb if company.kms_max_upload_size_mb is not None else 10240
        if max_mb and max_mb > 0 and expected_size > max_mb * 1024 * 1024:
            return {
                'ok': False,
                'error': _('File size (%.2f GB) exceeds the configured KMS/LMS limit of %s MB (%.2f GB).') % (
                    expected_size / (1024.0 ** 3), max_mb, max_mb / 1024.0,
                ),
            }

        filestore = get_filestore_root(request.env)
        try:
            free_bytes = shutil.disk_usage(filestore).free
            if free_bytes < expected_size + (128 * 1024 * 1024):
                return {'ok': False, 'error': _('Insufficient server disk space available in Odoo filestore.')}
        except Exception:
            pass

        cleanup_stale_tmp_files(request.env)
        upload_id = uuid.uuid4().hex
        tmp_dir = get_tmp_root(request.env)
        meta_path = os.path.join(tmp_dir, f'{upload_id}.json')
        part_path = os.path.join(tmp_dir, f'{upload_id}.part')
        meta = {
            'upload_id': upload_id,
            'user_id': request.env.user.id,
            'filename': (os.path.basename((filename or '').strip()) or safe_name)[:255],
            'file_size': expected_size,
            'target_model': target_model,
            'res_id': target_res_id,
            'mimetype': (mimetype or '').strip()[:128],
            'received_bytes': 0,
        }
        with open(part_path, 'wb'):
            pass
        with open(meta_path, 'w', encoding='utf-8') as mf:
            json.dump(meta, mf)
        return {
            'ok': True,
            'upload_id': upload_id,
            'chunk_size': UPLOAD_CHUNK_SIZE,
        }

    @http.route('/kms_lms/upload/chunk', type='http', auth='user', methods=['POST'], max_content_length=64 * 1024 * 1024)
    def chunk_upload_part(self, upload_id='', offset=0, **kwargs):
        meta_path, part_path = self._validate_upload_id(upload_id)
        if not meta_path or not os.path.isfile(part_path):
            return request.make_json_response({'ok': False, 'error': 'Invalid or expired upload session.'}, status=404)
        with open(meta_path, 'r', encoding='utf-8') as mf:
            meta = json.load(mf)
        if meta.get('user_id') != request.env.user.id:
            return request.make_json_response({'ok': False, 'error': 'Access denied for upload session.'}, status=403)

        chunk_file = request.httprequest.files.get('chunk')
        if not chunk_file:
            return request.make_json_response({'ok': False, 'error': 'Missing chunk payload.'}, status=400)

        try:
            write_offset = int(offset or 0)
        except ValueError:
            return request.make_json_response({'ok': False, 'error': 'Invalid chunk offset.'}, status=400)

        expected_size = int(meta.get('file_size') or 0)
        bytes_written = 0
        with open(part_path, 'r+b') as pf:
            pf.seek(write_offset)
            while True:
                buf = chunk_file.stream.read(STREAM_CHUNK_SIZE)
                if not buf:
                    break
                if write_offset + bytes_written + len(buf) > expected_size:
                    return request.make_json_response({'ok': False, 'error': 'Upload exceeds declared file size.'}, status=400)
                pf.write(buf)
                bytes_written += len(buf)

        new_received = write_offset + bytes_written
        meta['received_bytes'] = max(int(meta.get('received_bytes') or 0), new_received)
        with open(meta_path, 'w', encoding='utf-8') as mf:
            json.dump(meta, mf)
        return request.make_json_response({'ok': True, 'received_bytes': meta['received_bytes']})

    @http.route('/kms_lms/upload/complete', type='jsonrpc', auth='user', methods=['POST'])
    def chunk_upload_complete(self, upload_id='', res_id=0, **kwargs):
        meta_path, part_path = self._validate_upload_id(upload_id)
        if not meta_path or not os.path.isfile(part_path):
            return {'ok': False, 'error': _('Upload session not found or expired.')}
        with open(meta_path, 'r', encoding='utf-8') as mf:
            meta = json.load(mf)
        if meta.get('user_id') != request.env.user.id:
            return {'ok': False, 'error': _('Access denied for upload session.')}

        expected_size = int(meta.get('file_size') or 0)
        actual_size = os.path.getsize(part_path)
        if actual_size != expected_size:
            return {
                'ok': False,
                'error': _('Incomplete upload (%s of %s bytes received).') % (actual_size, expected_size),
            }

        filename = meta['filename']
        target_model = meta['target_model']
        target_res_id = int(res_id or meta.get('res_id') or 0)
        relpath, final_path = allocate_media_path(request.env, filename)
        shutil.move(part_path, final_path)
        try:
            os.unlink(meta_path)
        except OSError:
            pass

        detected_mime = sniff_mimetype_from_path(final_path, filename) or meta.get('mimetype') or 'application/octet-stream'

        if target_model in ('lms.video.asset', 'lms.video.rendition'):
            duration_sec = extract_mp4_duration_from_path(final_path)
            if target_res_id:
                rec = request.env[target_model].browse(target_res_id).exists()
                if rec:
                    rec.check_access('write')
                    write_vals = {
                        'storage_relpath': relpath,
                        'video_filename': filename,
                        'file_size_bytes': float(actual_size),
                        'mimetype': detected_mime,
                    }
                    if target_model == 'lms.video.asset' and duration_sec > 0:
                        write_vals['duration_seconds'] = duration_sec
                    rec.write(write_vals)
            return {
                'ok': True,
                'storage_relpath': relpath,
                'filename': filename,
                'file_size_bytes': actual_size,
                'file_size_mb': round(actual_size / (1024.0 * 1024.0), 2),
                'duration_seconds': duration_sec,
                'mimetype': detected_mime,
            }

        # kms.document or kms.digital.library -> register ir.attachment backed by disk relpath
        att = request.env['ir.attachment'].sudo().create({
            'name': filename,
            'mimetype': detected_mime,
            'type': 'binary',
            'kms_storage_relpath': relpath,
            'kms_file_size_bytes': float(actual_size),
            'file_size': actual_size if actual_size <= 2147483647 else 0,
            'res_model': target_model,
            'res_id': target_res_id or 0,
        })
        return {
            'ok': True,
            'attachment': {
                'id': att.id,
                'name': att.name,
                'mimetype': att.mimetype,
                'file_size_bytes': actual_size,
            },
        }

    @http.route('/kms_lms/upload/abort', type='jsonrpc', auth='user', methods=['POST'])
    def chunk_upload_abort(self, upload_id='', **kwargs):
        meta_path, part_path = self._validate_upload_id(upload_id)
        if not meta_path:
            return {'ok': True}
        try:
            with open(meta_path, 'r', encoding='utf-8') as mf:
                meta = json.load(mf)
            if meta.get('user_id') == request.env.user.id:
                for p in (part_path, meta_path):
                    if p and os.path.isfile(p):
                        os.unlink(p)
        except Exception:
            pass
        return {'ok': True}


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
