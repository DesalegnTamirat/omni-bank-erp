# -*- coding: utf-8 -*-
import re
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError, AccessError
from odoo.tools import html2plaintext


class KmsExplicitConvertibleMixin(models.AbstractModel):
    """Shared behavior to convert tacit knowledge records into draft explicit KMS documents."""
    _name = 'kms.explicit.convertible.mixin'
    _description = 'Tacit Knowledge Explicit Document Conversion Mixin'

    promoted_document_id = fields.Many2one(
        'kms.document',
        string='Explicit Draft Document',
        readonly=True,
        copy=False,
    )

    def _check_explicit_conversion_access(self):
        """Verify whether the current user may convert this tacit record to a draft explicit document."""
        self.ensure_one()
        user = self.env.user
        if (
            self.env.su
            or user._is_superuser()
            or user.has_group('base.group_system')
            or user.has_group('bunna_kms_lms.group_kms_lms_manager')
            or user.has_group('bunna_kms_lms.group_kms_lms_kmlid')
            or user.has_group('bunna_kms_lms.group_kms_lms_content_owner')
            or user == self.sudo().create_uid
        ):
            return True
        if 'user_can_manage' in self._fields and self.user_can_manage:
            return True
        raise AccessError(_("You do not have permission to convert this tacit knowledge record to an Explicit Document."))

    def _prepare_explicit_conversion_defaults(self):
        """Return default wizard values extracted from the source tacit knowledge record."""
        self.ensure_one()
        return {
            'document_title': self.display_name or _('Explicit Knowledge Draft'),
            'department_id': self.department_id.id if 'department_id' in self._fields and self.department_id else False,
            'company_id': self.company_id.id if 'company_id' in self._fields and self.company_id else self.env.company.id,
            'summary': '',
            'attachment_file': False,
            'attachment_filename': False,
            'source_reference': f"{self._description or self._name}: {self.display_name}",
        }

    def _finalize_explicit_conversion(self, doc):
        """Link the newly created draft explicit document back onto the source tacit record."""
        self.ensure_one()
        self.sudo().write({'promoted_document_id': doc.id})
        if hasattr(self, 'message_post'):
            self.message_post(
                body=_("Converted to Explicit Draft Document %s in the Document Repository.") % doc.name
            )

    def action_open_convert_explicit_wizard(self):
        """Open the Change to Explicit wizard (or open the existing explicit draft document if already created)."""
        self.ensure_one()
        self._check_explicit_conversion_access()
        if self.promoted_document_id:
            return {
                'type': 'ir.actions.act_window',
                'res_model': 'kms.document',
                'res_id': self.promoted_document_id.id,
                'view_mode': 'form',
                'target': 'current',
            }

        defaults = self._prepare_explicit_conversion_defaults()
        company_id = defaults.get('company_id') or self.env.company.id
        default_cat = self.env['kms.document.category'].sudo().search([], limit=1)
        default_type = (
            self.env['kms.document.type'].sudo().search([('code', 'ilike', 'SOP')], limit=1)
            or self.env['kms.document.type'].sudo().search([], limit=1)
        )
        default_cls = (
            self.env['kms.document.security.level'].sudo().search([('code', 'ilike', 'INTERNAL')], limit=1)
            or self.env['kms.document.security.level'].sudo().search([], limit=1)
        )
        if not (default_cat and default_type and default_cls):
            raise ValidationError(_(
                "Please configure at least one Document Type, Category, and Security Classification "
                "before converting tacit knowledge to an Explicit Draft Document."
            ))

        dept_id = defaults.get('department_id')
        if not dept_id:
            emp = self.env['hr.employee'].sudo().search([('user_id', '=', self.env.user.id)], limit=1)
            dept = (
                (emp.department_id if emp else False)
                or self.env['hr.department'].sudo().search([('company_id', '=', company_id)], limit=1)
                or self.env['hr.department'].sudo().search([], limit=1)
            )
            dept_id = dept.id if dept else False

        wizard = self.env['kms.convert.explicit.wizard'].create({
            'res_model': self._name,
            'res_id': self.id,
            'source_reference': defaults.get('source_reference') or self.display_name,
            'company_id': company_id,
            'document_title': defaults.get('document_title') or self.display_name,
            'doc_type_id': default_type.id,
            'category_id': default_cat.id,
            'department_id': dept_id,
            'classification_id': default_cls.id,
            'summary': defaults.get('summary') or '',
            'attachment_file': defaults.get('attachment_file') or False,
            'attachment_filename': defaults.get('attachment_filename') or False,
        })
        return {
            'name': _('Change Tacit Knowledge to Explicit (Draft Document)'),
            'type': 'ir.actions.act_window',
            'res_model': 'kms.convert.explicit.wizard',
            'res_id': wizard.id,
            'view_mode': 'form',
            'target': 'new',
        }

    @staticmethod
    def _clean_html_text(value):
        """Convert HTML field content into clean plain text."""
        return html2plaintext(value or '').strip()


