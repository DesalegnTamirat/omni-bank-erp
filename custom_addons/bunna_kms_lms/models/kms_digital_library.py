# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError, UserError, AccessError
from .kms_document import _extract_document_text as _extract_library_text, _is_video_filename
from .kms_large_storage import LARGE_FILE_THRESHOLD_BYTES
import base64
import logging

_logger = logging.getLogger(__name__)

class KmsLibraryTopic(models.Model):
    _name = 'kms.library.topic'
    _description = 'Digital Library Curated Topic'
    _order = 'name'

    name = fields.Char(string='Topic Name', required=True)
    description = fields.Text(string='Description')


class KmsDigitalLibrary(models.Model):
    """
    FR-KMS-005, FR-KMS-006, FR-KMS-007, FR-KMS-008
    Digital Library: Curated collection of reference and learning materials (E-Books, Whitepapers,
    Research Articles, Training References) distinct from governed policies/SOPs.
    Linked directly to LMS courses.
    """
    _name = 'kms.digital.library'
    _description = 'Digital Library Reference Material'
    _inherit = ['mail.thread', 'mail.activity.mixin']
    _rec_name = 'title'
    _order = 'title'

    company_id = fields.Many2one('res.company', string='Organization / Company', default=lambda self: self.env.company, required=True, index=True)
    uploader_id = fields.Many2one('res.users', string='Uploaded By', default=lambda self: self.env.user, tracking=True)
    target_department_ids = fields.Many2many('hr.department', string='Recommended Departments')
    extracted_text = fields.Text(string='Indexed Full-Text Content', copy=False)
    user_can_download = fields.Boolean(string='Can Download', compute='_compute_user_can_download')

    title = fields.Char(string='Title', required=True, tracking=True, index=True)
    author = fields.Char(string='Author(s) / Creator', required=True, tracking=True)
    publisher = fields.Char(string='Publisher / Source Institution')
    publication_date = fields.Date(string='Publication Date', tracking=True)
    publication_year = fields.Integer(
        string='Publication Year',
        compute='_compute_publication_year',
        store=True,
        readonly=False,
    )
    isbn_issn = fields.Char(string='ISBN / ISSN / DOI')
    
    material_type_id = fields.Many2one('kms.library.material.type', string='Material Classification', required=True, tracking=True)

    topic_ids = fields.Many2many(
        'kms.library.topic',
        string='Topics / Subject Areas',
        required=True,
        help='Select or add subject areas/topics for this material (e.g. Risk Management, Credit Analysis, IFRS, AML/CFT).',
    )
    target_job_ids = fields.Many2many('hr.job', string='Recommended for Roles / Job Titles')
    
    # Direct integration to LMS Courses
    related_course_ids = fields.Many2many('lms.course', string='Linked LMS Courses', help='Course(s) where this material serves as essential or recommended reference.')

    file_binary = fields.Binary(string='Material File (PDF / EPUB)', attachment=False)
    file_name = fields.Char(string='File Name')
    attachment_ids = fields.Many2many(
        'ir.attachment',
        'kms_library_attachment_rel',
        'lib_id',
        'attachment_id',
        string='Reference Files (Multiple PDF / EPUB / Video / Media)',
        help='Upload one or more files. Uploading additional files retains all existing attachments.',
    )
    external_url = fields.Char(string='External Regulatory / Online Link', help='Official external reference source if hosted outside.')
    link_ids = fields.One2many(
        'kms.digital.library.link',
        'library_id',
        string='External / Reference Links',
        copy=True,
    )
    external_link_ids = fields.Many2many(
        'kms.digital.library.link',
        'kms_library_external_link_rel',
        'lib_id',
        'link_id',
        string='External Links',
        help='Paste one or more URLs and press Enter to add each link.',
    )
    video_asset_id = fields.Many2one('lms.video.asset', string='Shared Internal Reference Video', domain="[('usage_scope', 'in', ('kms', 'both'))]")
    video_asset_ids = fields.Many2many(
        'lms.video.asset',
        'kms_library_video_rel',
        'lib_id',
        'video_id',
        string='Shared Internal Reference Videos',
        domain="[('usage_scope', 'in', ('kms', 'both'))]",
        help='Attach one or more internal reference video assets.',
    )
    attachment_count = fields.Integer(string='File Count', compute='_compute_media_counts')
    video_count = fields.Integer(string='Video Count', compute='_compute_media_counts')
    link_count = fields.Integer(string='Link Count', compute='_compute_media_counts')
    has_file_content = fields.Boolean(string='Has File Content', compute='_compute_media_counts')
    has_video_content = fields.Boolean(string='Has Video Content', compute='_compute_media_counts')
    has_link_content = fields.Boolean(string='Has Link Content', compute='_compute_media_counts')
    is_multi_file = fields.Boolean(string='Has Multiple Files', compute='_compute_media_counts')
    
    view_only = fields.Boolean(
        string='View-Only (Restricted Download)', 
        default=False, 
        help='If checked, download is restricted to Authorized Downloaders and material can only be read inside the in-app reader for others.'
    )
    is_encrypted = fields.Boolean(
        string='Encrypted (Password-Protected Download)',
        default=False,
        help='If checked, downloaded PDFs are encrypted and require a user-defined password to open.',
    )

    # Access Control & Distribution Scope (matches kms.document)
    allowed_department_ids = fields.Many2many('hr.department', 'kms_lib_allowed_dept_rel', 'lib_id', 'dept_id', string='Allowed Departments')
    allowed_branch_ids = fields.Many2many('operating.unit', 'kms_lib_allowed_ou_rel', 'lib_id', 'ou_id', string='Allowed Work Units')
    allowed_job_ids = fields.Many2many('hr.job', 'kms_lib_allowed_job_rel', 'lib_id', 'job_id', string='Allowed Job Positions')
    allowed_employee_ids = fields.Many2many('hr.employee', 'kms_lib_allowed_emp_rel', 'lib_id', 'emp_id', string='Allowed Employees')
    allowed_domain_ou_ids = fields.Many2many('operating.unit', compute='_compute_scope_domains', store=False)
    allowed_domain_job_ids = fields.Many2many('hr.job', compute='_compute_scope_domains', store=False)
    allowed_domain_emp_ids = fields.Many2many('hr.employee', compute='_compute_scope_domains', store=False)

    download_department_ids = fields.Many2many('hr.department', 'kms_lib_dl_dept_rel', 'lib_id', 'dept_id', string='Allowed Download Departments')
    download_branch_ids = fields.Many2many('operating.unit', 'kms_lib_dl_ou_rel', 'lib_id', 'ou_id', string='Allowed Download Work Units')
    download_job_ids = fields.Many2many('hr.job', 'kms_lib_dl_job_rel', 'lib_id', 'job_id', string='Allowed Download Job Positions')
    download_employee_ids = fields.Many2many('hr.employee', 'kms_lib_dl_emp_rel', 'lib_id', 'emp_id', string='Allowed Download Employees')
    download_domain_ou_ids = fields.Many2many('operating.unit', compute='_compute_scope_domains', store=False)
    download_domain_job_ids = fields.Many2many('hr.job', compute='_compute_scope_domains', store=False)
    download_domain_emp_ids = fields.Many2many('hr.employee', compute='_compute_scope_domains', store=False)

    # Target Competencies & Version Control (matches kms.document)
    competency_line_ids = fields.One2many('kms.digital.library.competency.line', 'library_id', string='Target Competencies')
    version_ids = fields.One2many('kms.digital.library.version', 'library_id', string='Version History')
    current_version_id = fields.Many2one('kms.digital.library.version', string='Active Version', readonly=True)
    current_version_number = fields.Char(related='current_version_id.version_number', string='Version', store=True, readonly=True)

    abstract = fields.Text(string='Abstract / Summary', required=True)
    access_count = fields.Integer(string='Access / Read Count', default=0, readonly=True)
    download_count = fields.Integer(string='Download Count', default=0, readonly=True)

    @api.depends(
        'allowed_department_ids', 'allowed_branch_ids', 'allowed_job_ids',
        'download_department_ids', 'download_branch_ids', 'download_job_ids',
    )
    def _compute_scope_domains(self):
        helper = self.env['kms.lms.scope.mixin']
        for rec in self:
            a_ou, a_job, a_emp = helper.resolve_cascading_scope_ids(
                rec.allowed_department_ids, rec.allowed_branch_ids, rec.allowed_job_ids
            )
            d_ou, d_job, d_emp = helper.resolve_cascading_scope_ids(
                rec.download_department_ids, rec.download_branch_ids, rec.download_job_ids
            )
            rec.allowed_domain_ou_ids = [(6, 0, a_ou)]
            rec.allowed_domain_job_ids = [(6, 0, a_job)]
            rec.allowed_domain_emp_ids = [(6, 0, a_emp)]
            rec.download_domain_ou_ids = [(6, 0, d_ou)]
            rec.download_domain_job_ids = [(6, 0, d_job)]
            rec.download_domain_emp_ids = [(6, 0, d_emp)]

    @api.depends('publication_date')
    def _compute_publication_year(self):
        for rec in self:
            if rec.publication_date:
                rec.publication_year = rec.publication_date.year

    @api.constrains('publication_date', 'publication_year')
    def _check_publication_year(self):
        today = fields.Date.context_today(self)
        current_year = today.year
        for rec in self:
            if rec.publication_date:
                if rec.publication_date.year < 1800 or rec.publication_date > today:
                    raise ValidationError(_(
                        "Validation Error: Publication Date (%s) must be between 1800-01-01 and today (%s)."
                    ) % (rec.publication_date, today))
            elif rec.publication_year:
                if rec.publication_year < 1800 or rec.publication_year > current_year:
                    raise ValidationError(_(
                        "Validation Error: Publication Year (%s) must be between 1800 and the current year (%s)."
                    ) % (rec.publication_year, current_year))

    @api.depends(
        'file_binary', 'file_name', 'attachment_ids',
        'video_asset_id', 'video_asset_ids',
        'external_url', 'link_ids', 'external_link_ids',
    )
    def _compute_media_counts(self):
        for rec in self:
            rec_s = rec.sudo()
            atts = rec_s.attachment_ids
            has_legacy = bool(rec_s.file_binary)
            file_count = len(atts) if atts else (1 if has_legacy else 0)
            video_assets = rec_s.video_asset_ids | rec_s.video_asset_id
            video_atts = atts.filtered(lambda a: _is_video_filename(a.name, a.mimetype))
            has_legacy_vid = bool(not atts and rec_s.file_name and _is_video_filename(rec_s.file_name))
            link_count = len(rec_s._get_all_links())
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

    def _get_all_download_items(self, include_datas=True):
        """Return list of downloadable file dicts for this digital library item."""
        self.ensure_one()
        rec_s = self.sudo()
        items = []
        if rec_s.attachment_ids:
            for att in rec_s.attachment_ids:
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
        if not items and (rec_s.with_context(bin_size=True).file_binary if not include_datas else rec_s.file_binary):
            fname = rec_s.file_name or f"{rec_s.title}.pdf"
            items.append({
                'kind': 'legacy',
                'id': rec_s.id,
                'name': fname,
                'datas': rec_s.file_binary if include_datas else None,
                'mimetype': 'application/octet-stream',
                'is_video': _is_video_filename(fname),
            })
        return items

    def _validate_and_sync_attachments(self, sync_legacy=True):
        for rec in self:
            rec_s = rec.sudo()
            company = rec_s.company_id or self.env.company
            max_mb = company.kms_max_upload_size_mb if company.kms_max_upload_size_mb is not None else 10240
            text_parts = []
            for att in rec_s.attachment_ids:
                att_s = att.sudo()
                if att_s.res_model != 'kms.digital.library' or att_s.res_id != rec.id:
                    att_s.write({'res_model': 'kms.digital.library', 'res_id': rec.id})
                raw_len = att_s._kms_get_actual_size()
                if max_mb and raw_len > max_mb * 1024 * 1024:
                    raise ValidationError(_(
                        "File '%s' exceeds maximum configured upload limit of %s MB."
                    ) % (att_s.name or 'Attachment', max_mb))
                if raw_len <= LARGE_FILE_THRESHOLD_BYTES and not att_s.kms_storage_relpath and att_s.datas:
                    if not _is_video_filename(att_s.name, att_s.mimetype):
                        rec._validate_unencrypted_pdf(att_s.datas)
                        txt = _extract_library_text(att_s.datas)
                        if txt:
                            text_parts.append(txt)
            updates = {}
            if sync_legacy and rec_s.attachment_ids:
                primary = rec_s.attachment_ids.filtered(lambda a: not _is_video_filename(a.name, a.mimetype))[:1] or rec_s.attachment_ids[:1]
                if primary:
                    p_s = primary.sudo()
                    if not p_s.kms_storage_relpath and p_s._kms_get_actual_size() <= LARGE_FILE_THRESHOLD_BYTES and p_s.datas and not rec_s.file_binary:
                        updates['file_binary'] = p_s.datas
                        updates['file_name'] = p_s.name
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
                    if not lnk.library_id:
                        lnk.sudo().write({'library_id': rec.id})
                if not rec_s.external_url:
                    updates['external_url'] = rec_s.external_link_ids[:1].url
            elif rec_s.link_ids and not rec_s.external_url:
                updates['external_url'] = rec_s.link_ids[:1].url
            if updates:
                super(KmsDigitalLibrary, rec.sudo()).write(updates)

    @api.constrains('file_binary', 'attachment_ids', 'external_url', 'link_ids', 'external_link_ids', 'video_asset_id', 'video_asset_ids')
    def _check_content_source(self):
        for rec in self:
            rec_s = rec.sudo()
            has_any = bool(
                rec_s.file_binary
                or rec_s.attachment_ids
                or rec_s.external_url
                or rec_s.link_ids
                or rec_s.external_link_ids
                or rec_s.video_asset_id
                or rec_s.video_asset_ids
            )
            if not has_any:
                raise ValidationError(_("Validation Error: Please upload a reference file, attach a shared video asset, or provide an authorized external URL."))
            if rec_s.file_binary:
                company = rec_s.company_id or self.env.company
                max_mb = company.kms_max_upload_size_mb if company.kms_max_upload_size_mb is not None else 10240
                if max_mb <= 0:
                    continue
                try:
                    raw_len = len(base64.b64decode(rec_s.file_binary))
                    if raw_len > max_mb * 1024 * 1024:
                        raise ValidationError(_("File exceeds maximum configured upload limit of %s MB.") % max_mb)
                except ValidationError:
                    raise
                except Exception:
                    pass

    @api.depends('file_binary', 'attachment_ids', 'video_asset_id', 'video_asset_ids', 'view_only',
                 'allowed_department_ids', 'allowed_branch_ids',
                 'allowed_job_ids', 'allowed_employee_ids', 'download_department_ids',
                 'download_branch_ids', 'download_job_ids', 'download_employee_ids')
    @api.depends_context('uid')
    def _compute_user_can_download(self):
        for rec in self:
            rec_s = rec.sudo()
            if not rec_s.file_binary and not rec_s.attachment_ids and not rec_s.video_asset_id and not rec_s.video_asset_ids:
                rec.user_can_download = False
            else:
                ok, _reason = rec._check_library_access(user=self.env.user, check_download=True)
                rec.user_can_download = ok

    def _check_library_access(self, user=None, check_download=False):
        self.ensure_one()
        checking_su = self.env.su and (user is None)
        user = user or self.env.user
        is_admin = checking_su or user._is_superuser() or user.has_group('base.group_system') or user.has_group('bunna_kms_lms.group_kms_lms_manager')
        if self.company_id and user.company_ids and self.company_id not in user.company_ids and not is_admin:
            return False, _("Cross-organization access denied.")

        emp = self.env['hr.employee'].sudo().search([('user_id', '=', user.id)], limit=1) or user.sudo().employee_id
        helper = self.env['kms.lms.scope.mixin']

        # Read scope check
        has_read_scope = bool(
            self.allowed_department_ids or self.allowed_branch_ids
            or self.allowed_job_ids or self.allowed_employee_ids
        )
        if has_read_scope and not is_admin and user != self.uploader_id:
            if not helper.matches_org_scope(
                emp, self.allowed_department_ids, self.allowed_branch_ids,
                self.allowed_job_ids, self.allowed_employee_ids,
            ):
                return False, _("Access Denied: You are not in the Authorized Readers scope for this material.")

        # Download scope check (mirrors kms.document)
        if check_download and self.view_only:
            has_dl_scope = bool(
                self.download_department_ids or self.download_branch_ids
                or self.download_job_ids or self.download_employee_ids
            )
            if has_dl_scope:
                if is_admin:
                    return True, ''
                if helper.matches_org_scope(
                    emp, self.download_department_ids, self.download_branch_ids,
                    self.download_job_ids, self.download_employee_ids,
                ):
                    return True, ''
                return False, _("Your department, work unit, job position, or account is restricted to View-Only access for this material.")
            return False, _("This reference material is designated 'View-Only' due to content licensing.")

        return True, ''

    def read(self, fields=None, load='_classic_read'):
        """Block direct /web/content download of View-Only Digital Library binaries."""
        if (fields is None or 'file_binary' in fields) and not self.env.su and not self.env.context.get('bin_size'):
            for rec in self:
                if rec.view_only:
                    raise AccessError(_("Download Restricted: This reference material is designated 'View-Only'."))
        return super().read(fields=fields, load=load)

    def init(self):
        self.env.cr.execute("""
            CREATE INDEX IF NOT EXISTS kms_digital_library_fts_idx
            ON kms_digital_library
            USING gin (to_tsvector('english', coalesce(title, '') || ' ' || coalesce(author, '') || ' ' || coalesce(abstract, '') || ' ' || coalesce(extracted_text, '')))
        """)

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
                        "The uploaded PDF is already password-protected. Please upload an unencrypted PDF so KMS can apply dynamic watermarking and download encryption."
                    ))
        except ValidationError:
            raise
        except Exception:
            pass

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('file_binary'):
                self._validate_unencrypted_pdf(vals['file_binary'])
                if not vals.get('extracted_text'):
                    vals['extracted_text'] = _extract_library_text(vals['file_binary'])
        records = super().create(vals_list)
        for rec in records:
            rec._validate_and_sync_attachments(sync_legacy=True)
            if rec.sudo().file_binary or rec.sudo().attachment_ids:
                rec._create_library_version('v1.0', _('Initial digital library upload'))
            self.env['kms.lms.audit.log'].log_event(
                action='create',
                subsystem='kms_lib',
                res_model='kms.digital.library',
                res_id=rec.id,
                document_name=rec.title,
                company_id=rec.company_id.id,
                details=f"Digital Library material created by {self.env.user.name}."
            )
            # Award configurable recognition points for library contribution if enabled
            pts = (rec.company_id or self.env.company).kms_points_library_upload
            emp = rec.uploader_id.employee_id if rec.uploader_id else self.env.user.employee_id
            if pts and emp and 'kms.lms.gamification.point' in self.env:
                self.env['kms.lms.gamification.point'].sudo().create({
                    'employee_id': emp.id,
                    'company_id': rec.company_id.id,
                    'source_type': 'kms_library',
                    'points': pts,
                    'description': f"Digital Library Contribution: {rec.title}",
                    'res_model': 'kms.digital.library',
                    'res_id': rec.id,
                })
        return records

    def _create_library_version(self, version_num, summary):
        self.ensure_one()
        ver = self.env['kms.digital.library.version'].sudo().create({
            'library_id': self.id,
            'version_number': version_num,
            'file_binary': self.sudo().file_binary,
            'file_name': self.file_name or (self.sudo().attachment_ids[:1].name if self.sudo().attachment_ids else f"{self.title}_{version_num}.pdf"),
            'attachment_ids': [(6, 0, self.sudo().attachment_ids.ids)],
            'change_summary': summary,
            'state': 'approved',
            'uploaded_by': self.env.user.id,
            'version_date': fields.Datetime.now(),
        })
        prior = self.version_ids.filtered(lambda v: v.id != ver.id and v.state == 'approved')
        if prior:
            prior.sudo().write({'state': 'superseded'})
        self.sudo().current_version_id = ver.id
        return ver

    def write(self, vals):
        if vals.get('file_binary'):
            self._validate_unencrypted_pdf(vals['file_binary'])
            vals['extracted_text'] = _extract_library_text(vals['file_binary'])
        if vals.get('view_only') is False:
            vals.setdefault('download_department_ids', [(5, 0, 0)])
            vals.setdefault('download_branch_ids', [(5, 0, 0)])
            vals.setdefault('download_job_ids', [(5, 0, 0)])
            vals.setdefault('download_employee_ids', [(5, 0, 0)])
        res = super().write(vals)
        if any(k in vals for k in ('attachment_ids', 'video_asset_id', 'video_asset_ids', 'link_ids', 'external_link_ids')):
            self._validate_and_sync_attachments(sync_legacy=('attachment_ids' in vals))
        if vals.get('file_binary') or vals.get('attachment_ids'):
            for rec in self:
                next_v = 'v1.0'
                if rec.current_version_id and rec.current_version_id.version_number:
                    try:
                        num = float(rec.current_version_id.version_number.replace('v', ''))
                        next_v = f"v{num + 1.0:.1f}"
                    except Exception:
                        next_v = 'v2.0'
                rec._create_library_version(next_v, _('Updated material file'))
        return res

    def action_read_material(self):
        """Logs consultative reading access for analytics and opens file/URL."""
        self.ensure_one()
        allowed, reason = self._check_library_access(check_download=False)
        if not allowed:
            self.env['kms.lms.audit.log'].log_event(
                action='denied', subsystem='kms_lib', res_model='kms.digital.library',
                res_id=self.id, document_name=self.title, company_id=self.company_id.id, details=reason,
            )
            raise UserError(reason)
        self.sudo().write({'access_count': self.access_count + 1})

        self.env['kms.lms.audit.log'].log_event(
            action='view',
            subsystem='kms_lib',
            res_model='kms.digital.library',
            res_id=self.id,
            document_name=self.title,
            company_id=self.company_id.id,
            details=f"Digital Library material accessed by {self.env.user.name}."
        )

        items = self._get_all_download_items()
        videos = self._get_all_video_assets()
        links = self._get_all_links()
        if not items and not videos and links:
            url = links[0]['url']
            if not url.startswith(('http://', 'https://', '/')):
                url = f'https://{url}'
            return {
                'type': 'ir.actions.act_url',
                'url': url,
                'target': 'new',
            }

        return {
            'type': 'ir.actions.act_url',
            'url': f'/kms/library/view/{self.id}',
            'target': 'new',
        }

    def action_download_material(self):
        self.ensure_one()
        allowed, reason = self._check_library_access(check_download=True)
        if not allowed:
            self.env['kms.lms.audit.log'].log_event(
                action='denied', subsystem='kms_lib', res_model='kms.digital.library',
                res_id=self.id, document_name=self.title, company_id=self.company_id.id, details=reason,
            )
            raise UserError(_("Download Restricted: %s") % reason)

        if self.is_encrypted:
            wiz = self.env['kms.document.download.wizard'].create({
                'library_id': self.id,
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
            'url': f'/kms/library/download/{self.id}',
            'target': 'self',
        }


class KmsDigitalLibraryCompetencyLine(models.Model):
    _name = 'kms.digital.library.competency.line'
    _description = 'Digital Library Target Competency'
    _order = 'id'

    library_id = fields.Many2one('kms.digital.library', string='Library Material', required=True, ondelete='cascade')
    competency_id = fields.Many2one('competency.competency', string='Competency', required=True, ondelete='restrict')
    target_level = fields.Selection([
        ('1', 'Level 1 - Basic'),
        ('2', 'Level 2 - Intermediate'),
        ('3', 'Level 3 - Advanced'),
        ('4', 'Level 4 - Expert'),
    ], string='Target Level to Reach', default='3', required=True)


class KmsDigitalLibraryVersion(models.Model):
    _name = 'kms.digital.library.version'
    _description = 'Digital Library Version History'
    _order = 'version_date desc, id desc'

    library_id = fields.Many2one('kms.digital.library', string='Library Material', required=True, ondelete='cascade', index=True)
    version_number = fields.Char(string='Version Number', required=True)
    file_binary = fields.Binary(string='Version File Binary', required=False, attachment=False)
    file_name = fields.Char(string='File Name')
    attachment_ids = fields.Many2many(
        'ir.attachment',
        'kms_lib_version_attachment_rel',
        'version_id',
        'attachment_id',
        string='Version Attachments',
    )
    change_summary = fields.Text(string='Summary of Changes')
    state = fields.Selection([
        ('draft', 'Draft Version'),
        ('approved', 'Active Version'),
        ('superseded', 'Superseded'),
    ], string='Version Status', default='approved', index=True)
    uploaded_by = fields.Many2one('res.users', string='Uploaded By', readonly=True)
    version_date = fields.Datetime(string='Version Date', default=fields.Datetime.now, readonly=True)


class KmsDigitalLibraryLink(models.Model):
    """Multiple external / reference links attached to a Digital Library material."""
    _name = 'kms.digital.library.link'
    _description = 'Digital Library Reference Link'
    _rec_name = 'url'
    _order = 'id asc'

    library_id = fields.Many2one('kms.digital.library', string='Library Material', required=False, ondelete='cascade')
    name = fields.Char(string='Link Title / Label')
    url = fields.Char(string='URL', required=True)
    description = fields.Char(string='Description')

    def action_open_link(self):
        self.ensure_one()
        lib = self.library_id
        allowed, reason = lib._check_library_access(check_download=False)
        if not allowed:
            self.env['kms.lms.audit.log'].log_event(
                action='denied', subsystem='kms_lib', res_model='kms.digital.library',
                res_id=lib.id, document_name=lib.title, company_id=lib.company_id.id, details=reason,
            )
            raise UserError(reason)
        url = (self.url or '').strip()
        if not url:
            raise UserError(_("No URL is specified on this link."))
        if not url.startswith(('http://', 'https://', '/')):
            url = f'https://{url}'
        lib.sudo().write({'access_count': lib.access_count + 1})
        self.env['kms.lms.audit.log'].log_event(
            action='view',
            subsystem='kms_lib',
            res_model='kms.digital.library',
            res_id=lib.id,
            document_name=lib.title,
            company_id=lib.company_id.id,
            details=f"Opened reference link '{self.name or url}' by {self.env.user.name}."
        )
        return {
            'type': 'ir.actions.act_url',
            'url': url,
            'target': 'new',
        }
