# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError, UserError, AccessError
import base64
import datetime
import io
import logging
import defusedxml.ElementTree as ET
import zipfile
from .kms_large_storage import LARGE_FILE_THRESHOLD_BYTES

_logger = logging.getLogger(__name__)

VIDEO_EXTENSIONS = ('.mp4', '.webm', '.mov', '.mkv', '.avi', '.m4v', '.ogg', '.ogv', '.3gp')


def _is_video_filename(filename, mimetype=''):
    fname = (filename or '').strip().lower()
    mime = (mimetype or '').strip().lower()
    return fname.endswith(VIDEO_EXTENSIONS) or mime.startswith('video/')


def _extract_document_text(file_binary):
    """Best-effort PDF, DOCX, and plain-text extraction for full-text search indexing."""
    if not file_binary:
        return ''
    try:
        raw_bytes = base64.b64decode(file_binary)
    except Exception:
        return ''

    # 1. PDF Extraction
    if raw_bytes.startswith(b'%PDF'):
        try:
            import fitz
            pdf_doc = fitz.open(stream=raw_bytes, filetype='pdf')
            parts = [page.get_text('text') or '' for page in pdf_doc[:80]]
            pdf_doc.close()
            return '\n'.join(parts).strip()[:150000]
        except Exception:
            pass
        try:
            import PyPDF2
            reader = PyPDF2.PdfReader(io.BytesIO(raw_bytes))
            parts = [(page.extract_text() or '') for page in reader.pages[:80]]
            return '\n'.join(parts).strip()[:150000]
        except Exception:
            return ''

    # 2. DOCX Extraction (ZIP containing word/document.xml, preserving paragraph boundaries)
    if raw_bytes.startswith(b'PK'):
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                paragraphs = []
                for inner in ('word/document.xml', 'word/header1.xml', 'word/footer1.xml'):
                    if inner in zf.namelist():
                        root = ET.fromstring(zf.read(inner))
                        for p in root.iter():
                            if p.tag.endswith('}p'):
                                p_text = ''.join(t.text for t in p.iter() if t.tag.endswith('}t') and t.text)
                                if p_text.strip():
                                    paragraphs.append(p_text.strip())
                if paragraphs:
                    return '\n'.join(paragraphs).strip()[:150000]
        except Exception:
            pass

    # 3. Plain-text fallback (.txt / .csv / .md)
    try:
        decoded = raw_bytes.decode('utf-8')
        if '\x00' not in decoded:
            return decoded.strip()[:150000]
    except Exception:
        pass
    return ''

class KmsDocumentCategory(models.Model):
    _name = 'kms.document.category'
    _description = 'KMS Document Taxonomy Category'
    _order = 'sequence, name'

    name = fields.Char(string='Category Name', required=True)
    code = fields.Char(string='Category Code', required=True)
    sequence = fields.Integer(
        string='Display Order',
        default=10,
        help='Controls the display order in lists and dropdowns (lower numbers appear first).',
    )
    description = fields.Text(string='Description')
    document_count = fields.Integer(string='Document Count', compute='_compute_document_count')

    def _compute_document_count(self):
        counts = dict(self.env['kms.document']._read_group(
            [('category_id', 'in', self.ids)], ['category_id'], ['__count']
        ))
        for rec in self:
            rec.document_count = counts.get(rec, 0)


class KmsDocumentTag(models.Model):
    _name = 'kms.document.tag'
    _description = 'KMS Document Search Tag'

    name = fields.Char(string='Tag', required=True)
    color = fields.Integer(string='Color Index')


