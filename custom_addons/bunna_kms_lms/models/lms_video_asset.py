# -*- coding: utf-8 -*-
import base64
import os
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError

from .kms_large_storage import (
    extract_mp4_duration_from_path,
    extract_mp4_duration_seconds as _extract_mp4_duration_seconds,
    resolve_large_path,
)


class LmsVideoAsset(models.Model):
    """
    FR-LMS-004, FR-LMS-005, FR-LMS-006: Internal Secure Video Hosting
    Zero external video platform dependency (No YouTube/Vimeo).
    Supports both legacy inline binaries and >5 GB disk-backed chunked video uploads.
    """
    _name = 'lms.video.asset'
    _description = 'Internal Secure Video Asset'
    _order = 'name'

    company_id = fields.Many2one('res.company', string='Organization / Company', default=lambda self: self.env.company, required=True, index=True)
    name = fields.Char(string='Video Title', required=True)
    asset_code = fields.Char(string='Asset Code', copy=False, default=lambda self: _('New'))

    # Small legacy inline binary OR disk-backed large video path inside Odoo filestore
    video_file = fields.Binary(string='Primary Video File (MP4/WebM)', attachment=False, required=False)
    video_filename = fields.Char(string='Original Filename')
    storage_relpath = fields.Char(string='Disk Storage Path', copy=False)
    file_size_bytes = fields.Float(string='File Size (Bytes)', digits=(16, 0), default=0.0, copy=False)
    mimetype = fields.Char(string='MIME Type', default='video/mp4')
    file_size_mb = fields.Float(string='File Size (MB)', compute='_compute_file_size', store=True)

    duration_seconds = fields.Integer(string='Duration (Seconds)', default=300, required=True)
    duration_display = fields.Char(string='Duration (MM:SS)', compute='_compute_duration_display')

    resolution = fields.Selection([
        ('1080p', '1080p Full HD'),
        ('720p', '720p HD (Recommended)'),
        ('480p', '480p Standard'),
        ('360p', '360p Low-Bandwidth Branch')
    ], string='Native Resolution', default='720p', required=True)

    rendition_ids = fields.One2many('lms.video.rendition', 'video_asset_id', string='Adaptive Bitrate Renditions')
    usage_scope = fields.Selection([
        ('both', 'Shared (Both KMS & LMS)'),
        ('kms', 'KMS Only (Repository / Digital Library)'),
        ('lms', 'LMS Only (Course Player)'),
    ], string='Repository Routing Scope', default='both', required=True)
    stream_endpoint = fields.Char(string='Secure Stream Endpoint', compute='_compute_stream_endpoint')
    kms_viewer_link = fields.Char(string='Unified Video Link', compute='_compute_stream_endpoint')
    watermark_required = fields.Boolean(string='Apply Dynamic Watermark Overlay', default=True)

    @api.constrains('video_filename')
    def _check_internal_hosting_only(self):
        """Enforce Section 6 non-configurable rule: no external YouTube/Vimeo embeds."""
        for rec in self:
            fname = (rec.video_filename or '').lower()
            if any(ext in fname for ext in ('youtube.com', 'youtu.be', 'vimeo.com', 'http://', 'https://')):
                raise ValidationError(_("Policy Violation: External video URLs (YouTube/Vimeo/etc.) are strictly prohibited. Upload internal video binaries only."))

    @api.constrains('video_file', 'storage_relpath')
    def _check_video_source_present(self):
        for rec in self:
            if not rec.video_file and not rec.storage_relpath:
                raise ValidationError(_("Please upload a video file before saving the video asset."))

    @api.depends('video_file', 'storage_relpath', 'file_size_bytes')
    def _compute_file_size(self):
        for rec in self:
            if rec.file_size_bytes:
                rec.file_size_mb = rec.file_size_bytes / (1024.0 * 1024.0)
            elif rec.storage_relpath:
                full = resolve_large_path(self.env, rec.storage_relpath)
                if full and os.path.isfile(full):
                    rec.file_size_mb = os.path.getsize(full) / (1024.0 * 1024.0)
                else:
                    rec.file_size_mb = 0.0
            elif rec.video_file:
                try:
                    decoded = base64.b64decode(rec.video_file)
                    rec.file_size_mb = len(decoded) / (1024.0 * 1024.0)
                except Exception:
                    rec.file_size_mb = 0.0
            else:
                rec.file_size_mb = 0.0

    @api.depends('duration_seconds')
    def _compute_duration_display(self):
        for rec in self:
            mins = (rec.duration_seconds or 0) // 60
            secs = (rec.duration_seconds or 0) % 60
            rec.duration_display = f"{mins:02d}:{secs:02d}"

    def _compute_stream_endpoint(self):
        for rec in self:
            rec.stream_endpoint = f"/lms/video/stream/{rec.id}"
            rec.kms_viewer_link = f"/kms_lms/video/open/{rec.id}"

    def _has_video_content(self):
        self.ensure_one()
        if self.storage_relpath:
            full = resolve_large_path(self.env, self.storage_relpath)
            if full and os.path.isfile(full):
                return True
        return bool(self.video_file)

    def get_stream_source(self, quality=None):
        """Return disk path (preferred for large videos) or legacy base64 binary for streaming/download."""
        self.ensure_one()
        if quality and quality != self.resolution:
            rendition = self.rendition_ids.filtered(
                lambda r: r.resolution == quality and (r.storage_relpath or r.video_file)
            )[:1]
            if rendition:
                disk_path = resolve_large_path(self.env, rendition.storage_relpath) if rendition.storage_relpath else None
                if disk_path and os.path.isfile(disk_path):
                    return {
                        'disk_path': disk_path,
                        'binary': None,
                        'filename': rendition.video_filename or self.video_filename,
                        'mimetype': rendition.mimetype or self.mimetype or 'video/mp4',
                    }
                if rendition.video_file:
                    return {
                        'disk_path': None,
                        'binary': rendition.video_file,
                        'filename': rendition.video_filename or self.video_filename,
                        'mimetype': rendition.mimetype or self.mimetype or 'video/mp4',
                    }
        if self.storage_relpath:
            disk_path = resolve_large_path(self.env, self.storage_relpath)
            if disk_path and os.path.isfile(disk_path):
                return {
                    'disk_path': disk_path,
                    'binary': None,
                    'filename': self.video_filename,
                    'mimetype': self.mimetype or 'video/mp4',
                }
        return {
            'disk_path': None,
            'binary': self.video_file,
            'filename': self.video_filename,
            'mimetype': self.mimetype or 'video/mp4',
        }

    def action_kms_preview_video(self):
        """Open video preview in the secure viewer, enforcing parent Document/Library ACLs when invoked from one."""
        self.ensure_one()
        doc_id = self.env.context.get('kms_document_id')
        lib_id = self.env.context.get('kms_library_id')
        if doc_id:
            return {
                'type': 'ir.actions.act_url',
                'url': f'/kms/document/view/{int(doc_id)}?video_id={self.id}',
                'target': 'new',
            }
        if lib_id:
            return {
                'type': 'ir.actions.act_url',
                'url': f'/kms/library/view/{int(lib_id)}?video_id={self.id}',
                'target': 'new',
            }
        return {
            'type': 'ir.actions.act_url',
            'url': f'/kms_lms/video/open/{self.id}?source=kms',
            'target': 'new',
        }

    def action_kms_download_video(self):
        """Download video through the parent Document/Library permission-checked endpoint."""
        self.ensure_one()
        doc_id = self.env.context.get('kms_document_id')
        lib_id = self.env.context.get('kms_library_id')
        if doc_id:
            return {
                'type': 'ir.actions.act_url',
                'url': f'/kms/document/video/download/{int(doc_id)}/{self.id}',
                'target': 'self',
            }
        if lib_id:
            return {
                'type': 'ir.actions.act_url',
                'url': f'/kms/library/video/download/{int(lib_id)}/{self.id}',
                'target': 'self',
            }
        return {
            'type': 'ir.actions.act_url',
            'url': f'/lms/video/stream/{self.id}',
            'target': 'self',
        }

    def _effective_duration_seconds(self):
        """Return actual media duration in seconds, extracting & persisting MP4 metadata if still at default 300s."""
        self.ensure_one()
        dur = self.duration_seconds or 0
        if dur == 300 or dur <= 0:
            if self.storage_relpath:
                full = resolve_large_path(self.env, self.storage_relpath)
                if full:
                    parsed = extract_mp4_duration_from_path(full)
                    if parsed > 0 and parsed != dur:
                        self.sudo().write({'duration_seconds': parsed})
                        return parsed
            elif self.video_file:
                try:
                    parsed = _extract_mp4_duration_seconds(base64.b64decode(self.video_file))
                    if parsed > 0 and parsed != dur:
                        self.sudo().write({'duration_seconds': parsed})
                        return parsed
                except Exception:
                    pass
        return dur

    def get_stream_binary(self, quality=None):
        """Return matching adaptive-bitrate rendition binary or fallback to primary video_file."""
        self.ensure_one()
        if quality and quality != self.resolution:
            rendition = self.rendition_ids.filtered(lambda r: r.resolution == quality and r.video_file)[:1]
            if rendition:
                return rendition.video_file, rendition.video_filename or self.video_filename
        return self.video_file, self.video_filename

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('asset_code', _('New')) == _('New'):
                vals['asset_code'] = self.env['ir.sequence'].next_by_code('lms.video.sequence') or 'VID-001'
            if vals.get('storage_relpath'):
                full = resolve_large_path(self.env, vals['storage_relpath'])
                if full and os.path.isfile(full):
                    if not vals.get('file_size_bytes'):
                        vals['file_size_bytes'] = float(os.path.getsize(full))
                    if vals.get('duration_seconds', 300) in (300, 0, False):
                        parsed = extract_mp4_duration_from_path(full)
                        if parsed > 0:
                            vals['duration_seconds'] = parsed
                    vals.setdefault('video_file', False)
            elif vals.get('video_file') and vals.get('duration_seconds', 300) in (300, 0, False):
                try:
                    raw_b = vals['video_file'].encode() if isinstance(vals['video_file'], str) else vals['video_file']
                    parsed = _extract_mp4_duration_seconds(base64.b64decode(raw_b))
                    if parsed > 0:
                        vals['duration_seconds'] = parsed
                except Exception:
                    pass
        return super().create(vals_list)

    def write(self, vals):
        if vals.get('storage_relpath'):
            full = resolve_large_path(self.env, vals['storage_relpath'])
            if full and os.path.isfile(full):
                vals = dict(vals, video_file=False)
                if not vals.get('file_size_bytes'):
                    vals['file_size_bytes'] = float(os.path.getsize(full))
                if 'duration_seconds' not in vals:
                    parsed = extract_mp4_duration_from_path(full)
                    if parsed > 0:
                        vals['duration_seconds'] = parsed
        elif vals.get('video_file'):
            vals = dict(vals, storage_relpath=False, file_size_bytes=0.0)
            if 'duration_seconds' not in vals:
                try:
                    raw_b = vals['video_file'].encode() if isinstance(vals['video_file'], str) else vals['video_file']
                    parsed = _extract_mp4_duration_seconds(base64.b64decode(raw_b))
                    if parsed > 0:
                        vals['duration_seconds'] = parsed
                except Exception:
                    pass
        return super().write(vals)

    def unlink(self):
        relpaths = [r.storage_relpath for r in self.sudo() if r.storage_relpath]
        res = super().unlink()
        for rel in relpaths:
            if not self.sudo().search_count([('storage_relpath', '=', rel)]):
                full = resolve_large_path(self.env, rel)
                if full and os.path.isfile(full):
                    try:
                        os.unlink(full)
                    except OSError:
                        pass
        return res


