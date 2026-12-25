# -*- coding: utf-8 -*-
from odoo import api, fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    dms_max_file_size_mb = fields.Integer(
        string='Maximum File Size (MB)',
        config_parameter='documents_lite.max_file_size_mb',
        default=25,
        help="Maximum allowed file size in megabytes for uploaded documents (e.g. 25 MB).",
    )
    dms_allowed_extensions = fields.Char(
        string='Allowed File Extensions',
        config_parameter='documents_lite.allowed_extensions',
        default='pdf, png, jpg, jpeg, gif, webp, bmp, doc, docx, xls, xlsx, ppt, pptx, odt, ods, odp, rtf, txt, csv',
        help="Comma-separated list of allowed file extensions (e.g. pdf, docx, xlsx, png, jpg). Leave empty to use system defaults.",
    )
    dms_max_files_per_folder = fields.Integer(
        string='Maximum Files Per Folder',
        config_parameter='documents_lite.max_files_per_folder',
        default=500,
        help="Maximum number of active documents allowed in a single folder (set to 0 for unlimited).",
    )
    dms_storage_optimization = fields.Boolean(
        string='Filestore Storage Optimization',
        config_parameter='documents_lite.storage_optimization',
        default=True,
        help="Store binary files in Odoo filestore with SHA-256 checksum deduplication rather than bloating the PostgreSQL database table.",
    )
    dms_enable_universal_preview = fields.Boolean(
        string='Enable Universal Document Preview',
        config_parameter='documents_lite.enable_universal_preview',
        default=True,
        help="Enable inline document preview buttons across all Odoo modules (binary and multi-attachment fields) using the built-in viewer.",
    )

    @api.model
    def get_values(self):
        res = super().get_values()
        settings = self.env['dms.config.settings'].get_settings()
        res.update(
            dms_max_file_size_mb=settings.max_file_size_mb,
            dms_allowed_extensions=settings.allowed_extensions,
            dms_max_files_per_folder=settings.max_files_per_folder,
            dms_enable_universal_preview=settings.enable_universal_preview,
        )
        return res

    def set_values(self):
        super().set_values()
        settings = self.env['dms.config.settings'].get_settings()
        for rec in self[-1:]:
            vals = {}
            if rec.dms_max_file_size_mb:
                vals['max_file_size_mb'] = rec.dms_max_file_size_mb
            if rec.dms_allowed_extensions is not False:
                vals['allowed_extensions'] = rec.dms_allowed_extensions
            if rec.dms_max_files_per_folder >= 0:
                vals['max_files_per_folder'] = rec.dms_max_files_per_folder
            vals['enable_universal_preview'] = bool(rec.dms_enable_universal_preview)
            if vals:
                settings.sudo().write(vals)
