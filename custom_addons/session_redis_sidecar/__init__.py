



"""
Redis Session Store (sidecar pattern) for Odoo, with filesystem fallback
========================================================================

- WRITES go to the local filesystem store (always) AND Redis master (best effort)
- READS try the local replica, then the master, then the filesystem store
- If Redis errors or times out, a per-process circuit breaker skips Redis for
  BREAKER_SECONDS, so requests never wait on a dead Redis
- Redis is checked once at startup in a background thread (never blocks startup)

With Redis down, users can still log in. Sessions then live on the local
disk of each app host, so use sticky routing (ip_hash) during an outage and
keep Odoo's session directory on a persistent volume.

Settings: environment variable wins, then odoo.conf, then the DEFAULTS below.
A missing, empty or invalid value falls back to its default.

    setting (odoo.conf)               environment variable          default
    redis_host                        REDIS_MASTER_HOST             DEFAULTS['host']
    redis_port                        REDIS_MASTER_PORT             6379
    redis_password                    REDIS_MASTER_PASSWORD         none (no AUTH)
    redis_db                          REDIS_DB                      1
    redis_session_prefix              SESSION_PREFIX                bunna_odoo19
    redis_session_expiry              SESSION_EXPIRY                259200
    redis_session_expiry_anonymous    SESSION_EXPIRY_ANONYMOUS      10800
    redis_session_timeout             REDIS_SESSION_TIMEOUT         1.0 (seconds)
    redis_breaker_seconds             REDIS_BREAKER_SECONDS         30
    redis_local_host/port/password    REDIS_LOCAL_HOST/PORT/PASSWORD  same as master

License: LGPL-3
"""

import logging
import os
import json
import time

from odoo.tools import config as odoo_config

_logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Defaults used when a value is missing from the environment AND odoo.conf.
# Edit them here. Do not put the Redis password in source code.
# ---------------------------------------------------------------------------
DEFAULTS = {
    'host': '10.1.13.138',
    'port': 6379,
    'password': None,
    'db': 1,
    'session_prefix': 'bunna_odoo19',
    'expiry': 259200,             # 3 days, logged-in sessions
    'expiry_anonymous': 10800,    # 3 hours, anonymous sessions
    'timeout': 1.0,               # seconds per Redis call
    'breaker_seconds': 30.0,      # skip Redis this long after a failure
}


def _cfg(env_name, conf_name, default=None, cast=str):
    """env var -> odoo.conf -> default. Empty/invalid values use the default."""
    value = os.environ.get(env_name)
    if value in (None, ''):
        value = odoo_config.get(conf_name)
    if value in (None, '', False):
        return default
    try:
        return cast(value)
    except (TypeError, ValueError):
        _logger.warning("Invalid value %r for %s / %s; using default %r",
                        value, env_name, conf_name, default)
        return default


MASTER_HOST = _cfg('REDIS_MASTER_HOST', 'redis_host', DEFAULTS['host'])
MASTER_PORT = _cfg('REDIS_MASTER_PORT', 'redis_port', DEFAULTS['port'], int)
MASTER_PASSWORD = _cfg('REDIS_MASTER_PASSWORD', 'redis_password', DEFAULTS['password'])

LOCAL_HOST = _cfg('REDIS_LOCAL_HOST', 'redis_local_host', MASTER_HOST)
LOCAL_PORT = _cfg('REDIS_LOCAL_PORT', 'redis_local_port', MASTER_PORT, int)
LOCAL_PASSWORD = _cfg('REDIS_LOCAL_PASSWORD', 'redis_local_password', MASTER_PASSWORD)

REDIS_DB = _cfg('REDIS_DB', 'redis_db', DEFAULTS['db'], int)
SESSION_PREFIX = _cfg('SESSION_PREFIX', 'redis_session_prefix', DEFAULTS['session_prefix'])
SESSION_EXPIRY = _cfg('SESSION_EXPIRY', 'redis_session_expiry', DEFAULTS['expiry'], int)
SESSION_EXPIRY_ANONYMOUS = _cfg(
    'SESSION_EXPIRY_ANONYMOUS', 'redis_session_expiry_anonymous',
    DEFAULTS['expiry_anonymous'], int)