class LmsVideoRendition(models.Model):
    """
    FR-LMS-005: Adaptive bitrate quality renditions for branch / mobile bandwidth optimization.
    """
    _name = 'lms.video.rendition'
    _description = 'LMS Adaptive Bitrate Video Rendition'
    _order = 'bitrate_kbps desc, id'

    video_asset_id = fields.Many2one('lms.video.asset', string='Video Asset', required=True, ondelete='cascade')
    resolution = fields.Selection([
        ('1080p', '1080p Full HD'),
        ('720p', '720p HD'),
        ('480p', '480p Standard'),
        ('360p', '360p Low-Bandwidth'),
    ], string='Quality Profile', required=True)
    bitrate_kbps = fields.Integer(string='Target Bitrate (kbps)', default=1200)
    video_file = fields.Binary(string='Rendition File', attachment=False, required=False)
    video_filename = fields.Char(string='Filename')
    storage_relpath = fields.Char(string='Disk Storage Path', copy=False)
    file_size_bytes = fields.Float(string='File Size (Bytes)', digits=(16, 0), default=0.0, copy=False)
    mimetype = fields.Char(string='MIME Type', default='video/mp4')
    file_size_mb = fields.Float(string='File Size (MB)', compute='_compute_file_size_mb')

    @api.constrains('video_file', 'storage_relpath')
    def _check_rendition_source(self):
        for rec in self:
            if not rec.video_file and not rec.storage_relpath:
                raise ValidationError(_("Please upload a rendition video file before saving."))

    @api.depends('video_file', 'storage_relpath', 'file_size_bytes')
    def _compute_file_size_mb(self):
        for rec in self:
            if rec.file_size_bytes:
                rec.file_size_mb = rec.file_size_bytes / (1024.0 * 1024.0)
            elif rec.storage_relpath:
                full = resolve_large_path(self.env, rec.storage_relpath)
                if full and os.path.isfile(full):
                    rec.file_size_mb = os.path.getsize(full) / (1024.0 * 1024.0)
                else:
                    rec.file_size_mb = 0.0
            elif rec.video_file:
                try:
                    rec.file_size_mb = len(base64.b64decode(rec.video_file)) / (1024.0 * 1024.0)
                except Exception:
                    rec.file_size_mb = 0.0
            else:
                rec.file_size_mb = 0.0

    def unlink(self):
        relpaths = [r.storage_relpath for r in self.sudo() if r.storage_relpath]
        res = super().unlink()
        for rel in relpaths:
            if not self.sudo().search_count([('storage_relpath', '=', rel)]):
                full = resolve_large_path(self.env, rel)
                if full and os.path.isfile(full):
                    try:
                        os.unlink(full)
                    except OSError:
                        pass
        return res