class KmsDocument(models.Model):
    """
    FR-KMS-001, FR-KMS-002, FR-KMS-003, FR-KMS-004
    Central governed document repository for Policies, SOPs, Manuals, and Regulatory Directives.
    """
    _name = 'kms.document'
    _description = 'Governed Policy / SOP / Manual Document'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _order = 'effective_date desc, id desc'

    company_id = fields.Many2one('res.company', string='Organization / Company', default=lambda self: self.env.company, required=True, index=True)
    name = fields.Char(string='Document Title', required=True, tracking=True, index=True)
    document_code = fields.Char(string='Reference Number', copy=False, readonly=True, index=True, default=lambda self: _('New'))
    
    doc_type_id = fields.Many2one('kms.document.type', string='Document Type', required=True, tracking=True)
    category_id = fields.Many2one('kms.document.category', string='Classification Category', required=True, tracking=True)
    department_id = fields.Many2one('hr.department', string='Originating Department', required=True, tracking=True)
    chief_office_id = fields.Many2one(
        'operating.unit',
        string='Originating Chief Office',
        domain="[('active', '=', True), '|', ('name', 'ilike', 'Chief'), ('name', 'ilike', 'Deputy Chief')]",
        tracking=True,
    )
    operating_unit_id = fields.Many2one('operating.unit', string='Originating Work Unit', tracking=True)
    
    classification_id = fields.Many2one('kms.document.security.level', string='Security Classification', required=True, tracking=True)

    # Granular Scope Restrictions (Department, Operating Unit, Job Position, Employee; empty = all employees)
    allowed_department_ids = fields.Many2many('hr.department', 'kms_doc_allowed_dept_rel', 'doc_id', 'dept_id', string='Allowed Departments')
    allowed_branch_ids = fields.Many2many('operating.unit', 'kms_doc_allowed_ou_rel', 'doc_id', 'ou_id', string='Allowed Work Units')
    allowed_job_ids = fields.Many2many('hr.job', 'kms_doc_allowed_job_rel', 'doc_id', 'job_id', string='Allowed Job Positions')
    allowed_employee_ids = fields.Many2many('hr.employee', 'kms_doc_allowed_emp_rel', 'doc_id', 'emp_id', string='Allowed Employees')

    download_department_ids = fields.Many2many('hr.department', 'kms_doc_dl_dept_rel', 'doc_id', 'dept_id', string='Allowed Download Departments')
    download_branch_ids = fields.Many2many('operating.unit', 'kms_doc_dl_ou_rel', 'doc_id', 'ou_id', string='Allowed Download Work Units')
    download_job_ids = fields.Many2many('hr.job', 'kms_doc_dl_job_rel', 'doc_id', 'job_id', string='Allowed Download Job Positions')
    download_employee_ids = fields.Many2many('hr.employee', 'kms_doc_dl_emp_rel', 'doc_id', 'emp_id', string='Allowed Download Employees')

    # Non-stored helper domains for cascading filter selection
    originating_domain_ou_ids = fields.Many2many('operating.unit', compute='_compute_scope_domains', store=False)
    allowed_domain_ou_ids = fields.Many2many('operating.unit', compute='_compute_scope_domains', store=False)
    allowed_domain_job_ids = fields.Many2many('hr.job', compute='_compute_scope_domains', store=False)
    allowed_domain_emp_ids = fields.Many2many('hr.employee', compute='_compute_scope_domains', store=False)
    download_domain_ou_ids = fields.Many2many('operating.unit', compute='_compute_scope_domains', store=False)
    download_domain_job_ids = fields.Many2many('hr.job', compute='_compute_scope_domains', store=False)
    download_domain_emp_ids = fields.Many2many('hr.employee', compute='_compute_scope_domains', store=False)

    active = fields.Boolean(string='Active', default=True, tracking=True, index=True)
    state = fields.Selection([
        ('draft', 'Draft (Work in Progress)'),
        ('review', 'Under Review'),
        ('approved', 'Approved & Published'),
        ('archived', 'Archived / Superseded')
    ], string='Lifecycle Status', default='draft', tracking=True, index=True)

    view_only = fields.Boolean(
        string='View-Only (Restricted Download)', 
        default=False, 
        help='If checked, download and export are disabled for end users; content can only be viewed in the secure browser viewer.'
    )
    is_encrypted = fields.Boolean(
        string='Encrypted (Password-Protected Download)',
        default=False,
        tracking=True,
        help='If checked, the downloader must set a password before downloading and that password will be required every time the downloaded file is opened.',
    )

    # Versioning
    current_version_id = fields.Many2one('kms.document.version', string='Current Approved Version', readonly=True)
    current_version_number = fields.Char(string='Current Version Number', related='current_version_id.version_number', readonly=True)
    version_ids = fields.One2many('kms.document.version', 'document_id', string='Version History')
    
    # Active working file in Draft (Stored directly as base64 in database)
    active_file = fields.Binary(string='Document File (PDF / DOCX)', attachment=False)
    active_file_name = fields.Char(string='File Name')
    attachment_ids = fields.Many2many(
        'ir.attachment',
        'kms_document_attachment_rel',
        'doc_id',
        'attachment_id',
        string='Document Files (Multiple PDF / DOCX / Video / Media)',
        help='Upload one or more files (PDF, DOCX, images, videos, etc.). Uploading additional files retains all existing attachments.',
    )
    video_asset_id = fields.Many2one(
        'lms.video.asset',
        string='Video Attachment',
        help='Optional video asset when this repository item is a video or includes video.',
    )
    video_asset_ids = fields.Many2many(
        'lms.video.asset',
        'kms_document_video_rel',
        'doc_id',
        'video_id',
        string='Video Attachments',
        help='Attach one or more internal video assets to this document.',
    )
    external_url = fields.Char(
        string='External / Reference Link (URL)',
        help='Optional external or intranet URL; users with access are redirected here to read/view.',
    )
    link_ids = fields.One2many(
        'kms.document.link',
        'document_id',
        string='External / Reference Links',
        copy=True,
    )
    external_link_ids = fields.Many2many(
        'kms.document.link',
        'kms_document_external_link_rel',
        'doc_id',
        'link_id',
        string='External Links',
        help='Paste one or more URLs and press Enter to add each link.',
    )
    attachment_count = fields.Integer(string='File Count', compute='_compute_media_counts')
    video_count = fields.Integer(string='Video Count', compute='_compute_media_counts')
    link_count = fields.Integer(string='Link Count', compute='_compute_media_counts')
    has_file_content = fields.Boolean(string='Has File Content', compute='_compute_media_counts')
    has_video_content = fields.Boolean(string='Has Video Content', compute='_compute_media_counts')
    has_link_content = fields.Boolean(string='Has Link Content', compute='_compute_media_counts')
    is_multi_file = fields.Boolean(string='Has Multiple Files', compute='_compute_media_counts')
    extracted_text = fields.Text(string='Indexed Full-Text Content', copy=False)
    fulltext_search = fields.Char(string='Keyword & Content Search', store=False, search='_search_fulltext_tokens')

    tag_ids = fields.Many2many('kms.document.tag', string='Tags / Search Keywords')
    tacit_source_channel = fields.Selection([
        ('direct', 'Direct Upload'),
        ('mentoring', 'Mentoring & Knowledge Transfer'),
        ('cop', 'COP'),
        ('cop_thread', 'COP Discussion Thread'),
        ('forum', 'Discussion Forums'),
        ('capture', 'Knowledge Capture & Sharing'),
        ('lessons', 'Lessons Learned'),
    ], string='Knowledge Source', default='direct', readonly=True, copy=False, index=True)
    tacit_source_reference = fields.Char(
        string='Tacit Source Reference',
        readonly=True,
        copy=False,
        help='Automatically populated when converted from tacit knowledge.',
    )
    author_id = fields.Many2one('res.users', string='Content Owner / SME', default=lambda self: self.env.user, required=True, tracking=True)
    reviewer_id = fields.Many2one('res.users', string='Designated Reviewer / KM Approver', tracking=True)
    is_creator = fields.Boolean(compute='_compute_is_creator')
    user_can_review = fields.Boolean(compute='_compute_is_creator')

    @api.depends('author_id', 'reviewer_id')
    @api.depends_context('uid')
    def _compute_is_creator(self):
        is_km_mgr = (
            self.env.is_admin()
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_kmlid')
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_manager')
        )
        for rec in self:
            is_creator = (self.env.user == (rec.author_id or self.env.user))
            rec.is_creator = is_creator
            rec.user_can_review = (not is_creator or self.env.is_superuser()) and (
                (rec.reviewer_id and self.env.user == rec.reviewer_id)
                or (not rec.reviewer_id and is_km_mgr)
                or self.env.is_admin()
            )

    @api.constrains('author_id', 'reviewer_id')
    def _check_reviewer_not_creator(self):
        for rec in self:
            if rec.author_id and rec.reviewer_id and rec.author_id == rec.reviewer_id:
                raise ValidationError(_(
                    "Segregation of Duties: The Content Owner / Creator (%s) cannot be assigned as the Reviewer."
                ) % rec.author_id.name)
    
    # Dates and Compliance
    effective_date = fields.Date(string='Effective Date', default=fields.Date.context_today, tracking=True)
    review_frequency_months = fields.Integer(string='Review Frequency (Months)', default=lambda self: self.env.company.kms_default_review_frequency_months or 12, help='Periodic review schedule in months')
    next_review_date = fields.Date(string='Next Scheduled Review', compute='_compute_next_review_date', store=True)
    
    summary = fields.Text(string='Executive Summary / Purpose', required=True)
    review_feedback = fields.Text(string='Review Comments / Feedback', tracking=True)
    view_count = fields.Integer(string='View Count', default=0, readonly=True)
    download_count = fields.Integer(string='Download Count', default=0, readonly=True)
    user_can_download = fields.Boolean(string='Current User Can Download', compute='_compute_user_can_download')
    user_can_edit_download_scope = fields.Boolean(string='Can Edit Download Scope', compute='_compute_user_can_edit_download_scope')
    competency_line_ids = fields.One2many('kms.document.competency.line', 'document_id', string='Target Competencies', copy=True)

    def init(self):
        with self.env.cr.savepoint():
            self.env.cr.execute("""
                CREATE INDEX IF NOT EXISTS kms_document_fts_idx
                ON kms_document
                USING gin (to_tsvector('english', coalesce(name, '') || ' ' || coalesce(document_code, '') || ' ' || coalesce(summary, '') || ' ' || coalesce(extracted_text, '')))
            """)
        # Backfill any pre-existing uploaded PDF/DOCX docs missing extracted_text via SQL
        try:
            with self.env.cr.savepoint():
                self.env.cr.execute("""
                    SELECT id, active_file
                    FROM kms_document
                    WHERE (extracted_text IS NULL OR extracted_text = '')
                      AND active_file IS NOT NULL
                    LIMIT 100
                """)
                for doc_id, raw_b64 in self.env.cr.fetchall():
                    if raw_b64:
                        txt = _extract_document_text(bytes(raw_b64))
                        if txt:
                            self.env.cr.execute("UPDATE kms_document SET extracted_text = %s WHERE id = %s", (txt, doc_id))
        except Exception as e:
            _logger.debug("Full-text backfill skipped: %s", e)
        # Fix any approved documents whose current_version_id remained marked 'draft'
        try:
            with self.env.cr.savepoint():
                self.env.cr.execute("""
                    UPDATE kms_document_version v
                       SET state = 'approved'
                      FROM kms_document d
                     WHERE d.current_version_id = v.id
                       AND d.state = 'approved'
                       AND v.state = 'draft'
                """)
        except Exception:
            pass

    @api.model
    def _search_fulltext_tokens(self, operator, value):
        if not value or not isinstance(value, str):
            return []
        import re
        tokens = [t for t in re.split(r'[\s,;]+', value.strip()) if len(t) >= 2]
        if not tokens:
            tokens = [value.strip()]
        domain = []
        for tok in tokens:
            domain.extend(['|', '|', '|',
                           ('name', 'ilike', tok),
                           ('document_code', 'ilike', tok),
                           ('summary', 'ilike', tok),
                           ('extracted_text', 'ilike', tok)])
        return domain

    @api.constrains('active_file')
    def _check_upload_size_limit(self):
        for rec in self:
            if not rec.active_file:
                continue
            company = rec.company_id or self.env.company
            max_mb = company.kms_max_upload_size_mb if company.kms_max_upload_size_mb is not None else 10240
            if max_mb <= 0:
                continue
            try:
                raw_len = len(base64.b64decode(rec.active_file))
                if raw_len > max_mb * 1024 * 1024:
                    raise ValidationError(_("Upload Rejected: File size exceeds the configured maximum of %s MB.") % max_mb)
            except ValidationError:
                raise
            except Exception:
                pass

    @api.onchange('classification_id', 'company_id')
    def _onchange_classification_policy(self):
        for rec in self:
            company = rec.company_id or self.env.company
            if rec.classification_id:
                if rec.classification_id.default_view_only or not rec.classification_id.allow_download:
                    rec.view_only = True
                elif company.kms_view_only_confidential and (rec.classification_id.code or '').upper() in ('CONFIDENTIAL', 'STRICTLY_CONFIDENTIAL', 'RESTRICTED'):
                    rec.view_only = True

    def _resolve_cascading_scope_ids(self, dept_ids, ou_ids, job_ids=None):
        """Delegate cascading Department -> OU -> Job -> Employee scope resolution to shared mixin."""
        return self.env['kms.lms.scope.mixin'].resolve_cascading_scope_ids(dept_ids, ou_ids, job_ids)

    @api.depends(
        'department_id',
        'allowed_department_ids', 'allowed_branch_ids', 'allowed_job_ids',
        'download_department_ids', 'download_branch_ids', 'download_job_ids',
    )
    def _compute_scope_domains(self):
        scope_helper = self.env['kms.lms.scope.mixin']
        for rec in self:
            o_ou, _, _ = scope_helper.resolve_cascading_scope_ids(rec.department_id, None, None)
            a_ou, a_job, a_emp = scope_helper.resolve_cascading_scope_ids(
                rec.allowed_department_ids, rec.allowed_branch_ids, rec.allowed_job_ids
            )
            d_ou, d_job, d_emp = scope_helper.resolve_cascading_scope_ids(
                rec.download_department_ids, rec.download_branch_ids, rec.download_job_ids
            )
            rec.originating_domain_ou_ids = [(6, 0, o_ou)]
            rec.allowed_domain_ou_ids = [(6, 0, a_ou)]
            rec.allowed_domain_job_ids = [(6, 0, a_job)]
            rec.allowed_domain_emp_ids = [(6, 0, a_emp)]
            rec.download_domain_ou_ids = [(6, 0, d_ou)]
            rec.download_domain_job_ids = [(6, 0, d_job)]
            rec.download_domain_emp_ids = [(6, 0, d_emp)]

    @api.onchange('department_id')
    def _onchange_department_id_clear_ou(self):
        if self.department_id and self.operating_unit_id:
            o_ou, _, _ = self.env['kms.lms.scope.mixin'].resolve_cascading_scope_ids(self.department_id, None, None)
            if self.operating_unit_id.id not in o_ou:
                self.operating_unit_id = False

    @api.depends('author_id', 'reviewer_id', 'state')
    @api.depends_context('uid')
    def _compute_user_can_edit_download_scope(self):
        is_mgr = (
            self.env.su
            or self.env.is_admin()
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_kmlid')
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_manager')
        )
        uid = self.env.user.id
        for rec in self:
            rec.user_can_edit_download_scope = (
                is_mgr
                or uid == rec.author_id.id
                or uid == rec.reviewer_id.id
            )

    @api.depends(
        'state', 'view_only', 'classification_id', 'classification_id.allow_download',
        'allowed_department_ids', 'allowed_branch_ids', 'allowed_job_ids', 'allowed_employee_ids',
        'download_department_ids', 'download_branch_ids', 'download_job_ids', 'download_employee_ids',
    )
    @api.depends_context('uid')
    def _compute_user_can_download(self):
        for rec in self:
            allowed, _reason = rec._check_document_access(check_download=True)
            rec.user_can_download = allowed

    @api.depends('effective_date', 'review_frequency_months')
    def _compute_next_review_date(self):
        for rec in self:
            if rec.effective_date and rec.review_frequency_months:
                rec.next_review_date = rec.effective_date + datetime.timedelta(days=int(rec.review_frequency_months * 30.4))
            else:
                rec.next_review_date = False

    def _apply_classification_enforcement(self, vals):
        """Enforce non-bypassable organization and classification download/view-only policies."""
        cls_id = vals.get('classification_id') or (self.classification_id.id if len(self) == 1 else False)
        comp_id = vals.get('company_id') or (self.company_id.id if len(self) == 1 else self.env.company.id)
        if cls_id:
            cls = self.env['kms.document.security.level'].sudo().browse(cls_id)
            company = self.env['res.company'].sudo().browse(comp_id)
            if cls.exists() and (cls.default_view_only or not cls.allow_download):
                vals['view_only'] = True
            elif cls.exists() and company.kms_view_only_confidential and (cls.code or '').upper() in ('CONFIDENTIAL', 'STRICTLY_CONFIDENTIAL', 'RESTRICTED'):
                vals['view_only'] = True

    def _get_user_employee(self, user):
        """Resolve employee record for a user within document company context."""
        self.ensure_one()
        return self.env['hr.employee'].sudo().search([
            ('user_id', '=', user.id),
            '|', ('company_id', '=', self.company_id.id), ('company_id', '=', False)
        ], limit=1) or user.sudo().employee_id

    @staticmethod
    def _matches_org_scope(emp, dept_ids, ou_ids, job_ids, emp_ids):
        """Return True if all 4 scope sets are empty, or if employee satisfies every populated filter tier (AND across tiers, OR within each tier)."""
        if not (dept_ids or ou_ids or job_ids or emp_ids):
            return True
        if not emp:
            return False
        if dept_ids and (not emp.department_id or emp.department_id not in dept_ids):
            return False
        if ou_ids:
            emp_ous = set(emp.operating_unit_ids.ids) if 'operating_unit_ids' in emp._fields else set()
            if emp.default_operating_unit_id:
                emp_ous.add(emp.default_operating_unit_id.id)
            if not emp_ous.intersection(ou_ids.ids):
                return False
        if job_ids:
            emp_jobs = {emp.job_id.id} if emp.job_id else set()
            if 'job_position' in emp._fields and emp.job_position:
                emp_jobs.add(emp.job_position.id)
            if not emp_jobs.intersection(job_ids.ids):
                return False
        if emp_ids and emp not in emp_ids:
            return False
        return True

    def _check_document_access(self, user=None, check_download=False):
        """Evaluate governance access + Department/OU/Job/Employee scope rules."""
        self.ensure_one()
        checking_su = self.env.su and (user is None)
        user = user or self.env.user
        is_admin = checking_su or user._is_superuser() or user.has_group('base.group_system')
        is_km_mgr = user.has_group('bunna_kms_lms.group_kms_lms_manager') or user.has_group('bunna_kms_lms.group_kms_lms_kmlid')
        is_auditor = user.has_group('bunna_kms_lms.group_kms_lms_auditor')

        if not is_admin and self.company_id and user.company_ids and self.company_id not in user.company_ids:
            return False, _("Access Denied: Document belongs to another organization/company.")

        if self.state in ('draft', 'review') and not (is_admin or is_km_mgr or user == self.author_id or user == self.reviewer_id):
            if not (self.state == 'review' and is_auditor):
                return False, _("Access Denied: Draft documents are restricted to Content Owners, Reviewers, and KM Administrators.")

        emp = None
        enrolled_in_linked_course = False
        if not (is_admin or is_km_mgr or is_auditor or user == self.author_id or user == self.reviewer_id):
            emp = self._get_user_employee(user)
            if emp and 'lms.lesson' in self.env and 'lms.enrollment' in self.env:
                linked_course_ids = self.env['lms.lesson'].sudo().search([('document_id', '=', self.id)]).mapped('course_id').ids
                if linked_course_ids:
                    enrolled_in_linked_course = bool(self.env['lms.enrollment'].sudo().search_count([
                        ('employee_id', '=', emp.id),
                        ('course_id', 'in', linked_course_ids),
                        ('state', '!=', 'disqualified'),
                    ]))
            has_reader_scope = bool(
                self.allowed_department_ids or self.allowed_branch_ids
                or self.allowed_job_ids or self.allowed_employee_ids
            )
            if not enrolled_in_linked_course:
                if has_reader_scope:
                    if not self._matches_org_scope(
                        emp,
                        self.allowed_department_ids,
                        self.allowed_branch_ids,
                        self.allowed_job_ids,
                        self.allowed_employee_ids,
                    ):
                        return False, _("Access Denied: Document is restricted to selected departments, work units, job positions, or employees.")
                else:
                    if self.classification_id and self.classification_id.restrict_by_department and self.department_id:
                        if not emp or not emp.department_id or emp.department_id != self.department_id:
                            return False, _("Access Denied: Security classification restricts access to the originating department.")
                if self.classification_id and self.classification_id.restrict_by_branch and self.operating_unit_id:
                    emp_ous = set(emp.operating_unit_ids.ids) if emp and 'operating_unit_ids' in emp._fields else set()
                    if emp and emp.default_operating_unit_id:
                        emp_ous.add(emp.default_operating_unit_id.id)
                    if self.operating_unit_id.id not in emp_ous:
                        return False, _("Access Denied: Security classification restricts access to the originating work unit.")

        if check_download:
            if self.view_only:
                has_dl_scope = bool(
                    self.download_department_ids or self.download_branch_ids
                    or self.download_job_ids or self.download_employee_ids
                )
                if has_dl_scope:
                    if is_admin:
                        return True, ''
                    if emp is None:
                        emp = self._get_user_employee(user)
                    if self._matches_org_scope(
                        emp,
                        self.download_department_ids,
                        self.download_branch_ids,
                        self.download_job_ids,
                        self.download_employee_ids,
                    ):
                        return True, ''
                    return False, _("Your department, work unit, job position, or account is restricted to View-Only access for this document.")
                return False, _("This document is designated 'View-Only'. Download is disabled per organization security policy.")
            if self.classification_id and not self.classification_id.allow_download:
                return False, _("Security classification '%s' prohibits downloads.") % self.classification_id.name

        return True, ''

    @api.model
    def _validate_unencrypted_pdf(self, b64_data):
        if not b64_data:
            return
        try:
            raw = base64.b64decode(b64_data)
            if raw.startswith(b'%PDF'):
                import io, PyPDF2
                reader = PyPDF2.PdfReader(io.BytesIO(raw))
                if reader.is_encrypted and not reader.decrypt(''):
                    raise ValidationError(_(
                        "The uploaded PDF is already password-protected. Please upload an unencrypted PDF so KMS can apply dynamic watermarking and optional download encryption."
                    ))
        except ValidationError:
            raise
        except Exception:
            pass

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._apply_classification_enforcement(vals)
            if vals.get('active_file'):
                self._validate_unencrypted_pdf(vals['active_file'])
                if not vals.get('extracted_text'):
                    vals['extracted_text'] = _extract_document_text(vals['active_file'])
            if vals.get('document_code', _('New')) == _('New'):
                doc_type_code = 'DOC'
                if vals.get('doc_type_id'):
                    dt = self.env['kms.document.type'].browse(vals['doc_type_id'])
                    if dt and dt.code:
                        doc_type_code = dt.code.upper()
                comp = self.env['res.company'].sudo().browse(vals.get('company_id') or self.env.company.id)
                org_prefix = (comp.kms_org_short_code or 'ORG').strip().upper()
                seq = self.env['ir.sequence'].next_by_code('kms.document.sequence') or '0001'
                seq_num = seq.replace('DOC/', '')
                vals['document_code'] = f"{org_prefix}/{doc_type_code}/{seq_num}"
        records = super().create(vals_list)
        for doc in records:
            doc._validate_and_sync_attachments(sync_legacy=True)
            if doc.sudo().active_file or doc.sudo().attachment_ids:
                # Create initial draft version
                doc._create_new_version(version_num='v1.0', summary=_('Initial document creation'))
            self.env['kms.lms.audit.log'].log_event(
                action='create',
                subsystem='kms_doc',
                res_model='kms.document',
                res_id=doc.id,
                document_name=doc.name,
                version_label='v1.0',
                company_id=doc.company_id.id,
                details=f"Document created in Draft by {self.env.user.name}."
            )
        return records

    def write(self, vals):
        if vals.get('active_file'):
            self._validate_unencrypted_pdf(vals['active_file'])
        if not self.env.su and not self.env.context.get('kms_doc_workflow'):
            always_editable_scope = {
                'allowed_department_ids', 'allowed_branch_ids', 'allowed_job_ids', 'allowed_employee_ids',
                'download_department_ids', 'download_branch_ids', 'download_job_ids', 'download_employee_ids',
                'competency_line_ids', 'view_only', 'is_encrypted',
            }
            edited_keys = set(vals.keys()) - {'message_follower_ids', 'activity_ids'} - always_editable_scope
            if edited_keys:
                for rec in self:
                    if rec.state in ('approved', 'archived'):
                        raise ValidationError(_(
                            "Locked Document: '%s' is %s and strictly read-only across core document fields. "
                            "Use 'Revise / New Version' to start an editable Draft revision."
                        ) % (rec.name, dict(rec._fields['state'].selection).get(rec.state, rec.state)))
        dl_fields = {'download_department_ids', 'download_branch_ids', 'download_job_ids', 'download_employee_ids'}
        if dl_fields.intersection(vals) and not self.env.su and not self.env.is_admin() and not (
            self.env.user.has_group('bunna_kms_lms.group_kms_lms_kmlid')
            or self.env.user.has_group('bunna_kms_lms.group_kms_lms_manager')
        ):
            for rec in self:
                if self.env.user != rec.author_id and self.env.user != rec.reviewer_id:
                    raise AccessError(_("Access Denied: Only the Content Creator (%s), Designated Reviewer (%s), or KMLID/Manager can change Authorized Downloaders.") % (
                        rec.author_id.name, rec.reviewer_id.name or _('Unassigned')
                    ))
        if any(k in vals for k in ('classification_id', 'company_id')):
            for rec in self:
                tmp_vals = dict(vals)
                rec._apply_classification_enforcement(tmp_vals)
                if tmp_vals.get('view_only') and 'view_only' not in vals:
                    vals['view_only'] = True
        if vals.get('view_only') is False:
            vals.setdefault('download_department_ids', [(5, 0, 0)])
            vals.setdefault('download_branch_ids', [(5, 0, 0)])
            vals.setdefault('download_job_ids', [(5, 0, 0)])
            vals.setdefault('download_employee_ids', [(5, 0, 0)])
        if vals.get('active_file'):
            vals['extracted_text'] = _extract_document_text(vals['active_file'])
        res = super().write(vals)
        if any(k in vals for k in ('attachment_ids', 'video_asset_id', 'video_asset_ids', 'link_ids', 'external_link_ids')):
            self._validate_and_sync_attachments(sync_legacy=('attachment_ids' in vals))
        return res

    def read(self, fields=None, load='_classic_read'):
        """Prevent direct raw binary reads (/web/content or RPC) when download is prohibited."""
        if (fields is None or 'active_file' in fields) and not self.env.su and not self.env.context.get('bin_size'):
            for rec in self:
                if rec.state == 'draft' and self.env.user == rec.author_id:
                    continue
                allowed, reason = rec._check_document_access(user=self.env.user, check_download=True)
                if not allowed:
                    self.env['kms.lms.audit.log'].log_event(
                        action='denied', subsystem='kms_doc', res_model='kms.document',
                        res_id=rec.id, document_name=rec.name, company_id=rec.company_id.id,
                        details=f"Direct binary download blocked: {reason}",
                    )
                    raise AccessError(reason)
        return super().read(fields=fields, load=load)

    def _create_new_version(self, version_num, summary, approve=False):
        self.ensure_one()
        is_approved = approve or (self.state == 'approved')
        doc_sudo = self.sudo()
        vals = {
            'file_binary': doc_sudo.active_file,
            'file_name': self.active_file_name or (doc_sudo.attachment_ids[:1].name if doc_sudo.attachment_ids else f"{self.name}_{version_num}.pdf"),
            'attachment_ids': [(6, 0, doc_sudo.attachment_ids.ids)],
            'change_summary': summary,
            'state': 'approved' if is_approved else 'draft',
            'approved_by': self.env.user.id if is_approved else False,
            'approval_date': fields.Datetime.now() if is_approved else False,
        }
        existing_draft = self.version_ids.filtered(
            lambda v: v.state == 'draft' and v.version_number == version_num
        )[:1]
        if existing_draft:
            existing_draft.with_context(kms_doc_workflow=True).sudo().write(vals)
            version = existing_draft
        else:
            vals.update({
                'document_id': self.id,
                'version_number': version_num,
            })
            version = self.env['kms.document.version'].sudo().create(vals)
        if is_approved:
            prior_versions = self.version_ids.filtered(lambda v: v.id != version.id and v.state == 'approved')
            prior_versions.with_context(kms_doc_workflow=True).sudo().write({'state': 'superseded'})
            self.sudo().current_version_id = version.id
        return version

    # -------------------------------------------------------------------------
    # WORKFLOW ACTIONS WITH RIGOROUS VALIDATIONS & NOTIFICATIONS
    # -------------------------------------------------------------------------
    @api.depends(
        'active_file', 'active_file_name', 'attachment_ids',
        'video_asset_id', 'video_asset_ids',
        'external_url', 'link_ids', 'external_link_ids', 'current_version_id',
    )
    def _compute_media_counts(self):
        for rec in self:
            rec_s = rec.sudo()
            atts = rec_s.attachment_ids
            has_legacy_file = bool(
                rec_s.active_file
                or (rec_s.current_version_id and rec_s.current_version_id.file_binary)
            )
            file_count = len(atts) if atts else (1 if has_legacy_file else 0)
            video_assets = rec_s.video_asset_ids | rec_s.video_asset_id
            video_atts = atts.filtered(lambda a: _is_video_filename(a.name, a.mimetype))
            has_legacy_vid = bool(not atts and rec_s.active_file_name and _is_video_filename(rec_s.active_file_name))
            all_links = rec_s._get_all_links()
            link_count = len(all_links)

            rec.attachment_count = file_count
            rec.video_count = len(video_assets) + len(video_atts) + (1 if has_legacy_vid else 0)
            rec.link_count = link_count
            rec.has_file_content = file_count > 0
            rec.has_video_content = rec.video_count > 0
            rec.has_link_content = link_count > 0
            rec.is_multi_file = file_count > 1

    def _get_all_video_assets(self):
        self.ensure_one()
        rec_s = self.sudo()
        return rec_s.video_asset_ids | rec_s.video_asset_id

    def _get_all_links(self):
        self.ensure_one()
        rec_s = self.sudo()
        links = []
        seen = set()
        for lnk in (rec_s.external_link_ids | rec_s.link_ids):
            u = (lnk.url or '').strip()
            if u and u not in seen:
                seen.add(u)
                links.append({'label': lnk.name or u, 'url': u})
        legacy_u = (rec_s.external_url or '').strip()
        if legacy_u and legacy_u not in seen:
            links.append({'label': legacy_u, 'url': legacy_u})
        return links

    def _get_all_download_items(self, use_version=None, include_datas=True):
        """Return list of downloadable file dicts for this document (from attachment_ids or legacy binary)."""
        self.ensure_one()
        rec_s = self.sudo()
        items = []
        atts = False
        if use_version:
            atts = use_version.sudo().attachment_ids
        elif rec_s.state in ('draft', 'review'):
            atts = rec_s.attachment_ids
        else:
            atts = (rec_s.current_version_id and rec_s.current_version_id.attachment_ids) or rec_s.attachment_ids

        if atts:
            for att in atts:
                att_s = att.sudo()
                disk_path = att_s._kms_get_disk_path()
                actual_size = att_s._kms_get_actual_size()
                is_large = bool(att_s.kms_storage_relpath or actual_size > LARGE_FILE_THRESHOLD_BYTES)
                has_data = bool(disk_path) if is_large else bool(att_s._kms_has_content() if not include_datas else att_s.datas)
                if has_data:
                    items.append({
                        'kind': 'attachment',
                        'id': att_s.id,
                        'name': att_s.name or f'file_{att_s.id}',
                        'datas': None if (not include_datas or is_large) else att_s.datas,
                        'disk_path': disk_path if is_large else None,
                        'file_size_bytes': actual_size,
                        'is_large': is_large,
                        'mimetype': att_s.mimetype or 'application/octet-stream',
                        'is_video': _is_video_filename(att_s.name, att_s.mimetype),
                    })
        if not items:
            if use_version and (use_version.sudo().with_context(bin_size=True).file_binary if not include_datas else use_version.sudo().file_binary):
                items.append({
                    'kind': 'version',
                    'id': use_version.id,
                    'name': use_version.file_name or f"{rec_s.document_code}_{use_version.version_number}",
                    'datas': use_version.sudo().file_binary if include_datas else None,
                    'mimetype': 'application/octet-stream',
                    'is_video': _is_video_filename(use_version.file_name),
                })
            elif rec_s.state in ('draft', 'review') and (rec_s.with_context(bin_size=True).active_file if not include_datas else rec_s.active_file):
                fname = rec_s.active_file_name or f"{rec_s.document_code}_{rec_s.name}"
                items.append({
                    'kind': 'legacy',
                    'id': rec_s.id,
                    'name': fname,
                    'datas': rec_s.active_file if include_datas else None,
                    'mimetype': 'application/octet-stream',
                    'is_video': _is_video_filename(fname),
                })
            else:
                ver = rec_s.current_version_id
                has_ver_bin = bool(ver and (ver.with_context(bin_size=True).file_binary if not include_datas else ver.file_binary))
                if has_ver_bin:
                    fname = ver.file_name or rec_s.active_file_name or f"{rec_s.document_code}_{rec_s.name}"
                    items.append({
                        'kind': 'version',
                        'id': ver.id,
                        'name': fname,
                        'datas': ver.file_binary if include_datas else None,
                        'mimetype': 'application/octet-stream',
                        'is_video': _is_video_filename(fname),
                    })
                elif (rec_s.with_context(bin_size=True).active_file if not include_datas else rec_s.active_file):
                    fname = rec_s.active_file_name or f"{rec_s.document_code}_{rec_s.name}"
                    items.append({
                        'kind': 'legacy',
                        'id': rec_s.id,
                        'name': fname,
                        'datas': rec_s.active_file if include_datas else None,
                        'mimetype': 'application/octet-stream',
                        'is_video': _is_video_filename(fname),
                    })
        return items

    def _validate_and_sync_attachments(self, sync_legacy=True):
        """Ensure attachments have valid size/encryption, link res_model/res_id, and sync legacy fields."""
        for rec in self:
            rec_s = rec.sudo()
            company = rec_s.company_id or self.env.company
            max_mb = company.kms_max_upload_size_mb if company.kms_max_upload_size_mb is not None else 10240
            text_parts = []
            for att in rec_s.attachment_ids:
                att_s = att.sudo()
                if att_s.res_model != 'kms.document' or att_s.res_id != rec.id:
                    att_s.write({'res_model': 'kms.document', 'res_id': rec.id})
                raw_len = att_s._kms_get_actual_size()
                if max_mb and raw_len > max_mb * 1024 * 1024:
                    raise ValidationError(_(
                        "Upload Rejected: File '%s' exceeds the configured maximum of %s MB."
                    ) % (att_s.name or 'Attachment', max_mb))
                if raw_len <= LARGE_FILE_THRESHOLD_BYTES and not att_s.kms_storage_relpath and att_s.datas:
                    if not _is_video_filename(att_s.name, att_s.mimetype):
                        rec._validate_unencrypted_pdf(att_s.datas)
                        txt = _extract_document_text(att_s.datas)
                        if txt:
                            text_parts.append(txt)
            updates = {}
            if sync_legacy and rec_s.attachment_ids:
                primary = rec_s.attachment_ids.filtered(lambda a: not _is_video_filename(a.name, a.mimetype))[:1] or rec_s.attachment_ids[:1]
                if primary:
                    p_s = primary.sudo()
                    if not p_s.kms_storage_relpath and p_s._kms_get_actual_size() <= LARGE_FILE_THRESHOLD_BYTES and p_s.datas and not rec_s.active_file:
                        updates['active_file'] = p_s.datas
                        updates['active_file_name'] = p_s.name
            if text_parts:
                combined = "\n\n---\n\n".join(text_parts)[:150000]
                if combined and (not rec_s.extracted_text or len(combined) > len(rec_s.extracted_text or '')):
                    updates['extracted_text'] = combined
            if rec_s.video_asset_id and rec_s.video_asset_id not in rec_s.video_asset_ids:
                updates['video_asset_ids'] = [(4, rec_s.video_asset_id.id)]
            elif not rec_s.video_asset_id and rec_s.video_asset_ids:
                updates['video_asset_id'] = rec_s.video_asset_ids[:1].id
            if rec_s.external_link_ids:
                for lnk in rec_s.external_link_ids:
                    if not lnk.document_id:
                        lnk.sudo().write({'document_id': rec.id})
                if not rec_s.external_url:
                    updates['external_url'] = rec_s.external_link_ids[:1].url
            elif rec_s.link_ids and not rec_s.external_url:
                updates['external_url'] = rec_s.link_ids[:1].url
            if updates:
                super(KmsDocument, rec.with_context(kms_doc_workflow=True).sudo()).write(updates)

    def _has_content_source(self):
        self.ensure_one()
        rec_sudo = self.sudo()
        return bool(
            rec_sudo.active_file
            or rec_sudo.attachment_ids
            or self.current_version_id
            or rec_sudo.video_asset_id
            or rec_sudo.video_asset_ids
            or (rec_sudo.external_url or '').strip()
            or rec_sudo.link_ids
            or rec_sudo.external_link_ids
        )

    def action_submit_for_review(self):
        """Main Flow: Submit document to designated reviewer/approver."""
        for rec in self:
            rec_sudo = rec.sudo()
            if not rec._has_content_source():
                raise ValidationError(_("Validation Error: Please upload a document file, attach a video, or provide an external link before submitting for review."))
            if not rec.reviewer_id:
                raise ValidationError(_("Validation Error: Please assign a Designated Reviewer / KMLID Approver."))
            if not rec.summary or not rec.summary.strip():
                raise ValidationError(_("Validation Error: An Executive Summary / Purpose is mandatory."))
            if not rec.extracted_text and (rec_sudo.active_file or rec.current_version_id.sudo().file_binary):
                rec.extracted_text = _extract_document_text(rec_sudo.active_file or rec.current_version_id.sudo().file_binary)
            
            rec.write({'state': 'review'})

            self.env['kms.lms.audit.log'].notify_users(
                rec,
                [rec.reviewer_id, rec.author_id],
                subject=_("Document Submitted for Review: %s") % rec.name,
                message_text=_("Document '%s' (%s) was submitted for review by %s. Designated Reviewer: %s.") % (
                    rec.name, rec.document_code, rec.author_id.name, rec.reviewer_id.name
                ),
                toast_type='info',
            )

            # Schedule Review Activity
            rec.activity_schedule(
                'mail.mail_activity_data_todo',
                summary=_('Review Governed Document: %s') % rec.name,
                note=_('Please review the content, metadata taxonomy, and security classification of %s.') % rec.document_code,
                user_id=rec.reviewer_id.id
            )

            self.env['kms.lms.audit.log'].log_event(
                action='submit',
                subsystem='kms_doc',
                res_model='kms.document',
                res_id=rec.id,
                document_name=rec.name,
                version_label=rec.current_version_number or 'v1.0 Draft',
                details=f"Submitted to {rec.reviewer_id.name} for review."
            )

    def action_approve_and_publish(self):
        """Reviewer approves document: Status becomes Approved and published for role-based retrieval."""
        for rec in self:
            if self.env.user == rec.author_id and not self.env.is_superuser():
                raise UserError(_("Segregation of Duties: You cannot approve a document you created."))
            if rec.reviewer_id and self.env.user != rec.reviewer_id and not self.env.is_admin():
                raise UserError(_("Access Denied: Only the designated reviewer (%s) or a System Administrator can approve this document.") % rec.reviewer_id.name)
            
            if not rec._has_content_source():
                raise ValidationError(_("Cannot approve: Missing document file, video attachment, or external link."))

            # Determine next version
            new_vnum = 'v1.0'
            if rec.current_version_id:
                try:
                    curr_num = float(rec.current_version_id.version_number.replace('v', ''))
                    new_vnum = f"v{curr_num + 1.0:.1f}"
                except Exception:
                    new_vnum = 'v2.0'
            
            # Create approved version record
            new_version = rec._create_new_version(
                version_num=new_vnum,
                summary=rec.review_feedback or _("Approved official version"),
                approve=True,
            )
            rec.sudo().write({
                'state': 'approved',
                'current_version_id': new_version.id,
                'review_feedback': False,
            })

            # Notify both Content Owner and Reviewer
            self.env['kms.lms.audit.log'].notify_users(
                rec,
                [rec.author_id, rec.reviewer_id],
                subject=_("Document Approved & Published: %s") % rec.name,
                message_text=_("Formal Approval Notice: Document '%s' (%s) has been APPROVED and published as %s by %s.") % (
                    rec.name, rec.document_code, new_vnum, self.env.user.name
                ),
                toast_type='success',
            )

            # Close pending activities
            rec.activity_feedback(['mail.mail_activity_data_todo'])

            self.env['kms.lms.audit.log'].log_event(
                action='approve',
                subsystem='kms_doc',
                res_model='kms.document',
                res_id=rec.id,
                document_name=rec.name,
                version_label=new_vnum,
                company_id=rec.company_id.id,
                details=f"Approved and published as {new_vnum} by {self.env.user.name}."
            )

            # Award configurable recognition points to author's employee record
            pts = (rec.company_id or self.env.company).kms_points_approved_doc
            if pts and rec.author_id.employee_id and 'kms.lms.gamification.point' in self.env:
                self.env['kms.lms.gamification.point'].sudo().create({
                    'employee_id': rec.author_id.employee_id.id,
                    'company_id': rec.company_id.id,
                    'source_type': 'kms_doc',
                    'points': pts,
                    'description': f"Approved Governed Document: {rec.name} ({new_vnum})",
                    'res_model': 'kms.document',
                    'res_id': rec.id,
                })

    def action_return_with_feedback(self):
        """Reviewer returns document to Draft with comments."""
        for rec in self:
            if self.env.user == rec.author_id and not self.env.is_superuser():
                raise UserError(_("Segregation of Duties: You cannot return a document you created."))
            if rec.reviewer_id and self.env.user != rec.reviewer_id and not self.env.is_admin():
                raise UserError(_("Access Denied: Only the designated reviewer (%s) or a System Administrator can return this document.") % rec.reviewer_id.name)
            if not rec.review_feedback or not rec.review_feedback.strip():
                raise ValidationError(_("Validation Error: Please provide detailed comments/feedback in the 'Review Comments / Feedback' field before returning the document."))
            
            rec.sudo().write({'state': 'draft'})

            self.env['kms.lms.audit.log'].notify_users(
                rec,
                [rec.author_id, rec.reviewer_id],
                subject=_("Document Returned with Feedback: %s") % rec.name,
                message_text=_("Revision Requested on '%s' (%s) by %s. Reviewer comments: %s") % (
                    rec.name, rec.document_code, self.env.user.name, rec.review_feedback
                ),
                toast_type='warning',
            )

            # Notify author to revise
            rec.activity_schedule(
                'mail.mail_activity_data_todo',
                summary=_('Revise Document: %s') % rec.name,
                note=_('Document returned with feedback: %s') % rec.review_feedback,
                user_id=rec.author_id.id
            )

            self.env['kms.lms.audit.log'].log_event(
                action='return',
                subsystem='kms_doc',
                res_model='kms.document',
                res_id=rec.id,
                document_name=rec.name,
                version_label='Draft',
                details=f"Returned with feedback by {self.env.user.name}."
            )

    def action_archive_document(self):
        """Mark document as Archived / Superseded."""
        for rec in self:
            rec.with_context(kms_doc_workflow=True).write({'state': 'archived'})
            rec.version_ids.sudo().write({'state': 'superseded'})
            self.env['kms.lms.audit.log'].notify_users(
                rec,
                [rec.author_id, rec.reviewer_id],
                subject=_("Document Archived / Superseded: %s") % rec.name,
                message_text=_("Document '%s' (%s) has been marked as Archived / Superseded by %s.") % (
                    rec.name, rec.document_code, self.env.user.name
                ),
                toast_type='warning',
            )
            self.env['kms.lms.audit.log'].log_event(
                action='archive',
                subsystem='kms_doc',
                res_model='kms.document',
                res_id=rec.id,
                document_name=rec.name,
                details=f"Archived by {self.env.user.name}."
            )

    def unlink(self):
        """Archive governed document (state='archived' & active=False) instead of permanently deleting."""
        ctx = self.env.context
        if (
            ctx.get('install_mode')
            or ctx.get('module_loading')
            or ctx.get('uninstall_mode')
            or ctx.get('hard_delete')
            or ctx.get('force_unlink')
        ):
            return super().unlink()
        self.check_access('unlink')
        to_archive = self.filtered(lambda r: r.state != 'archived')
        if to_archive:
            to_archive.with_context(tracking_disable=False, kms_doc_workflow=True).write({'state': 'archived'})
            for rec in to_archive:
                rec.version_ids.sudo().write({'state': 'superseded'})
                self.env['kms.lms.audit.log'].log_event(
                    action='archive',
                    subsystem='kms_doc',
                    res_model='kms.document',
                    res_id=rec.id,
                    document_name=rec.name,
                    company_id=rec.company_id.id,
                    details=f"Archived instead of permanent deletion by {self.env.user.name}.",
                )
        return super().unlink()

    def action_new_revision(self):
        """Move an approved document back to Draft so SME/Reviewer can prepare the next version."""
        for rec in self:
            if rec.state != 'approved':
                raise ValidationError(_("Only Approved documents can start a new revision."))
            rec.with_context(kms_doc_workflow=True).write({'state': 'draft', 'review_alert_sent': False})
            self.env['kms.lms.audit.log'].notify_users(
                rec,
                [rec.author_id, rec.reviewer_id],
                subject=_("Document New Revision Started: %s") % rec.name,
                message_text=_("New revision initiated from %s by %s on '%s'. Upload updated file and re-submit for review.") % (
                    rec.current_version_number or 'v1.0', self.env.user.name, rec.name
                ),
                toast_type='info',
            )
            self.env['kms.lms.audit.log'].log_event(
                action='modify',
                subsystem='kms_doc',
                res_model='kms.document',
                res_id=rec.id,
                document_name=rec.name,
                version_label=rec.current_version_number or 'v1.0',
                company_id=rec.company_id.id,
                details=f"New revision started by {self.env.user.name}.",
            )

    def action_open_external_link(self):
        """Item #1: Redirect authorized users to the governed external/reference link."""
        self.ensure_one()
        allowed, reason = self._check_document_access(check_download=False)
        if not allowed:
            self.env['kms.lms.audit.log'].log_event(
                action='denied', subsystem='kms_doc', res_model='kms.document',
                res_id=self.id, document_name=self.name, company_id=self.company_id.id, details=reason,
            )
            raise UserError(reason)
        links = self._get_all_links()
        url = links[0]['url'] if links else ''
        if not url:
            raise UserError(_("No external link is configured on this document."))
        if not url.startswith(('http://', 'https://', '/')):
            url = f'https://{url}'
        self.sudo().write({'view_count': self.view_count + 1})
        self.env['kms.lms.audit.log'].log_event(
            action='view',
            subsystem='kms_doc',
            res_model='kms.document',
            res_id=self.id,
            document_name=self.name,
            version_label=self.current_version_number or 'Draft',
            company_id=self.company_id.id,
            details=f"Opened external link by {self.env.user.name}."
        )
        return {
            'type': 'ir.actions.act_url',
            'url': url,
            'target': 'new',
        }

    def action_view_secure_document(self):
        """Opens the document inside the secure watermarked in-browser viewer, or redirects to video/link."""
        self.ensure_one()
        allowed, reason = self._check_document_access(check_download=False)
        if not allowed:
            self.env['kms.lms.audit.log'].log_event(
                action='denied', subsystem='kms_doc', res_model='kms.document',
                res_id=self.id, document_name=self.name, company_id=self.company_id.id, details=reason,
            )
            raise UserError(reason)
        rec_sudo = self.sudo()
        items = rec_sudo._get_all_download_items()
        videos = rec_sudo._get_all_video_assets()
        links = rec_sudo._get_all_links()
        if not items and not videos and links:
            return self.action_open_external_link()
        self.sudo().write({'view_count': self.view_count + 1})
        self.env['kms.lms.audit.log'].log_event(
            action='view',
            subsystem='kms_doc',
            res_model='kms.document',
            res_id=self.id,
            document_name=self.name,
            version_label=self.current_version_number or 'Draft',
            company_id=self.company_id.id,
            details=f"Viewed securely by {self.env.user.name}."
        )
        return {
            'type': 'ir.actions.act_url',
            'url': f'/kms/document/view/{self.id}',
            'target': 'new',
        }

    def action_download_watermarked_file(self):
        """Triggers secure watermarked download, prompting for password if document encryption is enabled."""
        self.ensure_one()
        allowed, reason = self._check_document_access(check_download=True)
        if not allowed:
            self.env['kms.lms.audit.log'].log_event(
                action='denied', subsystem='kms_doc', res_model='kms.document',
                res_id=self.id, document_name=self.name, company_id=self.company_id.id, details=reason,
            )
            raise UserError(_("Access Restriction: %s") % reason)

        if self.is_encrypted:
            wiz = self.env['kms.document.download.wizard'].create({
                'document_id': self.id,
            })
            return {
                'type': 'ir.actions.act_window',
                'name': _('Set Password for Encrypted Download'),
                'res_model': 'kms.document.download.wizard',
                'res_id': wiz.id,
                'view_mode': 'form',
                'views': [[False, 'form']],
                'target': 'new',
            }

        return {
            'type': 'ir.actions.act_url',
            'url': f'/kms/document/download/{self.id}',
            'target': 'self',
        }


