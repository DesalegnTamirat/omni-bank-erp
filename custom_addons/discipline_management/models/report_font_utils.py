# -*- coding: utf-8 -*-
import base64
import os
import shutil
import subprocess
import logging
from markupsafe import Markup
from odoo import api, models

_logger = logging.getLogger(__name__)

_BARLOW_CSS_CACHE = None
_MINUTE_CSS_CACHE = None
_LETTER_CSS_CACHE = None
_FONTS_REGISTERED = False


def _ensure_container_ethiopic_fonts():
    """Ensure bundled Ethiopic/Barlow .ttf fonts are registered in user fontconfig for wkhtmltopdf across all nodes."""
    global _FONTS_REGISTERED
    if _FONTS_REGISTERED:
        return
    _FONTS_REGISTERED = True
    try:
        if os.name == 'nt':
            return
        src_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "static", "src", "fonts"))
        if not os.path.isdir(src_dir):
            return
        target_dir = os.path.join(os.path.expanduser("~"), ".local", "share", "fonts", "discipline_management")
        os.makedirs(target_dir, exist_ok=True)
        copied = False
        for fname in os.listdir(src_dir):
            if fname.lower().endswith(('.ttf', '.otf')):
                src_p = os.path.join(src_dir, fname)
                dst_p = os.path.join(target_dir, fname)
                if not os.path.exists(dst_p):
                    shutil.copy2(src_p, dst_p)
                    copied = True
        if copied and shutil.which('fc-cache'):
            subprocess.run(['fc-cache', '-f', target_dir], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
    except Exception as e:
        _logger.debug("Font registration skipped: %s", e)


def _find_font(filename, win_fallback=None):
    """Universal font resolver looking in current module, recruitment, hr_employee_custom, and system fonts."""
    module_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    search_dirs = [
        os.path.join(module_dir, "static", "src", "fonts"),
        os.path.abspath(os.path.join(module_dir, "..", "custom_recruitment", "static", "src", "fonts")),
        os.path.abspath(os.path.join(module_dir, "..", "hr_employee_custom", "static", "src", "fonts")),
        "/usr/share/fonts/truetype",
        "/usr/local/share/fonts",
    ]
    for d in search_dirs:
        p = os.path.join(d, filename)
        if os.path.exists(p):
            return p
    if win_fallback and os.path.exists(win_fallback):
        return win_fallback
    return None


def _load_base64(path):
    if path and os.path.exists(path):
        try:
            with open(path, "rb") as f:
                return base64.b64encode(f.read()).decode("utf-8")
        except Exception as e:
            _logger.warning("Failed to read font file %s: %s", path, e)
    return ""


def get_barlow_font_faces_css():
    """Loads and base64-embeds the official Barlow font family (Recruitment style)."""
    global _BARLOW_CSS_CACHE
    if _BARLOW_CSS_CACHE:
        return _BARLOW_CSS_CACHE

    medium_b64 = _load_base64(_find_font("Barlow-Medium.ttf", r"C:\Windows\Fonts\Barlow-Medium.ttf"))
    reg_b64 = _load_base64(_find_font("Barlow-Regular.ttf", r"C:\Windows\Fonts\barlow.regular.ttf"))
    bold_b64 = _load_base64(_find_font("Barlow-Bold.ttf", r"C:\Windows\Fonts\barlow.bold.ttf"))

    css = []
    if medium_b64:
        css.append(f"""
@font-face {{
    font-family: 'Barlow Medium';
    src: url('data:font/truetype;charset=utf-8;base64,{medium_b64}') format('truetype');
    font-weight: normal;
    font-style: normal;
}}
@font-face {{
    font-family: 'Barlow Medium';
    src: url('data:font/truetype;charset=utf-8;base64,{bold_b64 or medium_b64}') format('truetype');
    font-weight: bold;
    font-style: normal;
}}
""")
    if reg_b64:
        css.append(f"""
@font-face {{
    font-family: 'Barlow';
    src: url('data:font/truetype;charset=utf-8;base64,{reg_b64}') format('truetype');
    font-weight: normal;
    font-style: normal;
}}
""")
    if bold_b64:
        css.append(f"""
@font-face {{
    font-family: 'Barlow';
    src: url('data:font/truetype;charset=utf-8;base64,{bold_b64}') format('truetype');
    font-weight: bold;
    font-style: normal;
}}
""")

    css.append("""
body, div, p, span, strong, td, th, li, a, h1, h2, h3, h4, h5, h6, .page, .article {
    font-family: 'Barlow Medium', 'Barlow', Arial, sans-serif !important;
}
""")
    _BARLOW_CSS_CACHE = Markup("".join(css))
    return _BARLOW_CSS_CACHE


def get_minute_font_faces_css():
    """Loads and base64-embeds the official Ethiopic Sadiss, Ebrima, and Barlow font families
    for 100% readable Amharic rendering across all operating systems (Linux Docker & Windows).
    Identical to custom_recruitment report_font_utils.
    """
    global _MINUTE_CSS_CACHE
    if _MINUTE_CSS_CACHE:
        return _MINUTE_CSS_CACHE
    _ensure_container_ethiopic_fonts()

    reg_b64 = _load_base64(_find_font("Ethiopic Sadiss Regular.ttf", r"C:\Windows\Fonts\Ethiopic Sadiss Regular.ttf"))
    light_b64 = _load_base64(_find_font("Ethiopic Sadiss Light.ttf", r"C:\Windows\Fonts\Ethiopic Sadiss Light.ttf"))
    ebrima_reg_b64 = _load_base64(_find_font("ebrima.ttf", r"C:\Windows\Fonts\ebrima.ttf"))
    ebrima_bd_b64 = _load_base64(_find_font("ebrimabd.ttf", r"C:\Windows\Fonts\ebrimabd.ttf"))
    barlow_med_b64 = _load_base64(_find_font("Barlow-Medium.ttf", r"C:\Windows\Fonts\Barlow-Medium.ttf"))
    barlow_bold_b64 = _load_base64(_find_font("Barlow-Bold.ttf", r"C:\Windows\Fonts\barlow.bold.ttf"))

    css = []
    if reg_b64:
        css.append(f"""
@font-face {{
    font-family: 'Ethiopic Sadiss';
    src: url('data:font/truetype;charset=utf-8;base64,{reg_b64}') format('truetype');
    font-weight: normal;
    font-style: normal;
}}
@font-face {{
    font-family: 'Ethiopic Sadiss';
    src: url('data:font/truetype;charset=utf-8;base64,{reg_b64}') format('truetype');
    font-weight: bold;
    font-style: normal;
}}
""")
    if light_b64:
        css.append(f"""
@font-face {{
    font-family: 'Ethiopic Sadiss Light';
    src: url('data:font/truetype;charset=utf-8;base64,{light_b64}') format('truetype');
    font-weight: normal;
    font-style: normal;
}}
@font-face {{
    font-family: 'Ethiopic Sadiss Light';
    src: url('data:font/truetype;charset=utf-8;base64,{light_b64}') format('truetype');
    font-weight: bold;
    font-style: normal;
}}
""")
    if ebrima_reg_b64:
        css.append(f"""
@font-face {{
    font-family: 'Ebrima';
    src: url('data:font/truetype;charset=utf-8;base64,{ebrima_reg_b64}') format('truetype');
    font-weight: normal;
    font-style: normal;
}}
""")
    if ebrima_bd_b64:
        css.append(f"""
@font-face {{
    font-family: 'Ebrima';
    src: url('data:font/truetype;charset=utf-8;base64,{ebrima_bd_b64}') format('truetype');
    font-weight: bold;
    font-style: normal;
}}
""")
    if barlow_med_b64:
        css.append(f"""
@font-face {{
    font-family: 'Barlow Medium';
    src: url('data:font/truetype;charset=utf-8;base64,{barlow_med_b64}') format('truetype');
    font-weight: normal;
    font-style: normal;
}}
@font-face {{
    font-family: 'Barlow Medium';
    src: url('data:font/truetype;charset=utf-8;base64,{barlow_bold_b64 or barlow_med_b64}') format('truetype');
    font-weight: bold;
    font-style: normal;
}}
""")
    css.append("""
body, div, p, span, strong, td, th, li, a, h1, h2, h3, h4, h5, h6, .page, .article, .article * {
    font-family: 'Ebrima', 'Nyala', 'Ethiopic Sadiss', Arial, sans-serif !important;
}
""")
    _MINUTE_CSS_CACHE = Markup("".join(css))
    return _MINUTE_CSS_CACHE


def get_discipline_letter_font_css():
    """Loads Ebrima, Noto Sans Ethiopic, Ethiopic Sadiss, and Barlow Medium via base64 @font-face
    for portable Amharic & English rendering in wkhtmltopdf across all containers without OS fonts.
    """
    global _LETTER_CSS_CACHE
    if _LETTER_CSS_CACHE:
        return _LETTER_CSS_CACHE
    _ensure_container_ethiopic_fonts()

    ebrima_reg_b64 = _load_base64(_find_font("ebrima.ttf", r"C:\Windows\Fonts\ebrima.ttf"))
    ebrima_bd_b64 = _load_base64(_find_font("ebrimabd.ttf", r"C:\Windows\Fonts\ebrimabd.ttf"))
    noto_b64 = _load_base64(_find_font("NotoSansEthiopic-Regular.ttf"))
    reg_b64 = _load_base64(_find_font("Ethiopic Sadiss Regular.ttf", r"C:\Windows\Fonts\Ethiopic Sadiss Regular.ttf"))
    barlow_med_b64 = _load_base64(_find_font("Barlow-Medium.ttf", r"C:\Windows\Fonts\Barlow-Medium.ttf"))
    barlow_bold_b64 = _load_base64(_find_font("Barlow-Bold.ttf", r"C:\Windows\Fonts\barlow.bold.ttf"))

    css = []
    if ebrima_reg_b64:
        css.append(f"""
@font-face {{
    font-family: 'Ebrima';
    src: local('Ebrima'), url('data:font/ttf;base64,{ebrima_reg_b64}') format('truetype');
    font-weight: normal;
    font-style: normal;
}}
@font-face {{
    font-family: 'Ebrima';
    src: local('Ebrima Bold'), local('Ebrima'), url('data:font/ttf;base64,{ebrima_bd_b64 or ebrima_reg_b64}') format('truetype');
    font-weight: bold;
    font-style: normal;
}}
""")
    if noto_b64:
        css.append(f"""
@font-face {{
    font-family: 'Noto Sans Ethiopic';
    src: local('Noto Sans Ethiopic'), url('data:font/ttf;base64,{noto_b64}') format('truetype');
    font-weight: normal;
    font-style: normal;
}}
@font-face {{
    font-family: 'Noto Sans Ethiopic';
    src: local('Noto Sans Ethiopic'), url('data:font/ttf;base64,{noto_b64}') format('truetype');
    font-weight: bold;
    font-style: normal;
}}
""")
    if barlow_med_b64:
        css.append(f"""
@font-face {{
    font-family: 'Barlow Medium';
    src: local('Barlow Medium'), url('data:font/ttf;base64,{barlow_med_b64}') format('truetype');
    font-weight: normal;
    font-style: normal;
}}
@font-face {{
    font-family: 'Barlow Medium';
    src: local('Barlow Bold'), local('Barlow Medium'), url('data:font/ttf;base64,{barlow_bold_b64 or barlow_med_b64}') format('truetype');
    font-weight: bold;
    font-style: normal;
}}
""")
    if reg_b64:
        css.append(f"""
@font-face {{
    font-family: 'Ethiopic Sadiss';
    src: local('Ethiopic Sadiss'), url('data:font/ttf;base64,{reg_b64}') format('truetype');
    font-weight: normal;
    font-style: normal;
}}
@font-face {{
    font-family: 'Ethiopic Sadiss';
    src: local('Ethiopic Sadiss'), url('data:font/ttf;base64,{reg_b64}') format('truetype');
    font-weight: bold;
    font-style: normal;
}}
""")

    css.append("""
body, div, p, span, strong, td, th, li, a, h1, h2, h3, h4, h5, h6, .page, .article, .article * {
    font-family: 'Ebrima', 'Noto Sans Ethiopic', 'Ethiopic Sadiss', 'Barlow Medium', sans-serif !important;
}
.discipline-notice-letter {
    font-size: 12pt !important;
    line-height: 1.5 !important;
}
.discipline-notice-letter table,
.discipline-notice-letter thead,
.discipline-notice-letter tbody,
.discipline-notice-letter tfoot,
.discipline-notice-letter tr,
.discipline-notice-letter td,
.discipline-notice-letter th {
    border: 0 none transparent !important;
    border-width: 0 !important;
    border-style: none !important;
    border-color: transparent !important;
    box-shadow: none !important;
}
.discipline-notice-letter table.prior-penalties-table,
.discipline-notice-letter table.prior-penalties-table tr,
.discipline-notice-letter table.prior-penalties-table td {
    border: 1px solid #eed3d2 !important;
}
""")
    _LETTER_CSS_CACHE = Markup("".join(css))
    return _LETTER_CSS_CACHE


class IrActionsReportDiscipline(models.Model):
    _inherit = 'ir.actions.report'

    @api.model
    def get_barlow_font_faces(self):
        return get_minute_font_faces_css()

    @api.model
    def get_minute_font_faces(self):
        return get_minute_font_faces_css()

    @api.model
    def get_ethiopic_sadiss_font_css(self):
        return get_minute_font_faces_css()

    @api.model
    def get_discipline_letter_font_css(self):
        return get_discipline_letter_font_css()


class DisciplineCaseFontUtils(models.Model):
    _inherit = 'discipline.case'

    @api.model
    def get_barlow_font_faces(self):
        return get_minute_font_faces_css()

    @api.model
    def get_minute_font_faces(self):
        return get_minute_font_faces_css()

    @api.model
    def get_ethiopic_sadiss_font_css(self):
        return get_minute_font_faces_css()

    @api.model
    def get_discipline_letter_font_css(self):
        return get_discipline_letter_font_css()


class DisciplineAttendanceCaseFontUtils(models.Model):
    _inherit = 'discipline.attendance.case'

    @api.model
    def get_barlow_font_faces(self):
        return get_minute_font_faces_css()

    @api.model
    def get_minute_font_faces(self):
        return get_minute_font_faces_css()

    @api.model
    def get_ethiopic_sadiss_font_css(self):
        return get_minute_font_faces_css()

    @api.model
    def get_discipline_letter_font_css(self):
        return get_discipline_letter_font_css()


class DisciplineSuspensionFontUtils(models.Model):
    _inherit = 'discipline.suspension'

    @api.model
    def get_barlow_font_faces(self):
        return get_minute_font_faces_css()

    @api.model
    def get_minute_font_faces(self):
        return get_minute_font_faces_css()

    @api.model
    def get_ethiopic_sadiss_font_css(self):
        return get_minute_font_faces_css()

    @api.model
    def get_discipline_letter_font_css(self):
        return get_discipline_letter_font_css()


class DisciplineCommitteeFontUtils(models.Model):
    _inherit = 'discipline.committee.meeting'

    @api.model
    def get_barlow_font_faces(self):
        return get_minute_font_faces_css()

    @api.model
    def get_minute_font_faces(self):
        return get_minute_font_faces_css()

    @api.model
    def get_ethiopic_sadiss_font_css(self):
        return get_minute_font_faces_css()

    @api.model
    def get_discipline_letter_font_css(self):
        return get_discipline_letter_font_css()