TIMEOUT = _cfg('REDIS_SESSION_TIMEOUT', 'redis_session_timeout', DEFAULTS['timeout'], float)
BREAKER_SECONDS = _cfg('REDIS_BREAKER_SECONDS', 'redis_breaker_seconds',
                       DEFAULTS['breaker_seconds'], float)
if TIMEOUT <= 0:
    TIMEOUT = DEFAULTS['timeout']
if BREAKER_SECONDS < 0:
    BREAKER_SECONDS = DEFAULTS['breaker_seconds']

SIDECAR_MODE = bool(MASTER_HOST) and (
    (MASTER_HOST, MASTER_PORT) != (LOCAL_HOST, LOCAL_PORT))

_SKIP = object()  # "Redis not usable right now"


class _RedisLink:
    """Lazy Redis connection with a circuit breaker. One per server."""

    def __init__(self, name, host, port, password):
        self.name = name
        self.host = host
        self.port = port
        self.password = password
        self._client = None
        self._down_until = 0.0
        self._is_down = False
        self._last_log_time = 0.0  # last time an outage warning was logged

    def client(self):
        """Return a client, or None if Redis is disabled or the breaker is open."""
        if not self.host:
            return None
        if time.monotonic() < self._down_until:
            return None
        if self._client is None:
            try:
                self._client = self._build(TIMEOUT)  # does not connect yet
            except Exception as exc:
                self.fail(exc)
                return None
        return self._client

    def _build(self, timeout):
        import redis
        kwargs = dict(
            host=self.host, port=self.port, password=self.password,
            db=REDIS_DB, decode_responses=False,
            socket_timeout=timeout, socket_connect_timeout=timeout,
        )
        try:  # redis-py >= 4: disable built-in retries using Retry
            from redis.backoff import NoBackoff
            from redis.retry import Retry
            kwargs['retry'] = Retry(NoBackoff(), 0)
        except Exception:
            kwargs['retry_on_timeout'] = False
        return redis.Redis(**kwargs)

    def probe(self):
        """One-off startup check. Runs in a background thread, never blocks startup."""
        if not self.host:
            return
        try:
            conn = self._build(3)
            conn.ping()
            try:
                conn.close()
            except Exception:
                pass
        except Exception as exc:
            self.fail(exc)
        else:
            _logger.info("Redis %s (%s:%s) startup check OK",
                         self.name, self.host, self.port)
            self.ok()

    def ok(self):
        if self._is_down:
            self._is_down = False
            _logger.info("Redis %s (%s:%s) is reachable again",
                         self.name, self.host, self.port)

    def fail(self, exc):
        now = time.monotonic()
        self._down_until = now + BREAKER_SECONDS

        # Log at the start of an outage, then at most once per BREAKER_SECONDS
        if not self._is_down or (now - self._last_log_time) >= BREAKER_SECONDS:
            status_word = "failed" if not self._is_down else "is still unreachable"
            _logger.warning(
                "Redis %s (%s:%s) %s: %s: %s. Using filesystem sessions; "
                "retrying in %ss", self.name, self.host, self.port,
                status_word, type(exc).__name__, str(exc).rstrip('.'),
                int(BREAKER_SECONDS))
            self._last_log_time = now

        self._is_down = True


_master = _RedisLink('MASTER', MASTER_HOST, MASTER_PORT, MASTER_PASSWORD)
_local = (_RedisLink('LOCAL', LOCAL_HOST, LOCAL_PORT, LOCAL_PASSWORD)
          if SIDECAR_MODE else _master)


def _call(link, fn):
    """Run fn(redis_client); on any error trip the breaker and return _SKIP."""
    client = link.client()
    if client is None:
        return _SKIP
    try:
        result = fn(client)
        link.ok()
        return result
    except Exception as exc:  # redis.RedisError, OSError, ...
        link.fail(exc)
        return _SKIP