class KmsDocumentDownloadToken(models.TransientModel):
    _name = 'kms.document.download.token'
    _description = 'Ephemeral Encrypted Download Password Token'

    token = fields.Char(required=True, index=True)
    document_id = fields.Many2one('kms.document', ondelete='cascade')
    version_id = fields.Many2one('kms.document.version', ondelete='cascade')
    library_id = fields.Many2one('kms.digital.library', ondelete='cascade')
    user_id = fields.Many2one('res.users', required=True, ondelete='cascade')
    pdf_password = fields.Char(required=True)


class KmsDocumentDownloadWizard(models.TransientModel):
    _name = 'kms.document.download.wizard'
    _description = 'Set PDF Open Password Before Download'

    document_id = fields.Many2one('kms.document', string='Document', readonly=True)
    version_id = fields.Many2one('kms.document.version', string='Version', readonly=True)
    library_id = fields.Many2one('kms.digital.library', string='Digital Library Material', readonly=True)
    password = fields.Char(string='Set Open Password')
    confirm_password = fields.Char(string='Confirm Password')

    def action_confirm_download(self):
        self.ensure_one()
        if not self.password or len(self.password) < 4:
            raise ValidationError(_("Password must be at least 4 characters long."))
        if self.password != self.confirm_password:
            raise ValidationError(_("Passwords do not match. Please enter the same password twice."))
        import secrets
        token_str = secrets.token_urlsafe(32)
        self.env['kms.document.download.token'].sudo().create({
            'token': token_str,
            'document_id': self.document_id.id if self.document_id else False,
            'version_id': self.version_id.id if self.version_id else False,
            'library_id': self.library_id.id if self.library_id else False,
            'user_id': self.env.user.id,
            'pdf_password': self.password,
        })
        if self.library_id:
            target_url = f'/kms/library/download/{self.library_id.id}?dl_token={token_str}'
        elif self.version_id:
            target_url = f'/kms/document/version/download/{self.version_id.id}?dl_token={token_str}'
        else:
            target_url = f'/kms/document/download/{self.document_id.id}?dl_token={token_str}'
        return {
            'type': 'ir.actions.client',
            'tag': 'kms_download_and_close_wizard',
            'params': {
                'url': target_url,
            },
        }


