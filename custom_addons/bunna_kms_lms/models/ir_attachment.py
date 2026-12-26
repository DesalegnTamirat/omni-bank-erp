# -*- coding: utf-8 -*-
import base64
import os

from odoo import models, fields, api, _
from odoo.exceptions import AccessError, UserError
from odoo.http import Stream
from odoo.tools import human_size

from .kms_large_storage import LARGE_FILE_THRESHOLD_BYTES, resolve_large_path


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
    Supports both inline PostgreSQL storage for small KMS attachments (<= 25 MB)
    and disk-backed chunked storage (kms_storage_relpath + 64-bit kms_file_size_bytes)
    for large files (> 2 GB / > 5 GB) without PostgreSQL integer overflow or 1 GB column limits.
    """
    _inherit = 'ir.attachment'

    kms_storage_relpath = fields.Char(string='KMS/LMS Large File Path', copy=False, readonly=True)
    kms_file_size_bytes = fields.Float(string='KMS/LMS File Size (Bytes)', digits=(16, 0), default=0.0, copy=False, readonly=True)

    def _kms_get_disk_path(self):
        self.ensure_one()
        att = self.sudo()
        if att.kms_storage_relpath:
            full = resolve_large_path(self.env, att.kms_storage_relpath)
            if full and os.path.isfile(full):
                return full
        if att.store_fname:
            full = att._full_path(att.store_fname)
            if full and os.path.isfile(full):
                return full
        return None

    def _kms_get_actual_size(self):
        self.ensure_one()
        att = self.sudo()
        if att.kms_file_size_bytes:
            return int(att.kms_file_size_bytes)
        if att.kms_storage_relpath:
            full = att._kms_get_disk_path()
            if full:
                return os.path.getsize(full)
        return int(att.file_size or 0)

    def _kms_has_content(self):
        self.ensure_one()
        att = self.sudo()
        if att.kms_storage_relpath and att._kms_get_disk_path():
            return True
        return bool(att.store_fname or att.db_datas or att.file_size)

    @api.depends('store_fname', 'db_datas', 'file_size', 'kms_storage_relpath', 'kms_file_size_bytes')
    @api.depends_context('bin_size')
    def _compute_datas(self):
        if self.env.context.get('bin_size'):
            large_atts = self.filtered(lambda a: a.kms_storage_relpath or a.kms_file_size_bytes)
            for att in large_atts:
                att.datas = human_size(att._kms_get_actual_size())
            other_atts = self - large_atts
            if other_atts:
                super(IrAttachmentKms, other_atts)._compute_datas()
            return
        large_atts = self.filtered(lambda a: a.kms_storage_relpath and a._kms_get_actual_size() > LARGE_FILE_THRESHOLD_BYTES)
        for att in large_atts:
            att.datas = False
        other_atts = self - large_atts
        if other_atts:
            super(IrAttachmentKms, other_atts)._compute_datas()

    @api.model
    def _get_datas_related_values(self, data, mimetype):
        values = super()._get_datas_related_values(data, mimetype)
        res_model = self.env.context.get('default_res_model') or self.env.context.get('res_model')
        if res_model and res_model.startswith('kms.') and data and len(data) <= LARGE_FILE_THRESHOLD_BYTES:
            # Keep inline PG persistence only for small KMS files (<= 25 MB); larger files stay on disk.
            values['db_datas'] = data
        return values

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('kms_storage_relpath'):
                vals.setdefault('db_datas', False)
                continue
            res_model = vals.get('res_model') or self.env.context.get('default_res_model')
            if res_model and str(res_model).startswith('kms.'):
                if 'raw' in vals and vals['raw']:
                    if len(vals['raw']) <= LARGE_FILE_THRESHOLD_BYTES:
                        vals['db_datas'] = vals['raw']
                elif 'datas' in vals and vals['datas']:
                    try:
                        decoded = base64.b64decode(vals['datas'])
                        if len(decoded) <= LARGE_FILE_THRESHOLD_BYTES:
                            vals['db_datas'] = decoded
                    except Exception:
                        pass
        return super().create(vals_list)

    def write(self, vals):
        for rec in self:
            if vals.get('kms_storage_relpath') or rec.kms_storage_relpath:
                continue
            res_model = vals.get('res_model') or rec.res_model
            if res_model and str(res_model).startswith('kms.'):
                if 'raw' in vals and vals['raw']:
                    if len(vals['raw']) <= LARGE_FILE_THRESHOLD_BYTES:
                        vals['db_datas'] = vals['raw']
                elif 'datas' in vals and vals['datas']:
                    try:
                        decoded = base64.b64decode(vals['datas'])
                        if len(decoded) <= LARGE_FILE_THRESHOLD_BYTES:
                            vals['db_datas'] = decoded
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

    def unlink(self):
        paths_to_remove = []
        for att in self.sudo():
            if att.kms_storage_relpath:
                full = att._kms_get_disk_path()
                if full:
                    paths_to_remove.append((att.id, att.kms_storage_relpath, full))
        res = super().unlink()
        for _att_id, relpath, full in paths_to_remove:
            still_used = self.sudo().search_count([('kms_storage_relpath', '=', relpath)])
            if not still_used and os.path.isfile(full):
                try:
                    os.unlink(full)
                except OSError:
                    pass
        return res


class IrBinaryKms(models.AbstractModel):
    _inherit = 'ir.binary'

    def _record_to_stream(self, record, field_name):
        """Block /web/content streaming on View-Only KMS files and stream large disk files without loading RAM."""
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
        if record and record._name == 'ir.attachment' and field_name in ('raw', 'datas', 'db_datas'):
            att_sudo = record.sudo()
            if att_sudo.kms_storage_relpath:
                disk_path = att_sudo._kms_get_disk_path()
                if disk_path and os.path.isfile(disk_path):
                    stat = os.stat(disk_path)
                    return Stream(
                        type='path',
                        path=disk_path,
                        mimetype=att_sudo.mimetype or 'application/octet-stream',
                        download_name=att_sudo.name or os.path.basename(disk_path),
                        etag=f'{int(stat.st_mtime)}-{stat.st_size}',
                        last_modified=stat.st_mtime,
                        size=stat.st_size,
                        public=bool(att_sudo.public),
                    )
        return super()._record_to_stream(record, field_name)