def _patch_session_store():
    try:
        import time as _time
        from odoo.http import (
            root, Session, STORED_SESSION_BYTES, SESSION_DELETION_TIMER)
        from odoo.service import security

        original = root.session_store  # Odoo's normal filesystem store
        Base = type(original)

        class RedisSidecarSessionStore(Base):

            def __init__(self, fs_store):
                self.__dict__.update(fs_store.__dict__)
                self._fs = fs_store
                if MASTER_HOST:
                    _logger.info(
                        "RedisSidecarSessionStore ready (%s mode, timeout=%ss, "
                        "filesystem fallback ON, prefix=%s)\n"
                        "  WRITES -> %s:%s\n  READS  -> %s:%s",
                        "SIDECAR" if SIDECAR_MODE else "SINGLE", TIMEOUT,
                        SESSION_PREFIX, MASTER_HOST, MASTER_PORT,
                        LOCAL_HOST, LOCAL_PORT)
                else:
                    _logger.warning("No redis_host configured: using filesystem sessions only")

            @staticmethod
            def _key(sid):
                return f"{SESSION_PREFIX}:{sid}"

            @staticmethod
            def _expiry(session):
                return SESSION_EXPIRY if session.get('uid') else SESSION_EXPIRY_ANONYMOUS

            def save(self, session):
                self._fs.save(session)  # always keep a local copy
                try:
                    data = json.dumps(dict(session)).encode('utf-8')
                except Exception as exc:
                    _logger.error("Cannot serialize session for Redis: %s", exc)
                    return
                _call(_master, lambda r: r.set(
                    self._key(session.sid), data, ex=self._expiry(session)))

            def delete(self, session):
                self._fs.delete(session)
                _call(_master, lambda r: r.delete(self._key(session.sid)))

            def get(self, sid):
                key = self._key(sid)
                data = _call(_local, lambda r: r.get(key))
                if (data is _SKIP or not data) and SIDECAR_MODE:  # local down or miss -> master
                    data = _call(_master, lambda r: r.get(key))
                if data and data is not _SKIP:
                    try:
                        if isinstance(data, (bytes, bytearray)):
                            data_str = data.decode('utf-8')
                        else:
                            data_str = str(data)
                        return self.session_class(json.loads(data_str), sid=sid)
                    except Exception as exc:
                        _logger.error("Failed to deserialize session: %s", exc)
                # Redis miss, error, or down -> Odoo's filesystem store
                return self._fs.get(sid)

            def rotate(self, session, env, soft=False):
                if soft:
                    static = session.sid[:STORED_SESSION_BYTES]
                    recent_session = self.get(session.sid)
                    if 'next_sid' in recent_session:
                        session.sid = recent_session['next_sid']
                        return session
                    next_sid = static + self.generate_key()[STORED_SESSION_BYTES:]
                    session['next_sid'] = next_sid
                    session['deletion_time'] = _time.time() + SESSION_DELETION_TIMER
                    self.save(session)
                    session['gc_previous_sessions'] = True
                    session.sid = next_sid
                    session.pop('deletion_time', None)
                    session.pop('next_sid', None)
                else:
                    self.delete(session)
                    session.sid = self.generate_key()

                if session.get('uid'):
                    assert env, "saving this session requires an environment"
                    session.session_token = security.compute_session_token(session, env)

                session.should_rotate = False
                session['create_time'] = _time.time()
                self.save(session)
                return session

            def vacuum(self, *args, **kwargs):
                """Redis expires keys by TTL; vacuum only the filesystem copies."""
                return self._fs.vacuum(*args, **kwargs)

            def list(self):
                keys = _call(_master, lambda r: r.keys(f"{SESSION_PREFIX}:*"))
                if keys is _SKIP:
                    return []
                n = len(SESSION_PREFIX) + 1
                return [k.decode()[n:] for k in keys]

            def count(self):
                return len(self.list())

        root.session_store = RedisSidecarSessionStore(original)
        _logger.info("Odoo session store patched successfully")

        import threading

        def _probe_all():
            _master.probe()
            if _local is not _master:
                _local.probe()

        threading.Thread(target=_probe_all, name='redis-startup-check',
                         daemon=True).start()

    except Exception:
        _logger.exception("Failed to patch session store; Odoo default store stays active")


# def post_init_hook(env):
#     _logger.info("Redis Session Store (Sidecar Pattern) installed")


def _apply_attachment_db_storage(env):
    """Idempotent: store attachments in the DB and rebuild web assets."""
    env['ir.config_parameter'].sudo().set_param('ir_attachment.location', 'db')

    assets = env['ir.attachment'].sudo().search([('url', '=like', '/web/assets/%')])
    _logger.info("Deleting %s web asset attachments", len(assets))
    assets.unlink()
    env.registry.clear_cache()


def post_init_hook(env):
    _logger.info("Redis Session Store (Sidecar Pattern) installed")
    _apply_attachment_db_storage(env)


_patch_session_store()

  
