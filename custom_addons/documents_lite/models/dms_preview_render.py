import base64
import csv
import html
import io
import os
import re
import shutil
import subprocess
import tempfile
import zipfile

from lxml import etree

OFFICE_PREVIEW_EXTENSIONS = {
    'xls', 'xlsx', 'ods', 'csv',
    'doc', 'docx', 'odt', 'rtf',
    'ppt', 'pptx', 'odp',
}

MAX_SHEET_COUNT = 20
MAX_SHEET_ROWS = 500
MAX_SHEET_COLS = 50
MAX_ODF_REPEAT = 50

_CSS = """
* { box-sizing: border-box; }
html, body {
    margin: 0; padding: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
    font-size: 13px; line-height: 1.5; color: #1f2937; background: #f3f4f6;
}
.dms-wrap { padding: 16px; max-width: 1200px; margin: 0 auto; }
.dms-notice {
    margin-bottom: 12px; padding: 8px 12px; border-radius: 6px;
    background: #eff6ff; border: 1px solid #bfdbfe; color: #1e40af; font-size: 12px;
}
.dms-sheet-wrap {
    background: #fff; border: 1px solid #d1d5db; border-radius: 8px;
    overflow: hidden; box-shadow: 0 1px 3px rgba(0,0,0,0.08);
}
.sheet-radio { display: none; }
.sheet-tabs {
    display: flex; flex-wrap: wrap; gap: 2px; padding: 8px 10px 0;
    background: #f9fafb; border-bottom: 1px solid #d1d5db;
}
.sheet-tab {
    padding: 6px 14px; font-size: 12px; font-weight: 600; color: #4b5563;
    border: 1px solid transparent; border-bottom: 0; border-radius: 6px 6px 0 0;
    cursor: pointer; user-select: none; background: transparent;
}
.sheet-tab:hover { background: #e5e7eb; color: #111827; }
.sheet-panel { display: none; overflow: auto; max-height: calc(100vh - 96px); }
.sheet-table { border-collapse: collapse; width: max-content; min-width: 100%; font-size: 12.5px; }
.sheet-table th, .sheet-table td {
    border: 1px solid #e5e7eb; padding: 5px 10px; text-align: left;
    vertical-align: top; white-space: pre-wrap; max-width: 340px; word-break: break-word;
}
.sheet-table thead th {
    position: sticky; top: 0; z-index: 2;
    background: #f3f4f6; color: #374151; font-weight: 600; text-align: center;
}
.sheet-table tbody th.row-num {
    position: sticky; left: 0; z-index: 1;
    background: #f9fafb; color: #6b7280; font-weight: 500; text-align: right; min-width: 40px;
}
.sheet-table tbody tr:nth-child(even) td { background: #fafafa; }
.sheet-table tbody tr:hover td { background: #f0fdf4; }
.dms-doc-page {
    background: #fff; border: 1px solid #e5e7eb; border-radius: 8px;
    padding: 28px 36px; box-shadow: 0 1px 4px rgba(0,0,0,0.08);
    max-width: 860px; margin: 0 auto;
}
.dms-doc-page h1 { font-size: 1.5rem; margin: 0.9em 0 0.4em; color: #111827; }
.dms-doc-page h2 { font-size: 1.25rem; margin: 0.8em 0 0.35em; color: #1f2937; }
.dms-doc-page h3, .dms-doc-page h4 { font-size: 1.05rem; margin: 0.7em 0 0.3em; color: #374151; }
.dms-doc-page p { margin: 0.45em 0; white-space: pre-wrap; }
.dms-doc-page ul, .dms-doc-page ol { margin: 0.5em 0 0.5em 1.4em; padding: 0; }
.dms-doc-page table { border-collapse: collapse; width: 100%; margin: 12px 0; font-size: 12.5px; }
.dms-doc-page td, .dms-doc-page th { border: 1px solid #d1d5db; padding: 6px 8px; text-align: left; }
.dms-doc-page tr:first-child td { background: #f9fafb; font-weight: 600; }
.dms-doc-page img { max-width: 100%; height: auto; border-radius: 4px; margin: 8px 0; }
.dms-slide {
    background: #fff; border: 1px solid #d1d5db; border-radius: 10px;
    padding: 24px 28px; margin: 0 auto 16px; max-width: 880px;
    box-shadow: 0 2px 6px rgba(0,0,0,0.07);
}
.dms-slide-num {
    display: inline-block; font-size: 11px; font-weight: 700; text-transform: uppercase;
    letter-spacing: 0.05em; color: #d9731e; background: #fff7ed;
    border: 1px solid #fed7aa; padding: 2px 8px; border-radius: 999px; margin-bottom: 10px;
}
.dms-empty {
    background: #fff; border: 1px solid #e5e7eb; border-radius: 8px;
    padding: 32px; text-align: center; color: #6b7280; max-width: 640px; margin: 24px auto;
}
"""


