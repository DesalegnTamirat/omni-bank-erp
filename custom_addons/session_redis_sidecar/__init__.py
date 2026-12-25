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
    redis_host                        REDIS_MASTER_HOST             none (Redis disabled)
    redis_port                        REDIS_MASTER_PORT             6379
    redis_password                    REDIS_MASTER_PASSWORD         none (no AUTH)
    redis_db                          REDIS_DB                      1
    redis_session_prefix              SESSION_PREFIX                odoo19
    redis_session_expiry              SESSION_EXPIRY                259200
    redis_session_expiry_anonymous    SESSION_EXPIRY_ANONYMOUS      10800
    redis_session_timeout             REDIS_SESSION_TIMEOUT         1.0 (seconds)
    redis_breaker_seconds             REDIS_BREAKER_SECONDS         30
    redis_local_host/port/password    REDIS_LOCAL_HOST/PORT/PASSWORD  same as master
    idle_logout_timeout               IDLE_LOGOUT_TIMEOUT           0 (disabled; enforces server-side idle expiry when > 0)
    redis_idle_refresh_interval       IDLE_REFRESH_INTERVAL         auto (<= 30s)

IMPORTANT: there is no default Redis host. If redis_host / REDIS_MASTER_HOST is
not set, Redis is disabled and Odoo uses filesystem sessions only. Set a
different SESSION_PREFIX (and ideally REDIS_DB) per environment, e.g.
bunna_odoo19_uat and bunna_odoo19_prod.