class KmsDocumentVersion(models.Model):
    """
    FR-KMS-003: Version Control & Immutable Lifecycle Storage
    """
    _name = 'kms.document.version'
    _description = 'KMS Document Version'
    _order = 'create_date desc, id desc'

    document_id = fields.Many2one('kms.document', string='Governed Document', required=True, ondelete='cascade')
    company_id = fields.Many2one('res.company', related='document_id.company_id', store=True, index=True)
    version_number = fields.Char(string='Version Number', required=True, default='v1.0')
    file_binary = fields.Binary(string='Version File Binary', required=False, attachment=False)
    file_name = fields.Char(string='File Name')
    attachment_ids = fields.Many2many(
        'ir.attachment',
        'kms_doc_version_attachment_rel',
        'version_id',
        'attachment_id',
        string='Version Attachments',
    )
    change_summary = fields.Text(string='Summary of Changes')
    active = fields.Boolean(string='Active', default=True, tracking=True, index=True)
    state = fields.Selection([
        ('draft', 'Draft Version'),
        ('approved', 'Approved Version'),
        ('superseded', 'Superseded / Archived')
    ], string='Version State', default='draft')
    approved_by = fields.Many2one('res.users', string='Approved By')
    approval_date = fields.Datetime(string='Approval Date')
    user_can_download = fields.Boolean(string='Can Download', compute='_compute_user_can_download')

    @api.depends_context('uid')
    def _compute_user_can_download(self):
        for ver in self:
            if ver.document_id:
                allowed, _reason = ver.document_id._check_document_access(check_download=True)
                ver.user_can_download = allowed
            else:
                ver.user_can_download = False

    def _is_privileged_version_user(self):
        """Return True if current user may inspect or manage historical versions."""
        self.ensure_one()
        user = self.env.user
        doc = self.document_id
        return bool(
            self.env.su
            or user._is_superuser()
            or user.has_group('base.group_system')
            or user.has_group('bunna_kms_lms.group_kms_lms_content_owner')
            or user.has_group('bunna_kms_lms.group_kms_lms_kmlid')
            or user.has_group('bunna_kms_lms.group_kms_lms_manager')
            or user.has_group('bunna_kms_lms.group_kms_lms_auditor')
            or user == doc.author_id
            or user == doc.reviewer_id
        )

    def action_view_version_file(self):
        """Open this historical/active version snapshot in the secure viewer (Admin / HR / Owners only)."""
        self.ensure_one()
        if not self._is_privileged_version_user():
            raise AccessError(_("Access Denied: Only Administrators, HR/KM Reviewers, or Content Owners can inspect historical document versions."))
        return {
            'type': 'ir.actions.act_url',
            'url': f'/kms/document/version/view/{self.id}',
            'target': 'new',
        }

    def action_download_version_file(self):
        """Download this version snapshot through the watermarked & encryption-enforced PDF endpoint."""
        self.ensure_one()
        doc = self.document_id
        if not self._is_privileged_version_user() and self != doc.current_version_id:
            raise AccessError(_("Access Denied: Only Administrators, HR/KM Reviewers, or Content Owners can download historical document versions."))
        allowed, reason = doc._check_document_access(check_download=True)
        if not allowed:
            self.env['kms.lms.audit.log'].log_event(
                action='denied', subsystem='kms_doc', res_model='kms.document',
                res_id=doc.id, document_name=doc.name, version_label=self.version_number,
                company_id=doc.company_id.id, details=reason,
            )
            raise UserError(_("Access Restriction: %s") % reason)

        if doc.is_encrypted:
            wiz = self.env['kms.document.download.wizard'].create({
                'document_id': doc.id,
                'version_id': self.id,
            })
            return {
                'type': 'ir.actions.act_window',
                'name': _('Set Password for Encrypted Version Download'),
                'res_model': 'kms.document.download.wizard',
                'res_id': wiz.id,
                'view_mode': 'form',
                'target': 'new',
            }

        return {
            'type': 'ir.actions.act_url',
            'url': f'/kms/document/version/download/{self.id}',
            'target': 'self',
        }

    def write(self, vals):
        if vals.get('active_file'):
            self._validate_unencrypted_pdf(vals['active_file'])
        if not self.env.su and not self.env.context.get('kms_doc_workflow'):
            for rec in self:
                if rec.state in ('approved', 'superseded'):
                    raise ValidationError(_(
                        "Locked Version: Version '%s' (%s) is '%s' and cannot be modified.")
                        % (rec.version_number, rec.document_id.name, rec.state))
        return super().write(vals)

    def unlink(self):
        if not self.env.su:
            for rec in self:
                if rec.state in ('approved', 'superseded'):
                    raise ValidationError(_(
                        "Locked Version: Approved or superseded document version '%s' cannot be deleted.")
                        % rec.version_number)
        return super().unlink()

    def read(self, fields=None, load='_classic_read'):
        """Block direct binary reads on version files when parent document prohibits download or user lacks historical privilege."""
        if (fields is None or 'file_binary' in fields) and not self.env.su and not self.env.context.get('bin_size'):
            for ver in self:
                allowed, reason = ver.document_id._check_document_access(user=self.env.user, check_download=True)
                if not allowed:
                    raise AccessError(reason)
        return super().read(fields=fields, load=load)