def _col_letter(idx):
    """Return 1-based Excel column letters (1 -> A, 27 -> AA)."""
    out = []
    n = idx
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out.append(chr(65 + rem))
    return ''.join(reversed(out))


def _wrap_html(title, body_html):
    return (
        '<!DOCTYPE html><html><head><meta charset="utf-8">'
        f'<title>{html.escape(title or "Preview")}</title>'
        f'<style>{_CSS}</style></head>'
        f'<body><div class="dms-wrap">{body_html}</div></body></html>'
    )


def _render_sheets_html(sheets, notices=None):
    """Render [(sheet_name, [[cell, ...], ...]), ...] with pure CSS multi-sheet tabs."""
    if not sheets:
        return '<div class="dms-empty">This spreadsheet contains no data.</div>'

    notices = notices or []
    parts = []
    for note in notices:
        parts.append(f'<div class="dms-notice">{html.escape(note)}</div>')

    radios = []
    tabs = []
    panels = []
    tab_rules = []
    for idx, (name, rows) in enumerate(sheets):
        rid = f'dms_s{idx}'
        checked = ' checked="checked"' if idx == 0 else ''
        radios.append(f'<input type="radio" name="dms_sheet" id="{rid}" class="sheet-radio"{checked}/>')
        tabs.append(f'<label for="{rid}" class="sheet-tab">{html.escape(name or f"Sheet {idx + 1}")}</label>')
        tab_rules.append(
            f'#{rid}:checked ~ .sheet-tabs label[for="{rid}"] '
            '{ background: #fff; color: #111827; border-color: #d1d5db; margin-bottom: -1px; padding-bottom: 7px; }'
            f'#{rid}:checked ~ .sheet-panels .sheet-panel[data-idx="{idx}"] {{ display: block; }}'
        )

        max_cols = max((len(r) for r in rows), default=1)
        max_cols = max(1, min(max_cols, MAX_SHEET_COLS))
        header_cells = ['<th class="row-num"></th>'] + [
            f'<th>{_col_letter(c + 1)}</th>' for c in range(max_cols)
        ]
        body_rows = []
        for r_idx, row in enumerate(rows[:MAX_SHEET_ROWS], start=1):
            tds = [f'<th class="row-num">{r_idx}</th>']
            for c_idx in range(max_cols):
                val = row[c_idx] if c_idx < len(row) else ''
                tds.append(f'<td>{html.escape("" if val is None else str(val))}</td>')
            body_rows.append(f'<tr>{"".join(tds)}</tr>')
        if not body_rows:
            body_rows.append(f'<tr><th class="row-num">1</th><td colspan="{max_cols}"></td></tr>')
        panels.append(
            f'<div class="sheet-panel" data-idx="{idx}">'
            f'<table class="sheet-table"><thead><tr>{"".join(header_cells)}</tr></thead>'
            f'<tbody>{"".join(body_rows)}</tbody></table></div>'
        )

    parts.append(
        f'<style>{"".join(tab_rules)}</style>'
        f'<div class="dms-sheet-wrap">'
        f'{"".join(radios)}'
        f'<div class="sheet-tabs">{"".join(tabs)}</div>'
        f'<div class="sheet-panels">{"".join(panels)}</div>'
        f'</div>'
    )
    return ''.join(parts)