class KmsConvertExplicitWizard(models.TransientModel):
    """Wizard enabling users to capture summary and/or document attachment when turning tacit knowledge explicit."""
    _name = 'kms.convert.explicit.wizard'
    _description = 'Change Tacit Knowledge to Explicit Draft Document Wizard'

    res_model = fields.Char(string='Source Model', required=True, readonly=True)
    res_id = fields.Integer(string='Source Record ID', required=True, readonly=True)
    source_reference = fields.Char(string='Tacit Knowledge Source', readonly=True)
    company_id = fields.Many2one('res.company', string='Company', required=True, readonly=True, default=lambda self: self.env.company)

    document_title = fields.Char(string='Document Title', required=True)
    doc_type_id = fields.Many2one('kms.document.type', string='Document Type', required=True)
    category_id = fields.Many2one('kms.document.category', string='Category', required=True)
    department_id = fields.Many2one('hr.department', string='Owning Department', required=True)
    classification_id = fields.Many2one('kms.document.security.level', string='Security Classification', required=True)

    summary = fields.Text(
        string='Explicit Summary / Synthesis',
        help='Summarize the tacit knowledge takeaways to appear on the Draft Document. Either Summary or Attachment is required.',
    )
    attachment_file = fields.Binary(
        string='Attach Document (Optional)',
        attachment=False,
        help='Optional supporting file (PDF, DOCX, etc.) to appear on the Draft Document.',
    )
    attachment_filename = fields.Char(string='Attachment Filename')

    def action_confirm_convert(self):
        """Validate inputs, create the draft kms.document with summary and attachment, and link it back."""
        self.ensure_one()
        summary_text = (self.summary or '').strip()
        if not summary_text and not self.attachment_file:
            raise ValidationError(_(
                "Please add a summary or attach a document before converting to an Explicit Draft Document."
            ))

        if self.res_model not in self.env:
            raise ValidationError(_("Unsupported tacit knowledge source model: %s") % self.res_model)
        source = self.env[self.res_model].browse(self.res_id).exists()
        if not source:
            raise ValidationError(_("The source tacit knowledge record could not be found."))

        if hasattr(source, '_check_explicit_conversion_access'):
            source._check_explicit_conversion_access()

        if 'promoted_document_id' in source._fields and source.promoted_document_id:
            return {
                'type': 'ir.actions.act_window',
                'res_model': 'kms.document',
                'res_id': source.promoted_document_id.id,
                'view_mode': 'form',
                'target': 'current',
            }

        safe_title = re.sub(r'[^A-Za-z0-9._-]+', '_', (self.document_title or 'explicit_document').strip()) or 'explicit_document'
        filename = self.attachment_filename or (f"{safe_title}.bin" if self.attachment_file else False)
        final_summary = summary_text or _(
            "Explicit Draft Document converted from %s (Attached file: %s)."
        ) % (self.source_reference or self.document_title, filename or _('Attachment'))

        channel_map = {
            'kms.mentoring.assignment': 'mentoring',
            'kms.cop': 'cop',
            'kms.cop.thread': 'cop_thread',
            'kms.discussion.forum': 'forum',
            'kms.knowledge.capture': 'capture',
            'kms.lesson.learned': 'lessons',
            'kms.lessons.learned': 'lessons',
        }
        doc = self.env['kms.document'].sudo().create({
            'company_id': self.company_id.id,
            'name': self.document_title,
            'doc_type_id': self.doc_type_id.id,
            'category_id': self.category_id.id,
            'department_id': self.department_id.id,
            'classification_id': self.classification_id.id,
            'author_id': self.env.user.id,
            'state': 'draft',
            'summary': final_summary,
            'active_file': self.attachment_file or False,
            'active_file_name': filename or False,
            'tacit_source_channel': channel_map.get(source._name, 'direct'),
            'tacit_source_reference': self.source_reference or source.display_name,
        })

        if hasattr(source, '_finalize_explicit_conversion'):
            source._finalize_explicit_conversion(doc)
        else:
            source.sudo().write({'promoted_document_id': doc.id})

        self.env['kms.lms.audit.log'].sudo().log_event(
            action='create',
            subsystem='kms_tacit',
            res_model=source._name,
            res_id=source.id,
            document_name=doc.name,
            company_id=self.company_id.id,
            details=f"Converted tacit record ({source._name}, id={source.id}) into Draft Explicit Document (id={doc.id}).",
        )

        return {
            'type': 'ir.actions.act_window',
            'res_model': 'kms.document',
            'res_id': doc.id,
            'view_mode': 'form',
            'target': 'current',
        }