class KmsDocumentCompetencyLine(models.Model):
    """Target competencies and proficiency level employees should reach after reading the governed document."""
    _name = 'kms.document.competency.line'
    _description = 'KMS Document Target Competency'
    _order = 'id'

    document_id = fields.Many2one('kms.document', string='Document', required=True, ondelete='cascade')
    competency_id = fields.Many2one('competency.competency', string='Competency', required=True, ondelete='restrict')
    target_level = fields.Selection([
        ('1', 'Level 1 - Basic'),
        ('2', 'Level 2 - Intermediate'),
        ('3', 'Level 3 - Advanced'),
        ('4', 'Level 4 - Expert'),
    ], string='Target Level to Reach', default='3', required=True)

    @api.constrains('document_id', 'competency_id')
    def _check_unique_competency(self):
        for rec in self:
            if rec.document_id and rec.competency_id:
                dup = rec.document_id.competency_line_ids.filtered(
                    lambda l: l.id != rec.id and l.competency_id.id == rec.competency_id.id
                )
                if dup:
                    raise ValidationError(_(
                        "Duplicate Competency Blocked: '%s' is already added to document '%s'."
                    ) % (rec.competency_id.name, rec.document_id.name))

    def _check_parent_editable(self, docs):
        if self.env.su or self.env.context.get('kms_doc_workflow'):
            return
        for doc in docs:
            if doc and doc.state in ('approved', 'archived'):
                raise ValidationError(_(
                    "Read-Only Document: '%s' is %s and its Target Competencies cannot be modified."
                ) % (doc.name, dict(doc._fields['state'].selection).get(doc.state, doc.state)))

    @api.model_create_multi
    def create(self, vals_list):
        doc_ids = [v['document_id'] for v in vals_list if v.get('document_id')]
        if doc_ids:
            self._check_parent_editable(self.env['kms.document'].browse(doc_ids))
        return super().create(vals_list)

    def write(self, vals):
        self._check_parent_editable(self.mapped('document_id'))
        return super().write(vals)

    def unlink(self):
        self._check_parent_editable(self.mapped('document_id'))
        return super().unlink()