def _preview_xlsx(raw):
    from openpyxl import load_workbook  # noqa: PLC0415

    wb = load_workbook(io.BytesIO(raw), data_only=True, read_only=True)
    sheets = []
    truncated = False
    try:
        for ws in wb.worksheets[:MAX_SHEET_COUNT]:
            rows = []
            for r_idx, row in enumerate(ws.iter_rows(values_only=True)):
                if r_idx >= MAX_SHEET_ROWS:
                    truncated = True
                    break
                if len(row) > MAX_SHEET_COLS:
                    truncated = True
                rows.append(list(row[:MAX_SHEET_COLS]))
            # Trim trailing completely empty rows for cleaner display
            while rows and not any(v is not None and v != '' for v in rows[-1]):
                rows.pop()
            sheets.append((ws.title, rows))
        if len(wb.worksheets) > MAX_SHEET_COUNT:
            truncated = True
    finally:
        wb.close()
    notices = [f'Preview truncated to {MAX_SHEET_ROWS} rows, {MAX_SHEET_COLS} columns, and {MAX_SHEET_COUNT} sheets.'] if truncated else []
    return _render_sheets_html(sheets, notices)


def _preview_xls(raw):
    import xlrd  # noqa: PLC0415

    wb = xlrd.open_workbook(file_contents=raw)
    sheets = []
    truncated = wb.nsheets > MAX_SHEET_COUNT
    for s_idx in range(min(wb.nsheets, MAX_SHEET_COUNT)):
        ws = wb.sheet_by_index(s_idx)
        if ws.nrows > MAX_SHEET_ROWS or ws.ncols > MAX_SHEET_COLS:
            truncated = True
        rows = []
        for r_idx in range(min(ws.nrows, MAX_SHEET_ROWS)):
            row_vals = []
            for c_idx in range(min(ws.ncols, MAX_SHEET_COLS)):
                cell = ws.cell(r_idx, c_idx)
                val = cell.value
                if cell.ctype == xlrd.XL_CELL_DATE:
                    try:
                        val = xlrd.xldate_as_datetime(val, wb.datemode).strftime('%Y-%m-%d %H:%M:%S').replace(' 00:00:00', '')
                    except Exception:
                        pass
                elif isinstance(val, float) and val.is_integer():
                    val = int(val)
                row_vals.append(val)
            rows.append(row_vals)
        sheets.append((ws.name, rows))
    notices = [f'Preview truncated to {MAX_SHEET_ROWS} rows, {MAX_SHEET_COLS} columns, and {MAX_SHEET_COUNT} sheets.'] if truncated else []
    return _render_sheets_html(sheets, notices)


def _preview_csv(raw):
    text = None
    for enc in ('utf-8-sig', 'utf-8', 'cp1252', 'latin-1'):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw.decode('utf-8', errors='replace')
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=',;\t|')
        reader = csv.reader(io.StringIO(text), dialect)
    except csv.Error:
        reader = csv.reader(io.StringIO(text))

    rows = []
    truncated = False
    for r_idx, row in enumerate(reader):
        if r_idx >= MAX_SHEET_ROWS:
            truncated = True
            break
        if len(row) > MAX_SHEET_COLS:
            truncated = True
        rows.append(row[:MAX_SHEET_COLS])
    notices = [f'Preview truncated to {MAX_SHEET_ROWS} rows and {MAX_SHEET_COLS} columns.'] if truncated else []
    return _render_sheets_html([('CSV', rows)], notices)


