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
    publication_year = fields.Integer(string='Publication Year')
    isbn_issn = fields.Char(string='ISBN / ISSN / DOI')
    
    material_type_id = fields.Many2one('kms.library.material.type', string='Material Classification', required=True, tracking=True)

    topic_ids = fields.Many2many('kms.library.topic', string='Curated Topics / Disciplines', required=True)
    target_job_ids = fields.Many2many('hr.job', string='Recommended for Roles / Job Titles')
    
    # Direct integration to LMS Courses
    related_course_ids = fields.Many2many('lms.course', string='Linked LMS Courses', help='Course(s) where this material serves as essential or recommended reference.')

    file_binary = fields.Binary(string='Material File (PDF / EPUB)', attachment=False)
    file_name = fields.Char(string='File Name')
    external_url = fields.Char(string='External Regulatory / Online Link', help='Official external reference source if hosted outside.')
    video_asset_id = fields.Many2one('lms.video.asset', string='Shared Internal Reference Video', domain="[('usage_scope', 'in', ('kms', 'both'))]")
    
    view_only = fields.Boolean(
        string='View-Only (Licensing Restricted)', 
        default=False, 
        help='If checked due to copyright or licensing, download is prohibited and material can only be read inside the in-app reader.'
    )

    abstract = fields.Text(string='Abstract / Summary', required=True)
    access_count = fields.Integer(string='Access / Read Count', default=0, readonly=True)

    @api.constrains('file_binary', 'external_url', 'video_asset_id')
    def _check_content_source(self):
        for rec in self:
            if not rec.file_binary and not rec.external_url and not rec.video_asset_id:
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

    def _compute_user_can_download(self):
        for rec in self:
            rec.user_can_download = bool(rec.file_binary and not rec.view_only)

    def _check_library_access(self, user=None, check_download=False):
        self.ensure_one()
        checking_su = self.env.su and (user is None)
        user = user or self.env.user
        if checking_su or user._is_superuser() or user.has_group('base.group_system'):
            if check_download and self.view_only:
                return False, _("This reference material is designated 'View-Only' due to content licensing.")
            return True, ''
        if self.company_id and user.company_ids and self.company_id not in user.company_ids:
            return False, _("Cross-organization access denied.")
        if check_download and self.view_only:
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

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('file_binary') and not vals.get('extracted_text'):
                vals['extracted_text'] = _extract_library_text(vals['file_binary'])
        records = super().create(vals_list)
        for rec in records:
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

    def write(self, vals):
        if vals.get('file_binary'):
            vals['extracted_text'] = _extract_library_text(vals['file_binary'])
        return super().write(vals)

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

        if self.video_asset_id and not self.file_binary:
            return {
                'type': 'ir.actions.act_url',
                'url': f'/kms_lms/video/open/{self.video_asset_id.id}?source=kms',
                'target': 'new',
            }

        if self.external_url and not self.file_binary:
            return {
                'type': 'ir.actions.act_url',
                'url': self.external_url,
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

        return {
            'type': 'ir.actions.act_url',
            'url': f'/kms/library/download/{self.id}',
            'target': 'self',
        }
