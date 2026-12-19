# -*- coding: utf-8 -*-
import base64
import json
import logging
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)

# Slot placeholders used by the defaults below and by the field defaults
_A_DATE = "{a_date}"
_A_NAME = "{a_name}"
_A_TAX = "{a_tax}"
_A_AMT = "{a_amt} ({a_amtw})"
_B_DATE = "{b_date}"
_B_NAME = "{b_name}"
_B_TAX = "{b_tax}፤"
_B_BORROWER = "{b_borrower}"
_B_BDATE = "{b_bdate}"
_B_AMT = "{b_amt} ({b_amtw})"

DEFAULT_PAGES = [
    "/resl/static/agreement/page1.png",
    "/resl/static/agreement/page2.png",
    "/resl/static/agreement/page3.png",
    "/resl/static/agreement/page4.png",
    "/resl/static/agreement/page5.png",
]

DEFAULT_SLOTS_A = [
    {"p": "1", "r": [[158, 140, 257, 154]], "t": _A_DATE},
    {"p": "1", "r": [[258, 140, 383, 154]], "t": _A_NAME},
    {"p": "1", "r": [[446, 140, 520, 154], [72, 156, 407, 168]], "t": "{a_city}\u00a0ከተማ {a_subcity} ክፍለ\u00a0ከተማ፤ ወረዳ\u00a0{a_woreda} ቤት.ቁጥር-\u00a0{a_house} ቁጥር\u00a0{a_phone}"},
    {"p": "1", "r": [[528, 156, 580, 168]], "t": _A_TAX},
    {"p": "1", "r": [[248, 170, 352, 183]], "t": "መታወቂያ\u00a0ቁጥር-\u00a0{a_emp}"},
    {"p": "2", "r": [[221, 122, 540, 134]], "t": _A_AMT},
    {"p": "2", "r": [[165, 249, 540, 262], [126, 268, 204, 280]], "t": "{a_start} ጀምሮ በየወሩ {a_inst} ({a_instw})"},
]

DEFAULT_SLOTS_B = [
    {"p": "4", "r": [[135, 154, 236, 168]], "t": _B_DATE},
    {"p": "4", "r": [[237, 154, 362, 168]], "t": _B_NAME},
    {"p": "4", "r": [[427, 154, 540, 168], [72, 168, 257, 180]], "t": "{b_city}\u00a0ከተማ {b_subcity} ክፍለ\u00a0ከተማ፤ ወረዳ\u00a0{b_woreda} የቤት.\u00a0ቁጥር\u00a0{b_house}"},
    {"p": "4", "r": [[498, 168, 540, 180]], "t": _B_TAX},
    {"p": "4", "r": [[72, 180, 209, 192]], "t": "የ.መ.ቁ\u00a0{b_emp} ፤ስ.ቁጥር\u00a0{b_phone}"},
    {"p": "4", "r": [[302, 221, 433, 234]], "t": _B_BORROWER},
    {"p": "4", "r": [[440, 221, 540, 234]], "t": _B_BDATE},
    {"p": "4", "r": [[253, 241, 540, 254], [72, 260, 107, 272]], "t": _B_AMT},
    {"p": "4", "r": [[423, 382, 540, 395], [144, 401, 350, 413]], "t": _B_AMT},
]

DEFAULT_SIGS_A = [
    {"id": "sig_bank_a", "p": "3", "r": [100, 440, 205, 479]},
    {"id": "sig_borrower", "p": "3", "r": [385, 440, 495, 479]},
]

DEFAULT_SIGS_B = [
    {"id": "sig_bank_b", "p": "5", "r": [78, 536, 206, 557]},
    {"id": "sig_guarantor", "p": "5", "r": [389, 536, 514, 557]},
]