class KmsDocumentLink(models.Model):
    """Multiple external / reference links attached to a governed KMS document."""
    _name = 'kms.document.link'
    _description = 'KMS Document Reference Link'
    _rec_name = 'url'
    _order = 'id asc'

    document_id = fields.Many2one('kms.document', string='Document', required=False, ondelete='cascade')
    name = fields.Char(string='Link Title / Label')
    url = fields.Char(string='URL', required=True)
    description = fields.Char(string='Description')

    def action_open_link(self):
        self.ensure_one()
        doc = self.document_id
        allowed, reason = doc._check_document_access(check_download=False)
        if not allowed:
            self.env['kms.lms.audit.log'].log_event(
                action='denied', subsystem='kms_doc', res_model='kms.document',
                res_id=doc.id, document_name=doc.name, company_id=doc.company_id.id, details=reason,
            )
            raise UserError(reason)
        url = (self.url or '').strip()
        if not url:
            raise UserError(_("No URL is specified on this link."))
        if not url.startswith(('http://', 'https://', '/')):
            url = f'https://{url}'
        doc.sudo().write({'view_count': doc.view_count + 1})
        self.env['kms.lms.audit.log'].log_event(
            action='view',
            subsystem='kms_doc',
            res_model='kms.document',
            res_id=doc.id,
            document_name=doc.name,
            version_label=doc.current_version_number or 'Draft',
            company_id=doc.company_id.id,
            details=f"Opened reference link '{self.name or url}' by {self.env.user.name}."
        )
        return {
            'type': 'ir.actions.act_url',
            'url': url,
            'target': 'new',
        }