def _preview_ods(raw):
    ns = {
        'office': 'urn:oasis:names:tc:opendocument:xmlns:office:1.0',
        'table': 'urn:oasis:names:tc:opendocument:xmlns:table:1.0',
        'text': 'urn:oasis:names:tc:opendocument:xmlns:text:1.0',
    }
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        root = etree.fromstring(zf.read('content.xml'))

    sheets = []
    truncated = False
    for tbl in root.xpath('.//table:table', namespaces=ns)[:MAX_SHEET_COUNT]:
        name = tbl.get(f'{{{ns["table"]}}}name') or f'Sheet {len(sheets) + 1}'
        rows = []
        for tr in tbl.xpath('./table:table-row', namespaces=ns):
            if len(rows) >= MAX_SHEET_ROWS:
                truncated = True
                break
            row_rep = min(int(tr.get(f'{{{ns["table"]}}}number-rows-repeated', '1') or 1), MAX_ODF_REPEAT)
            row_vals = []
            for tc in tr.xpath('./table:table-cell | ./table:covered-table-cell', namespaces=ns):
                if len(row_vals) >= MAX_SHEET_COLS:
                    truncated = True
                    break
                col_rep = min(int(tc.get(f'{{{ns["table"]}}}number-columns-repeated', '1') or 1), MAX_ODF_REPEAT)
                txt = ' '.join(''.join(p.itertext()) for p in tc.xpath('./text:p', namespaces=ns))
                if not txt:
                    txt = ''.join(tc.itertext()).strip()
                for _ in range(col_rep):
                    if len(row_vals) >= MAX_SHEET_COLS:
                        break
                    row_vals.append(txt)
            # Only repeat non-empty rows to avoid trailing bloat
            if not any(row_vals):
                row_rep = 1
            for _ in range(row_rep):
                if len(rows) >= MAX_SHEET_ROWS:
                    truncated = True
                    break
                rows.append(list(row_vals))
        while rows and not any(rows[-1]):
            rows.pop()
        sheets.append((name, rows))
    notices = [f'Preview truncated to {MAX_SHEET_ROWS} rows and {MAX_SHEET_COLS} columns.'] if truncated else []
    return _render_sheets_html(sheets, notices)


def _docx_runs_html(p_el, ns):
    chunks = []
    for r in p_el.xpath('.//w:r', namespaces=ns):
        parts = []
        for node in r:
            tag = etree.QName(node).localname
            if tag == 't':
                parts.append(node.text or '')
            elif tag == 'tab':
                parts.append('\t')
            elif tag == 'br':
                parts.append('\n')
        txt = ''.join(parts)
        if not txt:
            continue
        esc = html.escape(txt).replace('\n', '<br/>')
        rpr = r.find('w:rPr', namespaces=ns)
        if rpr is not None:
            if rpr.find('w:b', namespaces=ns) is not None:
                esc = f'<strong>{esc}</strong>'
            if rpr.find('w:i', namespaces=ns) is not None:
                esc = f'<em>{esc}</em>'
            if rpr.find('w:u', namespaces=ns) is not None:
                esc = f'<u>{esc}</u>'
        chunks.append(esc)
    return ''.join(chunks)