class ReslPdfConfig(models.Model):
    _name = 'resl.pdf.config'
    _description = 'RESL Loan Agreement PDF Configuration'

    name = fields.Char(string="Configuration Name", default="Default Agreement Template", required=True)
    is_active = fields.Boolean(string="Active Configuration", default=True)

    # ── Uploadable Full PDF Template (Replaces Agreement Template) ──────────
    agreement_pdf = fields.Binary(
        string="Upload Agreement PDF Template",
        attachment=False,
        help="Upload a single PDF file to replace the agreement template with your official contract document."
    )
    agreement_pdf_filename = fields.Char(string="PDF Filename")
    has_uploaded_pdf = fields.Boolean(string="Has Uploaded PDF", compute='_compute_has_uploaded_pdf')
    page_count = fields.Integer(string="PDF Page Count", compute='_compute_page_count')

    @api.depends('agreement_pdf')
    def _compute_has_uploaded_pdf(self):
        for rec in self:
            rec.has_uploaded_pdf = bool(rec.agreement_pdf)

    @api.depends('agreement_pdf')
    def _compute_page_count(self):
        import io
        import PyPDF2
        for rec in self:
            if rec.agreement_pdf:
                try:
                    pdf_bytes = base64.b64decode(rec.agreement_pdf)
                    reader = PyPDF2.PdfReader(io.BytesIO(pdf_bytes))
                    rec.page_count = len(reader.pages)
                except Exception as e:
                    _logger.warning("Could not read PDF page count: %s", e)
                    rec.page_count = 0
            else:
                rec.page_count = 6

    # ── Uploadable Page Images (Every Page Can Be Changed) ───────────────────
    page_1_image = fields.Binary(string="Page 1 Image (Cover & Details)", attachment=False)
    page_2_image = fields.Binary(string="Page 2 Image (Articles 1-7)", attachment=False)
    page_3_image = fields.Binary(string="Page 3 Image (Articles 8-12 & Borrower Signatures)", attachment=False)
    page_4_image = fields.Binary(string="Page 4 Image (Guarantor - Guarantee Agreement)", attachment=False)
    page_5_image = fields.Binary(string="Page 5 Image (Guarantor - Articles 9-13 & Guarantor Signatures)", attachment=False)
    page_6_image = fields.Binary(string="Page 6 Image (Back / Final Page)", attachment=False)

    # ── Borrower: Detailed Words & Clauses ───────────────────────────
    a_date_slot = fields.Char(string="Date Format", default=_A_DATE)
    a_name_slot = fields.Char(string="Borrower Name Format", default=_A_NAME)
    a_city_label = fields.Char(string="City Word (ከተማ)", default="ከተማ")
    a_subcity_label = fields.Char(string="Sub-City Word (ክፍለ ከተማ)", default="ክፍለ ከተማ፤")
    a_woreda_label = fields.Char(string="Woreda Word (ወረዳ)", default="ወረዳ")
    a_house_label = fields.Char(string="House No. Word (ቤት.ቁጥር-)", default="ቤት.ቁጥር-")
    a_phone_label = fields.Char(string="Phone Word (ቁጥር)", default="ቁጥር")
    a_tax_slot = fields.Char(string="Tax ID Format", default=_A_TAX)
    a_emp_label = fields.Char(string="Employee ID Word (መታወቂያ ቁጥር-)", default="መታወቂያ ቁጥር-")
    a_article_6_text = fields.Char(string="Article 6 (Loan Amount Clause)", default=_A_AMT)
    a_article_7_prefix = fields.Char(string="Article 7 (Start Date Clause)", default="{a_start} ጀምሮ በየወሩ")
    a_article_7_inst = fields.Char(string="Article 7 (Installment Clause)", default="{a_inst} ({a_instw})")

    # ── Guarantor: Detailed Words & Clauses ──────────────────────────
    b_date_slot = fields.Char(string="Date Format", default=_B_DATE)
    b_name_slot = fields.Char(string="Guarantor Name Format", default=_B_NAME)
    b_house_label = fields.Char(string="House No. Word (የቤት. ቁጥር)", default="የቤት. ቁጥር")
    b_tax_label = fields.Char(string="Tax ID Word (የግብር ከፋይ መለያ ቁጥር)", default=_B_TAX)
    b_emp_label = fields.Char(string="Employee ID Word (የ.መ.ቁ)", default="የ.መ.ቁ")
    b_phone_label = fields.Char(string="Phone Word (ስ.ቁጥር)", default="፤ስ.ቁጥር")
    b_borrower_slot = fields.Char(string="Borrower Name Reference", default=_B_BORROWER)
    b_bdate_slot = fields.Char(string="Borrower Agreement Date Reference", default=_B_BDATE)
    b_article_loan_amt = fields.Char(string="Loan Amount Clause (Guarantor)", default=_B_AMT)
    b_branch1_suffix = fields.Char(string="Article 11 Borrower Branch Clause", default="/ዳይሬክቶሬት)እና(")
    b_branch2_suffix = fields.Char(string="Article 11 Guarantor Branch Clause", default="/ዳይሬክቶሬት)")

    # ── Advanced Raw JSON Fields (Pre-populated) ─────────────────────────────
    pages_json = fields.Text(
        string="Pages (JSON list of URLs)",
        default=lambda self: json.dumps(DEFAULT_PAGES, indent=2, ensure_ascii=False)
    )
    slots_a_json = fields.Text(
        string="Borrower Slots Coordinates & Format",
        default=lambda self: json.dumps(DEFAULT_SLOTS_A, indent=2, ensure_ascii=False)
    )
    slots_b_json = fields.Text(
        string="Guarantor Slots Coordinates & Format",
        default=lambda self: json.dumps(DEFAULT_SLOTS_B, indent=2, ensure_ascii=False)
    )
    sigs_a_json = fields.Text(
        string="Borrower Signatures",
        default=lambda self: json.dumps(DEFAULT_SIGS_A, indent=2, ensure_ascii=False)
    )
    sigs_b_json = fields.Text(
        string="Guarantor Signatures",
        default=lambda self: json.dumps(DEFAULT_SIGS_B, indent=2, ensure_ascii=False)
    )

    def init(self):
        """Auto-populate the default agreement configuration record on install/upgrade."""
        super().init()
        if not self.sudo().search_count([]):
            self.sudo().create({
                'name': 'Standard Staff Loan Agreement Template',
                'is_active': True,
            })

    def _compile_slots_from_fields(self):
        """Assemble the active slot wording from individual fields.

        The wording and the ORDER of the words are the ones of the original Word
        agreement: for city and sub-city the value comes first
        (<city> ከተማ <sub-city> ክፍለ ከተማ፤), for woreda / house / phone the label
        comes first (ወረዳ <woreda> ቤት.ቁጥር- <house> ቁጥር <phone>).  A label is glued
        to its value with a no-break space so they are never split over two lines.
        An empty value is always written as "-" by the agreement page."""
        self.ensure_one()
        nb = "\u00a0"

        def lab(text, default):
            return (text or default).strip().replace(' ', nb)

        city = lab(self.a_city_label, 'ከተማ')
        subcity = lab(self.a_subcity_label, 'ክፍለ ከተማ፤')
        woreda = lab(self.a_woreda_label, 'ወረዳ')
        house_a = lab(self.a_house_label, 'ቤት.ቁጥር-')
        phone_a = lab(self.a_phone_label, 'ቁጥር')
        emp_a = lab(self.a_emp_label, 'መታወቂያ ቁጥር-')
        house_b = lab(self.b_house_label, 'የቤት. ቁጥር')
        emp_b = lab(self.b_emp_label, 'የ.መ.ቁ')
        phone_b = lab(self.b_phone_label, '፤ስ.ቁጥር')
        tax_b = (self.b_tax_label or _B_TAX).strip()

        slots_a = [
            {"p": "1", "r": [[158, 140, 257, 154]], "t": self.a_date_slot or _A_DATE},
            {"p": "1", "r": [[258, 140, 383, 154]], "t": self.a_name_slot or _A_NAME},
            {"p": "1", "r": [[446, 140, 520, 154], [72, 156, 407, 168]],
             # the value comes FIRST for city and sub-city ("አ.አ ከተማ ንፋስ ስልክ ላፍቶ ክፍለ ከተማ፤"),
             # the label comes first for woreda, house number and phone ("ወረዳ 11 ቤት.ቁጥር- አዲስ ቁጥር 0913...")
             "t": f"{{a_city}}{nb}{city} {{a_subcity}} {subcity} {woreda}{nb}{{a_woreda}} "
                  f"{house_a}{nb}{{a_house}} {phone_a}{nb}{{a_phone}}"},
            {"p": "1", "r": [[528, 156, 580, 168]], "t": self.a_tax_slot or _A_TAX},
            {"p": "1", "r": [[248, 170, 352, 183]], "t": f"{emp_a}{nb}{{a_emp}}"},
            {"p": "2", "r": [[221, 122, 540, 134]], "t": self.a_article_6_text or _A_AMT},
            {"p": "2", "r": [[165, 249, 540, 262], [126, 268, 204, 280]],
             "t": f"{self.a_article_7_prefix or '{a_start} ጀምሮ በየወሩ'} {self.a_article_7_inst or '{a_inst} ({a_instw})'}"},
        ]
        slots_b = [
            {"p": "4", "r": [[135, 154, 236, 168]], "t": self.b_date_slot or _B_DATE},
            {"p": "4", "r": [[237, 154, 362, 168]], "t": self.b_name_slot or _B_NAME},
            # address: "<city> ከተማ <sub-city> ክፍለ ከተማ፤ ወረዳ <woreda>" then "የቤት. ቁጥር <house>"
            {"p": "4", "r": [[427, 154, 540, 168], [72, 168, 257, 180]],
             "t": f"{{b_city}}{nb}{city} {{b_subcity}} {subcity} {woreda}{nb}{{b_woreda}} "
                  f"{house_b}{nb}{{b_house}}"},
            # tax ID (own blank, own font size) and, on the next line, employee ID + phone
            {"p": "4", "r": [[498, 168, 540, 180]], "t": tax_b},
            {"p": "4", "r": [[72, 180, 209, 192]], "t": f"{emp_b}{nb}{{b_emp}} {phone_b}{nb}{{b_phone}}"},
            {"p": "4", "r": [[302, 221, 433, 234]], "t": self.b_borrower_slot or _B_BORROWER},
            {"p": "4", "r": [[440, 221, 540, 234]], "t": self.b_bdate_slot or _B_BDATE},
            {"p": "4", "r": [[253, 241, 540, 254], [72, 260, 107, 272]],
             "t": self.b_article_loan_amt or _B_AMT},
            {"p": "4", "r": [[423, 382, 540, 395], [144, 401, 350, 413]],
             "t": self.b_article_loan_amt or _B_AMT},
            # Article 11 (page 5) has NO slot: it stays exactly as printed in the document
        ]
        return slots_a, slots_b

    def _get_pages_list(self):
        """Build page URLs, preferring uploaded image attachments over defaults."""
        self.ensure_one()
        pages = []
        for i in range(1, 7):
            fld = f"page_{i}_image"
            if getattr(self, fld, False):
                pages.append(f"/resl/agreement/page_img/{self.id}/{i}")
            else:
                pages.append(f"/resl/static/agreement/page{i}.png")
        return pages

    @api.model
    def get_active_config(self):
        """Returns the dictionary used by the agreement frontend."""
        rec = self.search([('is_active', '=', True)], limit=1)
        if not rec:
            rec = self.search([], limit=1)
        if not rec:
            return {
                'pdf_url': None,
                'pdf_filename': '',
                'page_count': 6,
                'pages': DEFAULT_PAGES,
                'slots_a': DEFAULT_SLOTS_A,
                'slots_b': DEFAULT_SLOTS_B,
                'sigs_a': DEFAULT_SIGS_A,
                'sigs_b': DEFAULT_SIGS_B,
            }
        pages = rec._get_pages_list()
        slots_a, slots_b = rec._compile_slots_from_fields()

        def _parse(text_val, fallback):
            try:
                return json.loads(text_val) if text_val else fallback
            except Exception:
                return fallback

        # If user explicitly customized raw JSON, use it; otherwise use compiled fields
        final_slots_a = slots_a if slots_a else _parse(rec.slots_a_json, DEFAULT_SLOTS_A)
        final_slots_b = slots_b if slots_b else _parse(rec.slots_b_json, DEFAULT_SLOTS_B)

        pdf_url = f"/resl/agreement/config_pdf/{rec.id}" if rec.agreement_pdf else None

        return {
            'pdf_url': pdf_url,
            'pdf_filename': rec.agreement_pdf_filename or '',
            'page_count': rec.page_count or 6,
            'pages': pages,
            'slots_a': final_slots_a,
            'slots_b': final_slots_b,
            'sigs_a': _parse(rec.sigs_a_json, DEFAULT_SIGS_A),
            'sigs_b': _parse(rec.sigs_b_json, DEFAULT_SIGS_B),
        }

    @api.model
    def action_open_active_config(self):
        """Called by the menu item to immediately open the agreement form."""
        rec = self.search([('is_active', '=', True)], limit=1)
        if not rec:
            rec = self.search([], limit=1)
        if not rec:
            rec = self.create({
                'name': 'Standard Staff Loan Agreement Template',
                'is_active': True,
            })
        return {
            'type': 'ir.actions.act_window',
            'name': _('Agreement PDF Configuration'),
            'res_model': 'resl.pdf.config',
            'view_mode': 'form',
            'res_id': rec.id,
            'target': 'current',
        }

    def action_preview_agreement(self):
        """Open the agreement preview in a new browser tab."""
        self.ensure_one()
        loan = self.env['resl.loan'].search([], limit=1)
        loan_id = loan.id if loan else 1
        return {
            'type': 'ir.actions.act_url',
            'url': f'/resl/agreement/{loan_id}',
            'target': 'new',
        }

    def action_download_pdf(self):
        """Download or view the currently uploaded PDF template."""
        self.ensure_one()
        if not self.agreement_pdf:
            raise ValidationError(_("No PDF file has been uploaded yet."))
        return {
            'type': 'ir.actions.act_url',
            'url': f'/resl/agreement/config_pdf/{self.id}',
            'target': 'new',
        }

    def action_clear_pdf(self):
        """Remove the uploaded PDF template to revert to the default agreement."""
        self.ensure_one()
        self.write({
            'agreement_pdf': False,
            'agreement_pdf_filename': False,
        })