License: LGPL-3
"""

import json
import logging
import os
import time

from odoo.tools import config as odoo_config

_logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Defaults used when a value is missing from the environment AND odoo.conf.
# No host default on purpose: UAT must never fall back to the production Redis.
# Do not put the Redis password in source code.
# ---------------------------------------------------------------------------
DEFAULTS = {
    'host': None,                 # fail closed: no host configured -> no Redis
    'port': 6379,
    'password': None,
    'db': 1,
    'session_prefix': 'odoo19',   # override per environment
    'expiry': 259200,             # 3 days, logged-in sessions
    'expiry_anonymous': 10800,    # 3 hours, anonymous sessions
    'timeout': 1.0,               # seconds per Redis call
    'breaker_seconds': 30.0,      # skip Redis this long after a failure
    'idle_logout_timeout': 0,     # seconds of inactivity before session termination (0 = disabled)
}

# def _conf_get(conf_name):
#     misc = getattr(odoo_config, 'misc', None) or {}
#     val = misc.get('redis_session', {}).get(conf_name)
#     if val is None:
#         val = odoo_config.get(conf_name)   # old location still works
#     return val

import configparser

def _read_rcfile_section(section='redis_session'):
    path = getattr(odoo_config, 'rcfile', None) or os.environ.get('ODOO_RC')
    if not path or not os.path.exists(path):
        return {}
    parser = configparser.RawConfigParser()
    try:
        parser.read(path)
    except Exception as exc:
        _logger.warning("Cannot parse %s: %s", path, exc)
        return {}
    return dict(parser.items(section)) if parser.has_section(section) else {}

_RC_SECTION = _read_rcfile_section()

def _conf_get(conf_name):
    val = _RC_SECTION.get(conf_name)
    if val is None:
        misc = getattr(odoo_config, 'misc', None) or {}
        val = misc.get('redis_session', {}).get(conf_name)
    if val is None:
        val = odoo_config.get(conf_name)  # [options] still works
    if isinstance(val, str):
        val = val.split(' #')[0].strip()  # strip inline comments
    return val




def _cfg(env_name, conf_name, default=None, cast=str):
    """env var -> odoo.conf -> default. Empty/invalid values use the default.

    A value of 0 is valid (for example redis_db = 0).
    """
    value = os.environ.get(env_name)
    if value is None or value == '':
        #value = odoo_config.get(conf_name)
        value = _conf_get(conf_name)
    if value is None or value == '' or value is False:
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
IDLE_LOGOUT_TIMEOUT = max(
    0,
    _cfg('IDLE_LOGOUT_TIMEOUT', 'idle_logout_timeout', DEFAULTS['idle_logout_timeout'], int),
)
IDLE_REFRESH_INTERVAL_OVERRIDE = max(
    0,
    _cfg('IDLE_REFRESH_INTERVAL', 'redis_idle_refresh_interval', 0, int),
)
# if TIMEOUT <= 0:
#     TIMEOUT = DEFAULTS['timeout']
# if BREAKER_SECONDS < 0:
#     BREAKER_SECONDS = DEFAULTS['breaker_seconds']
#
# SIDECAR_MODE = bool(MASTER_HOST) and (
#     (MASTER_HOST, MASTER_PORT) != (LOCAL_HOST, LOCAL_PORT))

if TIMEOUT <= 0:
    TIMEOUT = DEFAULTS['timeout']
if BREAKER_SECONDS < 0:
    BREAKER_SECONDS = DEFAULTS['breaker_seconds']

_logger.info(
    "Redis session config: host=%s port=%s db=%s prefix=%s "
    "password_set=%s expiry=%ss idle_logout_timeout=%ss rcfile=%s",
    MASTER_HOST, MASTER_PORT, REDIS_DB, SESSION_PREFIX,
    bool(MASTER_PASSWORD), SESSION_EXPIRY, IDLE_LOGOUT_TIMEOUT,
    getattr(odoo_config, 'rcfile', None))

_PASSIVE_SESSION_PATHS = (
    '/websocket',
    '/longpolling',
    '/bus/',
    '/web/static/',
    '/web/assets/',
    '/web/image',
    '/web/binary',
    '/web/health',
    '/web/session/check',
    '/favicon.ico',
)


def _get_idle_logout_timeout():
    return max(0, int(IDLE_LOGOUT_TIMEOUT or 0))


def _get_idle_refresh_interval(idle_timeout):
    if IDLE_REFRESH_INTERVAL_OVERRIDE > 0:
        return min(IDLE_REFRESH_INTERVAL_OVERRIDE, max(1, idle_timeout // 2))
    return max(1, min(30, idle_timeout // 4))


def _is_passive_request():
    """Return True for static/polling routes that must not reset the user's idle timer."""
    try:
        from odoo.http import request
        if request and getattr(request, 'httprequest', None):
            path = request.httprequest.path or ''
            return any(path.startswith(prefix) for prefix in _PASSIVE_SESSION_PATHS)
    except Exception:
        pass
    return False

SIDECAR_MODE = bool(MASTER_HOST) and (
    (MASTER_HOST, MASTER_PORT) != (LOCAL_HOST, LOCAL_PORT))