def _preview_docx(raw):
    ns = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        root = etree.fromstring(zf.read('word/document.xml'))

    body = root.find('w:body', namespaces=ns)
    if body is None:
        return '<div class="dms-empty">Empty document.</div>'

    parts = ['<div class="dms-doc-page">']
    for child in body:
        tag = etree.QName(child).localname
        if tag == 'p':
            pstyle = child.xpath('./w:pPr/w:pStyle/@w:val', namespaces=ns)
            style = pstyle[0] if pstyle else ''
            inner = _docx_runs_html(child, ns)
            if not inner.strip():
                parts.append('<p>&nbsp;</p>')
            elif style.lower().startswith('heading1') or style == 'Title':
                parts.append(f'<h1>{inner}</h1>')
            elif style.lower().startswith('heading2') or style == 'Subtitle':
                parts.append(f'<h2>{inner}</h2>')
            elif style.lower().startswith('heading'):
                parts.append(f'<h3>{inner}</h3>')
            elif child.xpath('./w:pPr/w:numPr', namespaces=ns):
                parts.append(f'<p>&bull; {inner}</p>')
            else:
                parts.append(f'<p>{inner}</p>')
        elif tag == 'tbl':
            parts.append('<table>')
            for tr in child.xpath('./w:tr', namespaces=ns):
                parts.append('<tr>')
                for tc in tr.xpath('./w:tc', namespaces=ns):
                    cell_p = [_docx_runs_html(p, ns) for p in tc.xpath('./w:p', namespaces=ns)]
                    parts.append(f'<td>{"<br/>".join(c for c in cell_p if c)}</td>')
                parts.append('</tr>')
            parts.append('</table>')
    parts.append('</div>')
    return ''.join(parts)


def _preview_odt(raw):
    ns = {
        'office': 'urn:oasis:names:tc:opendocument:xmlns:office:1.0',
        'text': 'urn:oasis:names:tc:opendocument:xmlns:text:1.0',
        'table': 'urn:oasis:names:tc:opendocument:xmlns:table:1.0',
    }
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        root = etree.fromstring(zf.read('content.xml'))

    body = root.find('.//office:text', namespaces=ns)
    if body is None:
        return '<div class="dms-empty">Empty document.</div>'

    parts = ['<div class="dms-doc-page">']
    for child in body:
        tag = etree.QName(child).localname
        if tag == 'h':
            lvl = min(max(int(child.get(f'{{{ns["text"]}}}outline-level', '1') or 1), 1), 4)
            parts.append(f'<h{lvl}>{html.escape("".join(child.itertext()))}</h{lvl}>')
        elif tag == 'p':
            txt = ''.join(child.itertext())
            parts.append(f'<p>{html.escape(txt) if txt.strip() else "&nbsp;"}</p>')
        elif tag == 'list':
            parts.append('<ul>')
            for li in child.xpath('.//text:list-item', namespaces=ns):
                parts.append(f'<li>{html.escape(" ".join("".join(p.itertext()) for p in li.xpath("./text:p", namespaces=ns)))}</li>')
            parts.append('</ul>')
        elif tag == 'table':
            parts.append('<table>')
            for tr in child.xpath('./table:table-row', namespaces=ns):
                parts.append('<tr>')
                for tc in tr.xpath('./table:table-cell', namespaces=ns):
                    parts.append(f'<td>{html.escape(" ".join(tc.itertext()))}</td>')
                parts.append('</tr>')
            parts.append('</table>')
    parts.append('</div>')
    return ''.join(parts)


def _rtf_to_text(raw):
    """Lightweight RTF text extractor handling \\par, \\tab, \\'xx and \\uN escapes."""
    src = raw.decode('latin-1', errors='replace')
    skip_dest = {
        'fonttbl', 'colortbl', 'stylesheet', 'info', 'pict', 'object',
        'header', 'footer', 'headerl', 'headerr', 'headerf',
        'footerl', 'footerr', 'footerf', 'footnote', 'fldinst',
    }
    stack = []
    ignorable = False
    uc_skip = 1
    skip_chars = 0
    out = []
    i = 0
    n = len(src)
    while i < n:
        ch = src[i]
        if ch == '{':
            stack.append((ignorable, uc_skip))
            i += 1
        elif ch == '}':
            if stack:
                ignorable, uc_skip = stack.pop()
            skip_chars = 0
            i += 1
        elif ch == '\\':
            i += 1
            if i >= n:
                break
            nxt = src[i]
            if nxt in ('\\', '{', '}'):
                if not ignorable:
                    out.append(nxt)
                i += 1
            elif nxt == '*':
                ignorable = True
                i += 1
            elif nxt == "'":
                hex_part = src[i + 1:i + 3]
                if len(hex_part) == 2:
                    try:
                        b = bytes.fromhex(hex_part)
                        if not ignorable:
                            out.append(b.decode('cp1252', errors='replace'))
                    except ValueError:
                        pass
                i += 3
            elif nxt in ('\r', '\n'):
                if not ignorable:
                    out.append('\n')
                i += 1
            else:
                m = re.match(r'([a-zA-Z]+)(-?\d+)? ?', src[i:])
                if not m:
                    i += 1
                    continue
                word, param = m.group(1), m.group(2)
                i += len(m.group(0))
                if word in skip_dest:
                    ignorable = True
                elif word == 'uc' and param is not None:
                    uc_skip = max(0, int(param))
                elif word == 'u' and param is not None:
                    code = int(param)
                    if code < 0:
                        code += 65536
                    if not ignorable:
                        out.append(chr(code))
                    skip_chars = uc_skip
                elif not ignorable:
                    if word in ('par', 'line'):
                        out.append('\n')
                    elif word == 'tab':
                        out.append('\t')
        elif ch in ('\r', '\n'):
            i += 1
        else:
            if skip_chars > 0:
                skip_chars -= 1
            elif not ignorable:
                out.append(ch)
            i += 1
    return ''.join(out)


