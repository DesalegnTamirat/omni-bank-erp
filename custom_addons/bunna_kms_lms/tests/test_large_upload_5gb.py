# -*- coding: utf-8 -*-
import json
import os
import struct

from odoo.tests.common import HttpCase, tagged

from ..models.kms_large_storage import (
    allocate_media_path,
    extract_mp4_duration_from_path,
    resolve_large_path,
)


def _build_minimal_mp4_moov(duration_sec=125, timescale=1000):
    """Build a minimal valid MP4 moov/mvhd box."""
    mvhd_body = struct.pack('>B3sIIII', 0, b'\x00\x00\x00', 0, 0, timescale, duration_sec * timescale)
    mvhd_body += b'\x00' * (96 - len(mvhd_body))
    mvhd_box = struct.pack('>I4s', 8 + len(mvhd_body), b'mvhd') + mvhd_body
    moov_box = struct.pack('>I4s', 8 + len(mvhd_box), b'moov') + mvhd_box
    return moov_box


@tagged('post_install', '-at_install')
class TestKmsLmsLargeUpload5GB(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.sudo().write({'kms_max_upload_size_mb': 10240})

    def test_01_config_default_and_path_traversal_guard(self):
        cfg = self.env['kms.lms.config'].sudo().search([('company_id', '=', self.company.id)], limit=1)
        if cfg:
            self.assertGreaterEqual(cfg.kms_max_upload_size_mb, 10240)
        self.assertIsNone(resolve_large_path(self.env, '../../etc/passwd'))
        self.assertIsNone(resolve_large_path(self.env, '/etc/passwd'))

    def test_02_chunked_http_upload_video_and_document(self):
        self.authenticate('admin', 'admin')
        # 1. Test chunked upload for lms.video.asset
        ftyp = struct.pack('>I4s', 24, b'ftyp') + b'isom' + b'\x00\x00\x02\x00' + b'isommp41'
        moov = _build_minimal_mp4_moov(duration_sec=95)
        mdat_payload = b'V' * (200 * 1024)  # 200 KB split across 3 chunks
        mdat = struct.pack('>I4s', 8 + len(mdat_payload), b'mdat') + mdat_payload
        video_bytes = ftyp + moov + mdat

        init_resp = self.url_open(
            '/kms_lms/upload/init',
            data=json.dumps({
                'jsonrpc': '2.0',
                'method': 'call',
                'params': {
                    'filename': 'training_5gb_demo.mp4',
                    'file_size': len(video_bytes),
                    'target_model': 'lms.video.asset',
                    'mimetype': 'video/mp4',
                },
            }),
            headers={'Content-Type': 'application/json'},
        )
        self.assertEqual(init_resp.status_code, 200)
        init_data = init_resp.json().get('result', {})
        self.assertTrue(init_data.get('ok'), init_data)
        upload_id = init_data['upload_id']

        csrf_resp = self.url_open('/web')
        # Fetch csrf token via session or page
        import re
        m = re.search(r'csrf_token:\s*"([^"]+)"', csrf_resp.text)
        self.assertTrue(m, 'Could not find csrf_token in /web response')
        csrf_token = m.group(1)

        chunk_len = 80 * 1024
        offset = 0
        while offset < len(video_bytes):
            part = video_bytes[offset:offset + chunk_len]
            chunk_resp = self.url_open(
                '/kms_lms/upload/chunk',
                data={'upload_id': upload_id, 'offset': str(offset), 'csrf_token': csrf_token},
                files={'chunk': ('training_5gb_demo.mp4', part, 'video/mp4')},
            )
            self.assertEqual(chunk_resp.status_code, 200)
            self.assertTrue(chunk_resp.json().get('ok'), chunk_resp.text)
            offset += len(part)

        done_resp = self.url_open(
            '/kms_lms/upload/complete',
            data=json.dumps({
                'jsonrpc': '2.0',
                'method': 'call',
                'params': {'upload_id': upload_id},
            }),
            headers={'Content-Type': 'application/json'},
        )
        done_data = done_resp.json().get('result', {})
        self.assertTrue(done_data.get('ok'), done_data)
        self.assertEqual(done_data['duration_seconds'], 95)
        self.assertEqual(done_data['file_size_bytes'], len(video_bytes))

        asset = self.env['lms.video.asset'].create({
            'name': 'Chunked Test Video',
            'storage_relpath': done_data['storage_relpath'],
            'video_filename': done_data['filename'],
            'file_size_bytes': done_data['file_size_bytes'],
            'mimetype': done_data['mimetype'],
        })
        self.assertEqual(asset.duration_seconds, 95)
        self.assertFalse(asset.video_file)

        # Range request on uploaded video
        range_resp = self.url_open(
            f'/lms/video/stream/{asset.id}',
            headers={'Range': f'bytes=0-{len(video_bytes) - 1}'},
        )
        self.assertEqual(range_resp.status_code, 206)
        self.assertEqual(range_resp.content, video_bytes)

        # Clean up disk file via unlink
        disk_path = resolve_large_path(self.env, asset.storage_relpath)
        self.assertTrue(os.path.isfile(disk_path))
        asset.unlink()
        self.assertFalse(os.path.isfile(disk_path))

    def test_03_over_5gb_sparse_mp4_streaming_and_attachment_64bit(self):
        self.authenticate('admin', 'admin')
        # 1. Verify init accepts 5.5 GB and rejects 12 GB (>10 GB cap)
        five_half_gb = 5905580032  # 5.5 GiB
        twelve_gb = 12 * 1024 * 1024 * 1024
        ok_init = self.url_open(
            '/kms_lms/upload/init',
            data=json.dumps({
                'jsonrpc': '2.0',
                'method': 'call',
                'params': {
                    'filename': 'huge_course_5_5gb.mp4',
                    'file_size': five_half_gb,
                    'target_model': 'lms.video.asset',
                    'mimetype': 'video/mp4',
                },
            }),
            headers={'Content-Type': 'application/json'},
        ).json().get('result', {})
        if ok_init.get('ok'):
            # Abort test session immediately
            self.url_open(
                '/kms_lms/upload/abort',
                data=json.dumps({'jsonrpc': '2.0', 'method': 'call', 'params': {'upload_id': ok_init['upload_id']}}),
                headers={'Content-Type': 'application/json'},
            )
        else:
            # Only acceptable failure is CI/local disk having < 5.6 GB free space
            self.assertIn('disk space', ok_init.get('error', '').lower())

        over_init = self.url_open(
            '/kms_lms/upload/init',
            data=json.dumps({
                'jsonrpc': '2.0',
                'method': 'call',
                'params': {
                    'filename': 'too_big_12gb.mp4',
                    'file_size': twelve_gb,
                    'target_model': 'lms.video.asset',
                    'mimetype': 'video/mp4',
                },
            }),
            headers={'Content-Type': 'application/json'},
        ).json().get('result', {})
        self.assertFalse(over_init.get('ok'))
        self.assertIn('exceeds', over_init.get('error', '').lower())

        # 2. Build a real >5 GB sparse MP4 with 64-bit extended mdat box and moov at >5.4 GB
        relpath, full_path = allocate_media_path(self.env, 'sparse_5_5gb_test.mp4')
        mdat_size = 5800000000  # > 4 GB extended box size!
        ftyp = struct.pack('>I4s', 24, b'ftyp') + b'isom' + b'\x00\x00\x02\x00' + b'isommp41'
        mdat_hdr = struct.pack('>I4sQ', 1, b'mdat', mdat_size)
        moov = _build_minimal_mp4_moov(duration_sec=3600)
        tail_marker = b'END_OF_5_5GB_FILE_MARKER'
        total_expected = len(ftyp) + mdat_size + len(moov) + len(tail_marker)

        with open(full_path, 'wb') as fp:
            fp.write(ftyp)
            fp.write(mdat_hdr)
            fp.seek(len(ftyp) + mdat_size)
            fp.write(moov)
            fp.write(tail_marker)

        try:
            self.assertEqual(os.path.getsize(full_path), total_expected)
            self.assertGreater(total_expected, 5 * 1024 * 1024 * 1024)

            # Seek-based duration parser finds moov past 5.4 GB without reading mdat
            self.assertEqual(extract_mp4_duration_from_path(full_path), 3600)

            asset = self.env['lms.video.asset'].create({
                'name': 'Over 5GB Sparse Video',
                'storage_relpath': relpath,
                'video_filename': 'sparse_5_5gb_test.mp4',
                'file_size_bytes': float(total_expected),
                'mimetype': 'video/mp4',
            })
            self.assertEqual(asset.duration_seconds, 3600)
            self.assertGreater(asset.file_size_mb, 5120.0)

            # Stream byte range from past the 5 GB boundary!
            tail_start = total_expected - len(tail_marker)
            tail_end = total_expected - 1
            r = self.url_open(
                f'/lms/video/stream/{asset.id}',
                headers={'Range': f'bytes={tail_start}-{tail_end}'},
            )
            self.assertEqual(r.status_code, 206)
            self.assertEqual(r.content, tail_marker)
            self.assertEqual(r.headers.get('Content-Range'), f'bytes {tail_start}-{tail_end}/{total_expected}')

            # Verify 64-bit ir.attachment size + kms.document attachment linkage (>2 GiB int4 safe)
            att = self.env['ir.attachment'].sudo().create({
                'name': 'large_kms_archive_5_5gb.mp4',
                'mimetype': 'video/mp4',
                'type': 'binary',
                'kms_storage_relpath': relpath,
                'kms_file_size_bytes': float(total_expected),
                'file_size': 0,
                'res_model': 'kms.document',
                'res_id': 0,
            })
            self.assertEqual(att._kms_get_actual_size(), total_expected)
            self.assertFalse(att.datas)
            stats = self.env['kms.storage.monitor']._compute_storage_metrics(self.company)
            self.assertGreater(stats['attachment_storage_mb'], 5120.0)
            att.unlink()
            asset.unlink()
        finally:
            if os.path.isfile(full_path):
                os.unlink(full_path)