_SKIP = object()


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
        from odoo.http import root

        original = root.session_store  # Odoo's normal filesystem store
        Base = type(original)

        class RedisSidecarSessionStore(Base):
            # NOTE: rotate() is intentionally NOT overridden. Odoo's base
            # implementation calls self.get / self.save / self.delete, so the
            # Redis logic below applies to it automatically and stays correct
            # across Odoo 19.x updates.

            def __init__(self, fs_store):
                self.__dict__.update(fs_store.__dict__)
                self._fs = fs_store
                if MASTER_HOST:
                    _logger.info(
                        "RedisSidecarSessionStore ready (%s mode, timeout=%ss, "
                        "filesystem fallback ON, prefix=%s, db=%s)\n"
                        "  WRITES -> %s:%s\n  READS  -> %s:%s",
                        "SIDECAR" if SIDECAR_MODE else "SINGLE", TIMEOUT,
                        SESSION_PREFIX, REDIS_DB, MASTER_HOST, MASTER_PORT,
                        LOCAL_HOST, LOCAL_PORT)
                else:
                    _logger.warning(
                        "No redis_host configured: using filesystem sessions only")

            @staticmethod
            def _key(sid):
                return f"{SESSION_PREFIX}:{sid}"

            @staticmethod
            def _expiry(session):
                if not session.get('uid'):
                    return SESSION_EXPIRY_ANONYMOUS
                idle_timeout = _get_idle_logout_timeout()
                if idle_timeout > 0:
                    now = time.time()
                    last_act = session.get('_idle_last_activity') or session.get('create_time') or now
                    remaining_idle = max(1, int(idle_timeout - max(0.0, now - last_act)))
                    return min(SESSION_EXPIRY, remaining_idle)
                return SESSION_EXPIRY

            def save(self, session):
                if session.get('uid'):
                    now = time.time()
                    create_time = session.get('create_time') or 0
                    last_act = session.get('_idle_last_activity') or 0
                    # Refresh on active requests, initial save, or right after session rotation
                    if not last_act or last_act < create_time or not _is_passive_request():
                        session['_idle_last_activity'] = now
                self._fs.save(session)  # always keep a local copy
                try:
                    data = json.dumps(dict(session), default=str).encode('utf-8')
                except Exception as exc:
                    _logger.error("Cannot serialize session for Redis: %s", exc)
                    return
                _call(_master, lambda r: r.set(
                    self._key(session.sid), data, ex=self._expiry(session)))

            def delete(self, session):
                self._fs.delete(session)
                _call(_master, lambda r: r.delete(self._key(session.sid)))

            def _load_raw_session(self, sid):
                key = self._key(sid)
                data = _call(_local, lambda r: r.get(key))
                if (data is _SKIP or not data) and SIDECAR_MODE:  # local down or miss -> master
                    data = _call(_master, lambda r: r.get(key))
                if data and data is not _SKIP:
                    try:
                        raw_text = data.decode('utf-8') if isinstance(data, (bytes, bytearray)) else data
                        payload = json.loads(raw_text)
                        if isinstance(payload, dict):
                            return self.session_class(payload, sid=sid)
                    except Exception as exc:
                        _logger.error("Failed to deserialize session: %s", exc)
                # Redis miss, error, or down -> Odoo's filesystem store
                return self._fs.get(sid)

            def get(self, sid):
                # Never build a Redis key from an invalid sid
                if not self.is_valid_key(sid):
                    return self.new()

                session = self._load_raw_session(sid)
                idle_timeout = _get_idle_logout_timeout()
                if idle_timeout > 0 and session and session.get('uid'):
                    now = time.time()
                    last_act = session.get('_idle_last_activity') or session.get('create_time')
                    if last_act and (now - last_act) >= idle_timeout:
                        _logger.info(
                            "Terminating idle session sid=%s (uid=%s, idle=%.1fs >= limit=%ss)",
                            sid[:12], session.get('uid'), now - last_act, idle_timeout,
                        )
                        try:
                            from odoo.http import request
                            if request:
                                request._idle_session_terminated = True
                        except Exception:
                            pass
                        session.sid = sid
                        self.delete(session)
                        return self.new()

                    # Sliding idle refresh (debounced) for active non-polling requests
                    if not session.get('deletion_time') and not _is_passive_request():
                        refresh_interval = _get_idle_refresh_interval(idle_timeout)
                        if not last_act or (now - last_act) >= refresh_interval:
                            session.sid = sid
                            session['_idle_last_activity'] = now
                            self.save(session)
                            session.is_dirty = False

                return session

            def vacuum(self, *args, **kwargs):
                """Redis expires keys by TTL; vacuum only the filesystem copies."""
                return self._fs.vacuum(*args, **kwargs)

            def list(self):
                # SCAN instead of KEYS: KEYS is O(N) and blocks Redis for everyone
                keys = _call(_master, lambda r: list(
                    r.scan_iter(match=f"{SESSION_PREFIX}:*", count=500)))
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
#
#
# _patch_session_store()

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









