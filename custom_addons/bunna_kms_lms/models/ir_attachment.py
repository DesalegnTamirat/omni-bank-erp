# -*- coding: utf-8 -*-
from odoo import models, api, _
from odoo.exceptions import AccessError
import base64


def _assert_kms_download_allowed(env, res_model, res_id, allow_draft_author=False):
    """Enforce KMS View-Only & download RBAC uniformly across ORM reads and HTTP binary streams."""
    if env.su or not res_id or res_model not in ('kms.document', 'kms.document.version', 'kms.digital.library'):
        return
    if res_model == 'kms.document':
        doc = env['kms.document'].sudo().browse(res_id)
        if not doc.exists():
            return
        if allow_draft_author and doc.state == 'draft' and env.user == doc.author_id:
            return
        allowed, reason = doc._check_document_access(user=env.user, check_download=True)
        if not allowed:
            env['kms.lms.audit.log'].log_event(
                action='denied', subsystem='kms_doc', res_model='kms.document',
                res_id=doc.id, document_name=doc.name, company_id=doc.company_id.id,
                details=f"Direct binary download blocked: {reason}",
            )
            raise AccessError(reason)
    elif res_model == 'kms.document.version':
        ver = env['kms.document.version'].sudo().browse(res_id)
        if not ver.exists() or not ver.document_id:
            return
        allowed, reason = ver.document_id._check_document_access(user=env.user, check_download=True)
        if not allowed:
            env['kms.lms.audit.log'].log_event(
                action='denied', subsystem='kms_doc', res_model='kms.document',
                res_id=ver.document_id.id, document_name=ver.document_id.name,
                version_label=ver.version_number, company_id=ver.document_id.company_id.id,
                details=f"Direct version binary download blocked: {reason}",
            )
            raise AccessError(reason)
    elif res_model == 'kms.digital.library':
        lib = env['kms.digital.library'].sudo().browse(res_id)
        if not lib.exists():
            return
        allowed, reason = lib._check_library_access(user=env.user, check_download=True)
        if not allowed:
            env['kms.lms.audit.log'].log_event(
                action='denied', subsystem='kms_library', res_model='kms.digital.library',
                res_id=lib.id, document_name=lib.title, company_id=lib.company_id.id,
                details=f"Direct library binary download blocked: {reason}",
            )
            raise AccessError(reason)


class IrAttachmentKms(models.Model):
    """
    Ensures that every attachment linked to KMS models (kms.*) stores
    its binary data directly in the database (db_datas) as base64,
    guaranteeing reliable database-level persistence and direct access.
    """
    _inherit = 'ir.attachment'

    @api.model
    def _get_datas_related_values(self, data, mimetype):
        values = super()._get_datas_related_values(data, mimetype)
        res_model = self.env.context.get('default_res_model') or self.env.context.get('res_model')
        if res_model and res_model.startswith('kms.'):
            # Guarantee base64 data persists directly in the PostgreSQL database column
            values['db_datas'] = data
        return values

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            res_model = vals.get('res_model') or self.env.context.get('default_res_model')
            if res_model and str(res_model).startswith('kms.'):
                if 'raw' in vals and vals['raw']:
                    vals['db_datas'] = vals['raw']
                elif 'datas' in vals and vals['datas']:
                    try:
                        vals['db_datas'] = base64.b64decode(vals['datas'])
                    except Exception:
                        pass
        return super().create(vals_list)

    def write(self, vals):
        for rec in self:
            res_model = vals.get('res_model') or rec.res_model
            if res_model and str(res_model).startswith('kms.'):
                if 'raw' in vals and vals['raw']:
                    vals['db_datas'] = vals['raw']
                elif 'datas' in vals and vals['datas']:
                    try:
                        vals['db_datas'] = base64.b64decode(vals['datas'])
                    except Exception:
                        pass
        return super().write(vals)

    def read(self, fields=None, load='_classic_read'):
        """Prevent direct attachment download when KMS parent record prohibits download."""
        sensitive = {'datas', 'raw', 'db_datas'}
        if (fields is None or sensitive.intersection(fields)) and not self.env.su and not self.env.context.get('bin_size'):
            for att in self.sudo():
                if att.res_model in ('kms.document', 'kms.document.version', 'kms.digital.library') and att.res_id:
                    _assert_kms_download_allowed(self.env, att.res_model, att.res_id, allow_draft_author=True)
        return super().read(fields=fields, load=load)


class IrBinaryKms(models.AbstractModel):
    _inherit = 'ir.binary'

    def _record_to_stream(self, record, field_name):
        """Block /web/content, /web/image, and /mail/attachment/zip streaming on View-Only/restricted KMS files."""
        if not self.env.su and record:
            if record._name == 'kms.document' and field_name == 'active_file':
                _assert_kms_download_allowed(self.env, 'kms.document', record.id, allow_draft_author=True)
            elif record._name == 'kms.document.version' and field_name == 'file_binary':
                _assert_kms_download_allowed(self.env, 'kms.document.version', record.id, allow_draft_author=False)
            elif record._name == 'kms.digital.library' and field_name == 'file_binary':
                _assert_kms_download_allowed(self.env, 'kms.digital.library', record.id, allow_draft_author=False)
            elif record._name == 'ir.attachment' and field_name in ('raw', 'datas', 'db_datas'):
                att_sudo = record.sudo()
                if att_sudo.res_model in ('kms.document', 'kms.document.version', 'kms.digital.library') and att_sudo.res_id:
                    _assert_kms_download_allowed(self.env, att_sudo.res_model, att_sudo.res_id, allow_draft_author=True)
        return super()._record_to_stream(record, field_name)
