# -*- coding: utf-8 -*-
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError, UserError, AccessError
from .kms_document import _extract_document_text as _extract_library_text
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
    external_url = fields.Char(string='External Regulatory / Online Link', help='Official external reference source if hosted outside.')
    video_asset_id = fields.Many2one('lms.video.asset', string='Shared Internal Reference Video', domain="[('usage_scope', 'in', ('kms', 'both'))]")
    attachment_ids = fields.One2many('kms.digital.library.attachment', 'library_id', string='Additional Attachments (Multiple PDFs / Files)')
    video_ids = fields.One2many('kms.digital.library.video', 'library_id', string='Additional Videos (Playlist)')
    link_ids = fields.One2many('kms.digital.library.link', 'library_id', string='Additional Reference Links')
    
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

    @api.constrains('file_binary', 'external_url', 'video_asset_id', 'attachment_ids', 'video_ids', 'link_ids')
    def _check_content_source(self):
        for rec in self:
            if not (rec.file_binary or rec.external_url or rec.video_asset_id or rec.attachment_ids or rec.video_ids or rec.link_ids):
                raise ValidationError(_("Validation Error: Please upload a reference file, link a shared video asset, or provide an authorized external URL."))
            if rec.file_binary:
                company = rec.company_id or self.env.company
                max_mb = company.kms_max_upload_size_mb or 50
                try:
                    raw_len = len(base64.b64decode(rec.file_binary))
                    if raw_len > max_mb * 1024 * 1024:
                        raise ValidationError(_("File exceeds maximum configured upload limit of %s MB.") % max_mb)
                except ValidationError:
                    raise
                except Exception:
                    pass

    @api.depends('file_binary', 'view_only', 'allowed_department_ids', 'allowed_branch_ids',
                 'allowed_job_ids', 'allowed_employee_ids', 'download_department_ids',
                 'download_branch_ids', 'download_job_ids', 'download_employee_ids')
    @api.depends_context('uid')
    def _compute_user_can_download(self):
        for rec in self:
            if not rec.file_binary:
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
            if rec.file_binary:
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
            'file_name': self.file_name or f"{self.title}_{version_num}.pdf",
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
        if vals.get('file_binary'):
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

    @staticmethod
    def _is_video_filename(filename):
        ext = (filename or '').strip().lower()
        return ext.endswith(('.mp4', '.webm', '.mov', '.m4v', '.avi', '.mkv', '.ogg', '.ogv'))

    def _get_all_file_items(self, include_binary=True):
        self.ensure_one()
        rec_sudo = self.sudo()
        items = []
        if rec_sudo.file_binary:
            fn = rec_sudo.file_name or rec_sudo.title or f"library_{rec_sudo.id}"
            items.append({
                'file_binary': rec_sudo.file_binary if include_binary else False,
                'file_name': fn,
                'label': fn,
                'record': rec_sudo,
                'field_name': 'file_binary',
            })
        for att in rec_sudo.attachment_ids.sorted(key=lambda a: (a.sequence, a.id)):
            if att.file_binary:
                fn = att.file_name or att.name or f"attachment_{att.id}"
                items.append({
                    'file_binary': att.file_binary if include_binary else False,
                    'file_name': fn,
                    'label': att.name or fn,
                    'record': att,
                    'field_name': 'file_binary',
                })
        return items

    def _get_all_video_items(self, include_binary=True):
        self.ensure_one()
        rec_sudo = self.sudo()
        videos = []
        seen_asset_ids = set()
        for fitem in self._get_all_file_items(include_binary=include_binary):
            if self._is_video_filename(fitem['file_name']):
                videos.append({
                    'title': fitem['label'],
                    'file_binary': fitem['file_binary'],
                    'file_name': fitem['file_name'],
                    'asset_id': False,
                    'record': fitem['record'],
                    'field_name': fitem['field_name'],
                })
        if rec_sudo.video_asset_id and (rec_sudo.video_asset_id.video_filename or rec_sudo.video_asset_id.video_file):
            seen_asset_ids.add(rec_sudo.video_asset_id.id)
            videos.append({
                'title': rec_sudo.video_asset_id.name or rec_sudo.title,
                'file_binary': rec_sudo.video_asset_id.video_file if include_binary else False,
                'file_name': rec_sudo.video_asset_id.video_filename or f"{rec_sudo.title}.mp4",
                'asset_id': rec_sudo.video_asset_id.id,
                'record': rec_sudo.video_asset_id,
                'field_name': 'video_file',
            })
        for vline in rec_sudo.video_ids.sorted(key=lambda v: (v.sequence, v.id)):
            asset = vline.video_asset_id
            if asset and asset.id not in seen_asset_ids and (asset.video_filename or asset.video_file):
                seen_asset_ids.add(asset.id)
                videos.append({
                    'title': vline.name or asset.name or rec_sudo.title,
                    'file_binary': asset.video_file if include_binary else False,
                    'file_name': asset.video_filename or f"{asset.name}.mp4",
                    'asset_id': asset.id,
                    'record': asset,
                    'field_name': 'video_file',
                })
        return videos

    def _get_all_link_items(self):
        self.ensure_one()
        rec_sudo = self.sudo()
        links = []
        ext = (rec_sudo.external_url or '').strip()
        if ext:
            if not ext.startswith(('http://', 'https://', '/')):
                ext = f'https://{ext}'
            links.append({'title': rec_sudo.title or _('Primary Reference Link'), 'url': ext, 'description': ''})
        for ln in rec_sudo.link_ids.sorted(key=lambda l: (l.sequence, l.id)):
            u = (ln.url or '').strip()
            if not u:
                continue
            if not u.startswith(('http://', 'https://', '/')):
                u = f'https://{u}'
            links.append({'title': ln.name or u, 'url': u, 'description': ln.description or ''})
        return links

    def _is_video_content(self):
        self.ensure_one()
        file_items = self._get_all_file_items()
        if any(not self._is_video_filename(f['file_name']) for f in file_items):
            return False
        return bool(self._get_all_video_items())

    def action_read_material(self):
        """Logs consultative reading access for analytics and opens file/video/links viewer."""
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

        file_items = self._get_all_file_items()
        video_items = self._get_all_video_items()
        link_items = self._get_all_link_items()
        if not file_items and not video_items and len(link_items) == 1:
            return {
                'type': 'ir.actions.act_url',
                'url': link_items[0]['url'],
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

        if self.is_encrypted and not self._is_video_content():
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
    file_binary = fields.Binary(string='Version File Binary', required=True, attachment=False)
    file_name = fields.Char(string='File Name')
    change_summary = fields.Text(string='Summary of Changes')
    state = fields.Selection([
        ('draft', 'Draft Version'),
        ('approved', 'Active Version'),
        ('superseded', 'Superseded'),
    ], string='Version Status', default='approved', index=True)
    uploaded_by = fields.Many2one('res.users', string='Uploaded By', readonly=True)
    version_date = fields.Datetime(string='Version Date', default=fields.Datetime.now, readonly=True)


class KmsDigitalLibraryAttachment(models.Model):
    _name = 'kms.digital.library.attachment'
    _description = 'Digital Library Additional Attachment'
    _order = 'sequence, id'

    library_id = fields.Many2one('kms.digital.library', string='Library Material', required=True, ondelete='cascade')
    sequence = fields.Integer(string='Order', default=10)
    name = fields.Char(string='Attachment Title')
    file_binary = fields.Binary(string='File', attachment=False, required=True)
    file_name = fields.Char(string='File Name')


class KmsDigitalLibraryVideo(models.Model):
    _name = 'kms.digital.library.video'
    _description = 'Digital Library Video Playlist Item'
    _order = 'sequence, id'

    library_id = fields.Many2one('kms.digital.library', string='Library Material', required=True, ondelete='cascade')
    sequence = fields.Integer(string='Order', default=10)
    name = fields.Char(string='Video Title')
    video_asset_id = fields.Many2one('lms.video.asset', string='Video Asset', required=True, ondelete='restrict', domain="[('usage_scope', 'in', ('kms', 'both'))]")


class KmsDigitalLibraryLink(models.Model):
    _name = 'kms.digital.library.link'
    _description = 'Digital Library Reference Link'
    _order = 'sequence, id'

    library_id = fields.Many2one('kms.digital.library', string='Library Material', required=True, ondelete='cascade')
    sequence = fields.Integer(string='Order', default=10)
    name = fields.Char(string='Link Title', required=True)
    url = fields.Char(string='Reference URL', required=True)
    description = fields.Char(string='Notes / Description')

    def action_open_link(self):
        self.ensure_one()
        lib = self.library_id
        allowed, reason = lib._check_library_access(check_download=False)
        if not allowed:
            raise UserError(reason)
        url = (self.url or '').strip()
        if not url:
            raise UserError(_("No URL is configured on this link."))
        if not url.startswith(('http://', 'https://', '/')):
            url = f'https://{url}'
        lib.sudo().write({'access_count': lib.access_count + 1})
        return {
            'type': 'ir.actions.act_url',
            'url': url,
            'target': 'new',
        }