class LmsVideoWatchProgress(models.Model):
    """Per-user persistent video watch position & max-watched watermark across KMS/LMS video players."""
    _name = 'lms.video.watch.progress'
    _description = 'Per-User Video Watch Progress'
    _rec_name = 'video_asset_id'

    company_id = fields.Many2one('res.company', string='Organization / Company', default=lambda self: self.env.company, index=True)
    video_asset_id = fields.Many2one('lms.video.asset', string='Video Asset', required=True, ondelete='cascade', index=True)
    user_id = fields.Many2one('res.users', string='User', required=True, ondelete='cascade', index=True)
    last_seconds = fields.Float(string='Last Resume Position (Sec)', default=0.0)
    max_watched_seconds = fields.Float(string='Max Watched Position (Sec)', default=0.0)

    _video_user_uniq = models.Constraint(
        'unique(video_asset_id, user_id)',
        'Only one progress record per user and video is allowed.',
    )

    @api.model
    def get_user_progress(self, video_id, user_id):
        rec = self.sudo().search([
            ('video_asset_id', '=', int(video_id)),
            ('user_id', '=', int(user_id)),
        ], limit=1)
        if not rec:
            return {'last_seconds': 0.0, 'max_watched_seconds': 0.0}
        return {
            'last_seconds': float(rec.last_seconds or 0.0),
            'max_watched_seconds': float(rec.max_watched_seconds or 0.0),
        }

    @api.model
    def record_progress(self, video_id, user_id, current_seconds, anti_skip=True):
        asset = self.env['lms.video.asset'].sudo().browse(int(video_id))
        if not asset.exists():
            return {'ok': False, 'error': 'Video not found.'}
        sec = max(0.0, float(current_seconds or 0.0))
        rec = self.sudo().search([
            ('video_asset_id', '=', asset.id),
            ('user_id', '=', int(user_id)),
        ], limit=1)
        if not rec:
            rec = self.sudo().create({
                'company_id': (asset.company_id or self.env.company).id,
                'video_asset_id': asset.id,
                'user_id': int(user_id),
                'last_seconds': 0.0,
                'max_watched_seconds': 0.0,
            })
        cur_max = float(rec.max_watched_seconds or 0.0)
        if anti_skip and sec > cur_max + 12.0:
            return {
                'ok': False,
                'blocked_skip': True,
                'last_seconds': float(rec.last_seconds or 0.0),
                'max_watched_seconds': cur_max,
            }
        new_max = max(cur_max, sec)
        rec.sudo().write({
            'last_seconds': sec,
            'max_watched_seconds': new_max,
        })
        return {
            'ok': True,
            'last_seconds': sec,
            'max_watched_seconds': new_max,
        }
