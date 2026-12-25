import base64
from hashlib import sha256
import re

from odoo import SUPERUSER_ID, api

SHA256_RE = re.compile(r'^[0-9a-f]{64}$')
BATCH_SIZE = 100


def _recompute_table_checksums(env, cr, table, model_name):
    last_id = 0
    while True:
        cr.execute(
            f"""
            SELECT id, checksum
              FROM {table}
             WHERE id > %s
               AND file IS NOT NULL
             ORDER BY id
             LIMIT %s
            """,
            (last_id, BATCH_SIZE),
        )
        rows = cr.fetchall()
        if not rows:
            break
        last_id = rows[-1][0]
        stale_ids = [
            rec_id for rec_id, checksum in rows
            if not checksum or not SHA256_RE.match(checksum)
        ]
        if not stale_ids:
            continue
        records = env[model_name].with_context(active_test=False).browse(stale_ids)
        for rec in records:
            if not rec.file:
                continue
            digest = sha256(base64.b64decode(rec.file)).hexdigest()
            cr.execute(
                f"UPDATE {table} SET checksum = %s WHERE id = %s",
                (digest, rec.id),
            )
        env.invalidate_all()


def _migrate_plaintext_passwords(env, cr):
    Document = env['dms.document'].with_context(active_test=False)
    last_id = 0
    while True:
        cr.execute(
            """
            SELECT id, file_password
              FROM dms_document
             WHERE id > %s
               AND file_password IS NOT NULL
               AND file_password != ''
             ORDER BY id
             LIMIT %s
            """,
            (last_id, BATCH_SIZE),
        )
        rows = cr.fetchall()
        if not rows:
            break
        last_id = rows[-1][0]
        for doc_id, stored in rows:
            hashed = Document._hash_file_password(stored)
            if hashed != stored:
                cr.execute(
                    "UPDATE dms_document SET file_password = %s, has_password = TRUE WHERE id = %s",
                    (hashed, doc_id),
                )
            else:
                cr.execute(
                    "UPDATE dms_document SET has_password = TRUE WHERE id = %s AND (has_password IS NULL OR has_password = FALSE)",
                    (doc_id,),
                )


def migrate(cr, version):
    """Upgrade legacy SHA-1 checksums to SHA-256 and hash legacy plaintext file passwords."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    _recompute_table_checksums(env, cr, 'dms_document', 'dms.document')
    _recompute_table_checksums(env, cr, 'dms_document_version', 'dms.document.version')
    _migrate_plaintext_passwords(env, cr)
