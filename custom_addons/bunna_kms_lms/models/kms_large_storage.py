# -*- coding: utf-8 -*-
import mimetypes
import os
import re
import struct
import time
import uuid

from odoo.tools.mimetypes import guess_mimetype

LARGE_SUBDIR = 'kms_lms_large'
TMP_SUBDIR = 'tmp'
MEDIA_SUBDIR = 'media'
LARGE_FILE_THRESHOLD_BYTES = 25 * 1024 * 1024  # 25 MB: above this, avoid inline PG db_datas / Base64 RAM copies


def extract_mp4_duration_seconds(raw_bytes):
    """Extract duration in whole seconds from an MP4 mvhd box in memory."""
    if not raw_bytes:
        return 0
    idx = raw_bytes.find(b'mvhd')
    if idx == -1 or idx + 24 > len(raw_bytes):
        return 0
    pos = idx + 4
    version = raw_bytes[pos]
    try:
        if version == 0 and pos + 20 <= len(raw_bytes):
            timescale, duration = struct.unpack('>II', raw_bytes[pos + 12:pos + 20])
            return max(1, int(round(duration / timescale))) if timescale else 0
        if version == 1 and pos + 32 <= len(raw_bytes):
            timescale, duration = struct.unpack('>IQ', raw_bytes[pos + 20:pos + 32])
            return max(1, int(round(duration / timescale))) if timescale else 0
    except Exception:
        return 0
    return 0


def extract_mp4_duration_from_path(filepath):
    """
    Seek-based MP4 mvhd duration parser that handles >4 GB MP4 files (64-bit box sizes)
    without loading the media payload into RAM.
    """
    if not filepath or not os.path.isfile(filepath):
        return 0
    try:
        file_size = os.path.getsize(filepath)
        offset = 0
        with open(filepath, 'rb') as fp:
            while offset + 8 <= file_size:
                fp.seek(offset)
                hdr = fp.read(8)
                if len(hdr) < 8:
                    break
                size32, box_type = struct.unpack('>I4s', hdr)
                header_len = 8
                if size32 == 1:
                    ext = fp.read(8)
                    if len(ext) < 8:
                        break
                    box_size = struct.unpack('>Q', ext)[0]
                    header_len = 16
                elif size32 == 0:
                    box_size = file_size - offset
                else:
                    box_size = size32
                if box_size < header_len:
                    break
                if box_type == b'moov':
                    read_len = min(box_size - header_len, 16 * 1024 * 1024)
                    moov_bytes = fp.read(read_len)
                    return extract_mp4_duration_seconds(moov_bytes)
                offset += box_size
    except Exception:
        return 0
    return 0


def sanitize_filename(filename):
    base = os.path.basename((filename or '').strip()) or 'upload.bin'
    safe = re.sub(r'[^A-Za-z0-9._-]+', '_', base).strip('._')
    return (safe or 'upload.bin')[:180]


def get_filestore_root(env):
    return os.path.realpath(env['ir.attachment'].sudo()._filestore())


def get_large_root(env):
    root = os.path.join(get_filestore_root(env), LARGE_SUBDIR)
    os.makedirs(root, exist_ok=True)
    return root


def get_tmp_root(env):
    tmp = os.path.join(get_large_root(env), TMP_SUBDIR)
    os.makedirs(tmp, exist_ok=True)
    return tmp


def allocate_media_path(env, filename):
    """Allocate a new unique relative path and absolute path under filestore/kms_lms_large/media/YYYYMM."""
    ym = time.strftime('%Y%m')
    media_dir = os.path.join(get_large_root(env), MEDIA_SUBDIR, ym)
    os.makedirs(media_dir, exist_ok=True)
    safe = sanitize_filename(filename)
    unique_name = f"{uuid.uuid4().hex}_{safe}"
    relpath = f"{LARGE_SUBDIR}/{MEDIA_SUBDIR}/{ym}/{unique_name}"
    full_path = os.path.join(media_dir, unique_name)
    return relpath, full_path


def resolve_large_path(env, relpath):
    """Safely resolve a stored relative path strictly inside <filestore>/kms_lms_large."""
    if not relpath or not isinstance(relpath, str):
        return None
    if relpath.startswith(('/', '\\')) or os.path.isabs(relpath) or ':' in relpath:
        return None
    norm = relpath.replace('\\', '/')
    parts = [p for p in norm.split('/') if p]
    if not parts or '..' in parts or parts[0] != LARGE_SUBDIR:
        return None
    large_root = os.path.realpath(get_large_root(env))
    filestore = get_filestore_root(env)
    candidate = os.path.realpath(os.path.join(filestore, *parts))
    if not candidate.startswith(large_root + os.sep):
        return None
    return candidate


def sniff_mimetype_from_path(filepath, filename=''):
    """Determine mimetype by reading only the initial 4 KB header bytes + filename fallback."""
    head = b''
    try:
        with open(filepath, 'rb') as fp:
            head = fp.read(4096)
    except OSError:
        pass
    mime = guess_mimetype(head, default='application/octet-stream')
    if mime in ('application/octet-stream', 'application/zip', 'text/plain', '') and filename:
        guessed, _enc = mimetypes.guess_type(filename)
        if guessed:
            mime = guessed
    return mime or 'application/octet-stream'


def cleanup_stale_tmp_files(env, max_age_seconds=86400):
    """Remove abandoned chunk upload temp files older than max_age_seconds."""
    try:
        tmp_dir = get_tmp_root(env)
        now = time.time()
        for entry in os.scandir(tmp_dir):
            if entry.is_file() and (now - entry.stat().st_mtime) > max_age_seconds:
                try:
                    os.unlink(entry.path)
                except OSError:
                    pass
    except Exception:
        pass