def _preview_rtf(raw):
    text = _rtf_to_text(raw).strip()
    if not text:
        return '<div class="dms-empty">Empty RTF document.</div>'
    paras = ''.join(f'<p>{html.escape(p) if p else "&nbsp;"}</p>' for p in text.splitlines())
    return f'<div class="dms-doc-page">{paras}</div>'


def _preview_pptx(raw):
    ns = {
        'a': 'http://schemas.openxmlformats.org/drawingml/2006/main',
        'p': 'http://schemas.openxmlformats.org/presentationml/2006/main',
    }
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        slide_names = [
            name for name in zf.namelist()
            if re.match(r'^ppt/slides/slide\d+\.xml$', name)
        ]
        slide_names.sort(key=lambda s: int(re.search(r'(\d+)\.xml$', s).group(1)))
        if not slide_names:
            return '<div class="dms-empty">No slides found in presentation.</div>'
        parts = []
        for idx, sname in enumerate(slide_names, start=1):
            root = etree.fromstring(zf.read(sname))
            parts.append(f'<div class="dms-slide"><div class="dms-slide-num">Slide {idx}</div>')
            paras = []
            for p_el in root.xpath('.//a:p', namespaces=ns):
                txt = ''.join(t.text or '' for t in p_el.xpath('.//a:t', namespaces=ns)).strip()
                if txt:
                    paras.append(txt)
            if paras:
                parts.append(f'<h3>{html.escape(paras[0])}</h3>')
                for line in paras[1:]:
                    parts.append(f'<p>{html.escape(line)}</p>')
            else:
                parts.append('<p class="text-muted">(Empty slide)</p>')
            parts.append('</div>')
    return ''.join(parts)


def _preview_odp(raw):
    ns = {
        'draw': 'urn:oasis:names:tc:opendocument:xmlns:drawing:1.0',
        'text': 'urn:oasis:names:tc:opendocument:xmlns:text:1.0',
    }
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        root = etree.fromstring(zf.read('content.xml'))
    pages = root.xpath('.//draw:page', namespaces=ns)
    if not pages:
        return '<div class="dms-empty">No slides found in presentation.</div>'
    parts = []
    for idx, page in enumerate(pages, start=1):
        parts.append(f'<div class="dms-slide"><div class="dms-slide-num">Slide {idx}</div>')
        paras = [
            ''.join(p.itertext()).strip()
            for p in page.xpath('.//text:p | .//text:h', namespaces=ns)
        ]
        paras = [p for p in paras if p]
        if paras:
            parts.append(f'<h3>{html.escape(paras[0])}</h3>')
            for line in paras[1:]:
                parts.append(f'<p>{html.escape(line)}</p>')
        else:
            parts.append('<p class="text-muted">(Empty slide)</p>')
        parts.append('</div>')
    return ''.join(parts)


def _convert_via_libreoffice(raw, ext):
    """If LibreOffice is installed on the host, convert legacy .doc/.ppt to .docx/.pptx in memory."""
    soffice = shutil.which('soffice') or shutil.which('libreoffice')
    if not soffice:
        return None
    target_ext = 'docx' if ext == 'doc' else 'pptx'
    with tempfile.TemporaryDirectory() as tmpdir:
        in_path = os.path.join(tmpdir, f'input.{ext}')
        with open(in_path, 'wb') as fh:
            fh.write(raw)
        try:
            subprocess.run(
                [soffice, '--headless', '--norestore', '--convert-to', target_ext, '--outdir', tmpdir, in_path],
                check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20,
            )
        except Exception:
            return None
        out_path = os.path.join(tmpdir, f'input.{target_ext}')
        if os.path.exists(out_path):
            with open(out_path, 'rb') as fh:
                return fh.read()
    return None


def _extract_legacy_ole_text(raw):
    """Fallback readable text extraction from legacy OLE2 .doc/.ppt binaries when LibreOffice is absent."""
    utf16_runs = re.findall(rb'(?:[\x20-\x7e\t]\x00){8,}', raw)
    lines = []
    for run in utf16_runs:
        txt = run.decode('utf-16-le', errors='ignore').strip()
        if txt and not any(tok in txt for tok in ('Microsoft Word', 'Root Entry', 'WordDocument', 'SummaryInformation')):
            lines.append(txt)
    if not lines:
        ascii_runs = re.findall(rb'[\x20-\x7e\r\n\t]{12,}', raw)
        for run in ascii_runs:
            txt = run.decode('cp1252', errors='ignore').strip()
            if txt:
                lines.append(txt)
    return lines


def _preview_legacy_ole(raw, ext):
    converted = _convert_via_libreoffice(raw, ext)
    if converted:
        return _preview_docx(converted) if ext == 'doc' else _preview_pptx(converted)
    lines = _extract_legacy_ole_text(raw)
    if not lines:
        return (
            f'<div class="dms-empty">Legacy .{html.escape(ext)} preview requires LibreOffice on the server '
            f'or saving as .{html.escape(ext)}x. Use Download to open this file locally.</div>'
        )
    notice = (
        f'<div class="dms-notice">Showing extracted text for legacy .{html.escape(ext)} file '
        f'(convert to .{html.escape(ext)}x for full formatting).</div>'
    )
    paras = ''.join(f'<p>{html.escape(line)}</p>' for line in lines[:1000])
    return f'{notice}<div class="dms-doc-page">{paras}</div>'


def render_office_preview_html(raw, filename, mimetype=''):
    """Render an Office/spreadsheet/document binary into safe standalone HTML for sandboxed iframe preview."""
    name = filename or ''
    ext = name.rsplit('.', 1)[-1].lower() if '.' in name else ''
    try:
        if ext == 'xlsx':
            body = _preview_xlsx(raw)
        elif ext == 'xls':
            body = _preview_xls(raw)
        elif ext == 'ods':
            body = _preview_ods(raw)
        elif ext == 'csv':
            body = _preview_csv(raw)
        elif ext == 'docx':
            body = _preview_docx(raw)
        elif ext == 'odt':
            body = _preview_odt(raw)
        elif ext == 'rtf':
            body = _preview_rtf(raw)
        elif ext == 'pptx':
            body = _preview_pptx(raw)
        elif ext == 'odp':
            body = _preview_odp(raw)
        elif ext in ('doc', 'ppt'):
            body = _preview_legacy_ole(raw, ext)
        else:
            body = '<div class="dms-empty">Preview is not supported for this file format.</div>'
    except Exception:
        body = '<div class="dms-empty">Unable to render preview for this file. You can download it instead.</div>'
    return _wrap_html(name or 'Preview', body)
