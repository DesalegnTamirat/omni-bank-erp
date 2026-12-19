# -*- coding: utf-8 -*-
"""
base_patch.py
─────────────
Patches odoo.models.BaseModel at module load time so every model's
create / write / unlink is intercepted. Only business models with an active
audit.rule are actually logged — the check is ultra-fast, zero-overhead,
and cached in RAM.

Module installation / upgrade mode (install_mode, registry not ready, module_loading)
and internal framework models (ir.*, bus.*, audit.*, transient models) are
completely bypassed to guarantee zero deadlocks and maximum upgrade speed.
"""
import logging
import uuid
from datetime import datetime

from odoo import models, api, _
from odoo.exceptions import UserError
from odoo.fields import Domain

_logger = logging.getLogger(__name__)


EXCLUDED_PREFIXES = (
    'ir.', 'bus.', 'audit.', 'rel.', 'mail.', 'res.users.log',
    'base_import.', 'web_tour.', 'queue.job',
    'website.visitor', 'website.track',
)

# Audit configuration models that SHOULD be audited for changes when configured in audit.rule
AUDITED_CONFIG_MODELS = (
    'audit.config',
    'audit.rule',
    'audit.delete.policy',
    'audit.module.access.policy',
)

SOFT_DELETE_STATE_KEYS = (
    'archived', 'archive', 'inactive',
    'cancelled', 'canceled', 'cancel',
    'revoked', 'closed', 'close', 'disabled', 'superseded',
    'withdrawn', 'terminated', 'obsolete',
)


def _find_soft_delete_state_field(records):
    """Return (field_name, target_value) if the model has a state/status field with an inactive/archive value."""
    for fname in ('state', 'status'):
        field = records._fields.get(fname)
        if not field or field.type != 'selection':
            continue
        try:
            sel = field._description_selection(records.env)
            keys = [k for k, _label in sel]
        except Exception:
            keys = []
        for sk in SOFT_DELETE_STATE_KEYS:
            if sk in keys:
                return fname, sk
    return None, None


def _has_soft_delete_support(records):
    return (
        'active' in records._fields
        or 'is_active' in records._fields
        or _find_soft_delete_state_field(records)[0] is not None
    )


def _is_audit_installed(env):
    """Ensure audit_trail models exist in this database's registry (multi-DB safe)."""
    return 'audit.rule' in env and 'audit.log' in env and 'audit.config' in env


def _cache_seq(registry):
    seqs = getattr(registry, 'cache_sequences', None)
    return seqs.get('default', 0) if isinstance(seqs, dict) else 0


def _is_line_model_or_parent_ctx(records, ctx):
    is_line = (
        records._name.endswith('.line')
        or '.line.' in records._name
        or records._name.endswith('.signature')
        or any(getattr(f, 'type', None) == 'many2one' and getattr(f, 'ondelete', None) == 'cascade' for f in records._fields.values())
    )
    if is_line or ctx.get('parent_write') or ctx.get('parent_unlink') or ctx.get('line_unlink'):
        return True
    parent_model = ctx.get('audit_parent_write_model')
    if parent_model and parent_model != records._name:
        return any(
            getattr(f, 'type', None) == 'many2one' and getattr(f, 'comodel_name', None) == parent_model
            for f in records._fields.values()
        )
    return False


def _get_archived_ids(env, model_name):
    """Return cached set of centrally archived record IDs for `model_name`."""
    if not model_name or any(model_name.startswith(p) for p in EXCLUDED_PREFIXES):
        return None
    if not _is_audit_installed(env) or 'audit.archived.record' not in env:
        return None
    registry = getattr(env, 'registry', None)
    if not registry or not getattr(registry, 'ready', False):
        return None
    ctx = env.context
    if ctx.get('install_mode') or ctx.get('module_loading') or ctx.get('uninstall_mode'):
        return None
    seq = _cache_seq(registry)
    cached = getattr(registry, '_audit_archived_ids', None)
    if isinstance(cached, tuple) and len(cached) == 2 and cached[0] == seq:
        archived_map = cached[1]
    else:
        archived_map = {}
        try:
            env['audit.archived.record'].flush_model(['model_name', 'res_id', 'active'])
            env.cr.execute(
                "SELECT model_name, res_id FROM audit_archived_record WHERE active = TRUE"
            )
            for mname, rid in env.cr.fetchall():
                archived_map.setdefault(mname, set()).add(rid)
            registry._audit_archived_ids = (seq, archived_map)
        except Exception:
            return None
    return archived_map.get(model_name)
# ── Helpers ──────────────────────────────────────────────────────────────────

def _get_ip(_env=None):
    try:
        from odoo.http import request
        if request and request.httprequest:
            xff = request.httprequest.environ.get('HTTP_X_FORWARDED_FOR', '')
            return xff.split(',')[0].strip() if xff else request.httprequest.remote_addr or ''
    except Exception:
        pass
    return ''


_MAX_REL_LOG_ITEMS = 50


def _field_to_str(record, fname):
    try:
        field = record._fields.get(fname)
        if not field:
            return ''
        val = record[fname]
        if field.type == 'many2one':
            return f'{val.id} ({val.display_name})' if val else ''
        if field.type in ('many2many', 'one2many'):
            if not val:
                return ''
            total = len(val)
            sample = val[:_MAX_REL_LOG_ITEMS]
            text = ', '.join(f'{r.id} ({r.display_name})' for r in sample)
            if total > _MAX_REL_LOG_ITEMS:
                text += f' ... (+{total - _MAX_REL_LOG_ITEMS} more)'
            return text
        if field.type == 'selection':
            sel = dict(field.selection) if isinstance(field.selection, list) else {}
            return str(sel.get(val, val)) if val is not None else ''
        if field.type == 'binary':
            return '[binary]' if val else ''
        if field.type == 'boolean':
            return 'True' if val else 'False'
        if isinstance(val, datetime):
            return val.strftime('%Y-%m-%d %H:%M:%S')
        return str(val) if val is not None else ''
    except Exception:
        return '[error]'


def _is_odoobot_excluded(env):
    """Check if automated ORM writes by OdooBot (uid == 1) should be skipped."""
    registry = getattr(env, 'registry', None)
    if not registry:
        return True
    seq = _cache_seq(registry)
    cached = getattr(registry, '_audit_exclude_odoobot', None)
    if isinstance(cached, tuple) and len(cached) == 2 and cached[0] == seq:
        return cached[1]
    try:
        raw = env['ir.config_parameter'].sudo().get_param('audit.exclude_odoobot_logs', 'True')
        val = str(raw).strip().lower() not in ('false', '0', 'off', 'no', '')
        registry._audit_exclude_odoobot = (seq, val)
        return val
    except Exception:
        return True


def _is_imports_excluded(env):
    """Check if CSV/Excel import_file writes should be skipped."""
    registry = getattr(env, 'registry', None)
    if not registry:
        return False
    seq = _cache_seq(registry)
    cached = getattr(registry, '_audit_exclude_imports', None)
    if isinstance(cached, tuple) and len(cached) == 2 and cached[0] == seq:
        return cached[1]
    try:
        raw = env['ir.config_parameter'].sudo().get_param('audit.exclude_import_logs', 'False')
        val = str(raw).strip().lower() not in ('false', '0', 'off', 'no', '')
        registry._audit_exclude_imports = (seq, val)
        return val
    except Exception:
        return False


def _get_active_rule(env, model_name):
    """
    Return active rule configuration dict or None.
    Ultra-fast RAM cache on registry. Bypasses system models and upgrade transactions.
    """
    if not model_name or model_name in ('audit.log', 'audit.log.archive', 'audit.cron.history', 'audit.archived.record'):
        return None

    if any(model_name.startswith(p) for p in EXCLUDED_PREFIXES) and model_name not in AUDITED_CONFIG_MODELS:
        return None

    if not _is_audit_installed(env):
        return None

    # Never audit during module upgrades / install mode / schema migrations
    registry = getattr(env, 'registry', None)
    if not registry or not getattr(registry, 'ready', False):
        return None

    # Optionally skip automated OdooBot (SUPERUSER_ID=1) ORM noise when enabled
    if getattr(env, 'uid', None) == 1 and _is_odoobot_excluded(env):
        return None

    ctx = env.context
    if ctx.get('install_mode') or ctx.get('module_loading') or ctx.get('tracking_disable') or ctx.get('test_enable'):
        return None
    if ctx.get('import_file') and _is_imports_excluded(env):
        return None

    model = env.get(model_name)
    if model is None or model.is_transient():
        return None

    # Retrieve from RAM registry cache (sequence-aware across workers)
    seq = _cache_seq(registry)
    cached = getattr(registry, '_active_audit_rules', None)
    if isinstance(cached, tuple) and len(cached) == 2 and cached[0] == seq:
        rules_cache = cached[1]
    else:
        try:
            enabled = env['ir.config_parameter'].sudo().get_param('audit_trail.enabled', 'True')
            if str(enabled).strip().lower() in ('false', '0', 'off', 'no'):
                rules_cache = {}
            else:
                rules = env['audit.rule'].sudo().search([('active', '=', True)])
                rules_cache = {}
                for r in rules:
                    if not r.model_name:
                        continue
                    fnames = {f.name for f in r.field_ids} if r.field_ids else None
                    rules_cache[r.model_name] = {
                        'log_create': bool(r.log_create),
                        'log_write': bool(r.log_write),
                        'log_unlink': bool(r.log_unlink),
                        'field_ids': fnames,
                    }
            registry._active_audit_rules = (seq, rules_cache)
        except Exception:
            return None

    return rules_cache.get(model_name)


def _user_ctx(env):
    u = env.user
    return dict(user_id=u.id, user_name=u.name, user_login=u.login, ip_address=_get_ip(env))


def _model_ctx(env, model_name):
    registry = getattr(env, 'registry', None)
    cache = getattr(registry, '_audit_model_ctx', None) if registry else None
    if cache is None and registry:
        cache = {}
        registry._audit_model_ctx = cache

    if cache is not None and model_name in cache:
        return cache[model_name]

    ir = env['ir.model'].sudo().search([('model', '=', model_name)], limit=1)
    mod_name = 'base'
    if ir:
        imd = env['ir.model.data'].sudo().search(
            [('model', '=', 'ir.model'), ('res_id', '=', ir.id)],
            order='id asc',
            limit=1,
        )
        mod_name = (
            imd.module
            if imd and imd.module
            else (ir.modules or 'base').split(',')[0].strip()
        )
    res = dict(
        model_id=ir.id if ir else False,
        model_name=model_name,
        model_description=ir.name if ir else model_name,
        module=mod_name or 'base',
    )
    if cache is not None:
        cache[model_name] = res
    return res


def _get_delete_policy(env, model_name):
    """
    Resolve effective deletion policy for `model_name`:
    1. Model-level override on `audit.rule` (`delete_policy != 'inherit'`)
    2. Module-level policy on `audit.delete.policy` (`delete_policy != 'inherit'`)
    3. System default policy on `audit.config` / `ir.config_parameter` (`default_delete_policy`, default `'soft'`)
    Returns `(policy, source_label)`.
    """
    if not model_name or any(model_name.startswith(p) for p in EXCLUDED_PREFIXES):
        return 'permanent', 'system'

    if not _is_audit_installed(env):
        return 'permanent', 'uninstalled'

    registry = getattr(env, 'registry', None)
    if not registry or not getattr(registry, 'ready', False):
        return 'permanent', 'boot'

    seq = _cache_seq(registry)
    cached = getattr(registry, '_audit_delete_policy_cache', None)
    if isinstance(cached, tuple) and len(cached) == 2 and cached[0] == seq:
        policy_cache = cached[1]
    else:
        try:
            cfg = env['audit.config'].sudo().search([], limit=1)
            icp = env['ir.config_parameter'].sudo()
            enabled_param = icp.get_param('audit_trail.deletion_policy_enabled')
            default_param = icp.get_param('audit_trail.default_delete_policy')

            if cfg and enabled_param is not None:
                is_enabled = bool(cfg.deletion_policy_enabled)
            elif enabled_param is not None:
                is_enabled = str(enabled_param).strip().lower() not in ('false', '0', 'off', 'no')
            elif cfg:
                # Existing record upgraded before ICP key was written: default True if unset
                is_enabled = True if cfg.default_delete_policy is False else bool(cfg.deletion_policy_enabled)
            else:
                is_enabled = True

            if cfg and cfg.default_delete_policy:
                default_param = cfg.default_delete_policy
            elif not default_param:
                default_param = 'soft'

            default_policy = default_param if default_param in ('soft', 'soft_or_permanent', 'permanent', 'block') else 'soft'

            module_policies = {}
            if 'audit.delete.policy' in env:
                for p in env['audit.delete.policy'].sudo().search([
                    ('active', '=', True),
                    ('delete_policy', '!=', 'inherit'),
                ]):
                    if p.module_name:
                        module_policies[p.module_name] = p.delete_policy

            model_policies = {}
            if 'audit.rule' in env:
                for r in env['audit.rule'].sudo().search([
                    ('active', '=', True),
                    ('delete_policy', '!=', 'inherit'),
                ]):
                    if r.model_name:
                        model_policies[r.model_name] = r.delete_policy

            policy_cache = {
                'enabled': is_enabled,
                'default_policy': default_policy,
                'module_policies': module_policies,
                'model_policies': model_policies,
            }
            registry._audit_delete_policy_cache = (seq, policy_cache)
        except Exception as e:
            _logger.warning('audit_trail: Failed to load deletion policy cache: %s', e)
            return 'permanent', 'fallback'

    if not policy_cache.get('enabled', True):
        return 'permanent', 'disabled'

    model_override = policy_cache['model_policies'].get(model_name)
    if model_override and model_override != 'inherit':
        return model_override, f'model:{model_name}'

    mod_name = _model_ctx(env, model_name).get('module') or 'base'
    module_override = policy_cache['module_policies'].get(mod_name)
    if module_override and module_override != 'inherit':
        return module_override, f'module:{mod_name}'

    return policy_cache.get('default_policy', 'soft'), 'default'


def _get_field_meta(env, model_name, fname):
    registry = getattr(env, 'registry', None)
    cache = getattr(registry, '_audit_field_meta', None) if registry else None
    if cache is None and registry:
        cache = {}
        registry._audit_field_meta = cache

    key = (model_name, fname)
    if cache is not None and key in cache:
        return cache[key]

    f = env['ir.model.fields'].sudo().search([
        ('model_id.model', '=', model_name), ('name', '=', fname)
    ], limit=1)
    meta = {
        'id': f.id if f else False,
        'desc': f.field_description if f else fname,
        'type': f.ttype if f else '',
    }
    if cache is not None:
        cache[key] = meta
    return meta


def _write_logs(env, logs):
    if logs:
        env['audit.log'].sudo_create_log(logs)


# ── The actual ORM patching ───────────────────────────────────────────────────

_ORIGINAL_CREATE = models.BaseModel.create
_ORIGINAL_WRITE  = models.BaseModel.write
_ORIGINAL_UNLINK = models.BaseModel.unlink
_ORIGINAL_SEARCH = models.BaseModel._search

_PATCHED = False  # guard against double-patching


@api.model
def _patched_search(self, domain, offset=0, limit=None, order=None, *, active_test=True, bypass_access=False):
    if (
        not self.is_transient()
        and getattr(self, '_auto', True)
        and active_test
        and self.env.context.get('active_test', True)
        and not self.env.context.get('include_audit_archived')
        and not self._name.startswith(EXCLUDED_PREFIXES)
        and _is_audit_installed(self.env)
    ):
        archived_ids = _get_archived_ids(self.env, self._name)
        if archived_ids:
            domain = Domain(domain) & Domain('id', 'not in', list(archived_ids))
    return _ORIGINAL_SEARCH(
        self,
        domain,
        offset=offset,
        limit=limit,
        order=order,
        active_test=active_test,
        bypass_access=bypass_access,
    )


def _patched_create(self, vals_list):
    records = _ORIGINAL_CREATE(self, vals_list)
    rule = _get_active_rule(self.env, self._name)
    if rule and rule.get('log_create'):
        try:
            tx_id = uuid.uuid4().hex[:12]
            mctx = _model_ctx(self.env, self._name)
            uctx = _user_ctx(self.env)
            logs = [{
                **mctx, **uctx,
                'transaction_id': tx_id,
                'res_id': r.id,
                'res_name': r.display_name if hasattr(r, 'display_name') else str(r.id),
                'operation': 'create',
                'field_id': False, 'field_name': False,
                'field_description': False, 'field_type': False,
                'old_value': False, 'new_value': 'Record created',
            } for r in records]
            _write_logs(self.env, logs)
        except Exception as e:
            _logger.error('Audit create failed [%s]: %s', self._name, e)
    return records


# Wrap with the same decorator the original create() had,
# so call-normalization (e.g. dict vs list, wizard-style calls) still works.
_patched_create = api.model_create_multi(_patched_create)


def _patched_write(self, vals):
    rule = _get_active_rule(self.env, self._name)
    old_vals = {}

    if rule and rule.get('log_write'):
        try:
            allowed = rule.get('field_ids')
            if allowed:
                audit_fields = [k for k in vals if k in allowed]
            else:
                audit_fields = list(vals.keys())

            # Snapshot old values before write
            for rec in self:
                old_vals[rec.id] = {f: _field_to_str(rec, f) for f in audit_fields if f in rec._fields}
        except Exception as e:
            _logger.error('Audit pre-write snapshot failed [%s]: %s', self._name, e)

    result = _ORIGINAL_WRITE(self.with_context(audit_parent_write_model=self._name), vals)

    if rule and rule.get('log_write') and old_vals:
        try:
            tx_id = uuid.uuid4().hex[:12]
            mctx = _model_ctx(self.env, self._name)
            uctx = _user_ctx(self.env)

            logs = []
            for rec in self:
                old = old_vals.get(rec.id, {})
                rname = rec.display_name if hasattr(rec, 'display_name') else str(rec.id)
                for fname, old_v in old.items():
                    new_v = _field_to_str(rec, fname)
                    if old_v == new_v:
                        continue
                    meta = _get_field_meta(self.env, self._name, fname)
                    logs.append({
                        **mctx, **uctx,
                        'transaction_id': tx_id,
                        'res_id': rec.id, 'res_name': rname,
                        'operation': 'write',
                        'field_id': meta.get('id', False),
                        'field_name': fname,
                        'field_description': meta.get('desc', fname),
                        'field_type': meta.get('type', ''),
                        'old_value': old_v,
                        'new_value': new_v,
                    })
            _write_logs(self.env, logs)
        except Exception as e:
            _logger.error('Audit post-write failed [%s]: %s', self._name, e)

    return result


def _write_unlink_logs(env, model_name, snapshots, old_value, new_value):
    if not snapshots:
        return
    for snap in snapshots:
        snap['old_value'] = old_value
        snap['new_value'] = new_value
    try:
        _write_logs(env, snapshots)
    except Exception as e:
        _logger.error('Audit unlink log failed [%s]: %s', model_name, e)


def _patched_unlink(self):
    if not self:
        return True

    # 1. Framework & System Bypasses
    # Transient models (wizards, popup dialogs, autovacuum cleanup) or DBs without audit_trail
    if self.is_transient() or not _is_audit_installed(self.env):
        return _ORIGINAL_UNLINK(self)

    # During module install, upgrade, or registry reload
    ctx = self.env.context
    if (
        ctx.get('install_mode')
        or ctx.get('module_loading')
        or ctx.get('uninstall_mode')
        or not self.env.registry.ready
    ):
        return _ORIGINAL_UNLINK(self)

    # Technical internal system tables that must support real unlink
    if self._name.startswith(EXCLUDED_PREFIXES):
        if self._name in AUDITED_CONFIG_MODELS:
            self.check_access('unlink')
            rule = _get_active_rule(self.env, self._name)
            snapshots = []
            if rule and rule.get('log_unlink'):
                try:
                    tx_id = uuid.uuid4().hex[:12]
                    mctx = _model_ctx(self.env, self._name)
                    uctx = _user_ctx(self.env)
                    snapshots = [{
                        **mctx, **uctx,
                        'transaction_id': tx_id,
                        'res_id': r.id,
                        'res_name': r.display_name if hasattr(r, 'display_name') else str(r.id),
                        'operation': 'unlink',
                        'field_id': False, 'field_name': False,
                        'field_description': False, 'field_type': False,
                        'old_value': 'Record Exists', 'new_value': 'Record Permanently Deleted',
                    } for r in self]
                except Exception as e:
                    _logger.error('Audit pre-unlink snapshot failed [%s]: %s', self._name, e)
            res = _ORIGINAL_UNLINK(self)
            _write_unlink_logs(
                self.env, self._name, snapshots,
                old_value='Record Exists',
                new_value='Record Permanently Deleted',
            )
            return res
        return _ORIGINAL_UNLINK(self)

    # Explicit hard-delete flag for low-level DBA / backend maintenance
    if ctx.get('hard_delete') or ctx.get('force_unlink'):
        return _ORIGINAL_UNLINK(self)

    # Check access rights as required by Odoo security
    self.check_access('unlink')

    # Resolve configured Deletion Policy (Model -> Module -> System Default)
    policy, _policy_source = _get_delete_policy(self.env, self._name)
    mctx = _model_ctx(self.env, self._name)
    module_name = mctx.get('module') or 'base'

    # Block Deletion immediately if policy forbids any delete
    if policy == 'block':
        raise UserError(_(
            "Deletion is blocked by Audit Policy for model '%s' (Module: %s). "
            "Neither permanent nor soft deletion is permitted."
        ) % (self._description or self._name, module_name))

    # Prepare Audit Trail snapshot BEFORE any unlink removes record display_name
    rule = _get_active_rule(self.env, self._name)
    snapshots = []
    if rule and rule.get('log_unlink'):
        try:
            tx_id = uuid.uuid4().hex[:12]
            uctx = _user_ctx(self.env)
            snapshots = [{
                **mctx, **uctx,
                'transaction_id': tx_id,
                'res_id': r.id,
                'res_name': r.display_name if hasattr(r, 'display_name') else str(r.id),
                'operation': 'unlink',
                'field_id': False, 'field_name': False,
                'field_description': False, 'field_type': False,
                'old_value': 'Record Active: True', 'new_value': 'Record Soft-Deleted (Archived)',
            } for r in self]
        except Exception as e:
            _logger.error('Audit pre-unlink snapshot failed [%s]: %s', self._name, e)

    # 2. Explicit Permanent Delete policy (or Centralized Deletion Policy disabled)
    if policy == 'permanent':
        res = _ORIGINAL_UNLINK(self)
        _write_unlink_logs(
            self.env, self._name, snapshots,
            old_value='Record Exists',
            new_value='Record Permanently Deleted',
        )
        return res

    # 3. Soft-Delete Policies ('soft' or 'soft_or_permanent')
    # 3A. Centralized Soft-Delete for models with 'active' field
    if 'active' in self._fields:
        active_recs = self.filtered(lambda r: r.active)

        if active_recs:
            active_recs.with_context(tracking_disable=False).write({'active': False})

            for r in active_recs:
                if hasattr(r, 'message_post'):
                    try:
                        r.message_post(
                            body=_("Record archived (soft-deleted) by %s instead of permanent deletion.") % self.env.user.name,
                            message_type="notification"
                        )
                    except Exception:
                        pass

        _write_unlink_logs(
            self.env, self._name, snapshots,
            old_value='Record Active: True',
            new_value='Record Soft-Deleted (Archived)',
        )
        return True

    # 3B. Soft-Delete for models with boolean 'is_active' field
    if 'is_active' in self._fields and getattr(self._fields['is_active'], 'type', None) == 'boolean':
        active_recs = self.filtered(lambda r: r.is_active)
        if active_recs:
            active_recs.with_context(tracking_disable=False).write({'is_active': False})
            for r in active_recs:
                if hasattr(r, 'message_post'):
                    try:
                        r.message_post(
                            body=_("Record set to inactive (soft-deleted) by %s instead of permanent deletion.") % self.env.user.name,
                            message_type="notification"
                        )
                    except Exception:
                        pass
        _write_unlink_logs(
            self.env, self._name, snapshots,
            old_value='Record is_active: True',
            new_value='Record Soft-Deleted (Inactive)',
        )
        return True

    # 3C. Allow line-item cleanup when executed as part of parent write, cascade, or for dependent child/line models
    if _is_line_model_or_parent_ctx(self, ctx):
        res = _ORIGINAL_UNLINK(self)
        _write_unlink_logs(
            self.env, self._name, snapshots,
            old_value='Line / Child Record Exists',
            new_value='Record Permanently Deleted (Line / Cascade)',
        )
        return res

    # 3D. Soft-Delete via state / status selection ('archived', 'inactive', 'cancelled', etc.)
    state_fname, target_state = _find_soft_delete_state_field(self)
    if state_fname and target_state:
        to_update = self.filtered(lambda r: r[state_fname] != target_state)
        if to_update:
            to_update.with_context(tracking_disable=False).write({state_fname: target_state})
            for r in to_update:
                if hasattr(r, 'message_post'):
                    try:
                        r.message_post(
                            body=_("Record status changed to '%s' (archived/inactive) by %s instead of permanent deletion.") % (
                                target_state, self.env.user.name
                            ),
                            message_type="notification"
                        )
                    except Exception:
                        pass
        _write_unlink_logs(
            self.env, self._name, snapshots,
            old_value='Record Active: True',
            new_value=f"Status set to {target_state} (Soft-Deleted)",
        )
        return True

    # 3E. Soft-or-permanent fallback when no native soft-delete field exists
    if policy == 'soft_or_permanent':
        res = _ORIGINAL_UNLINK(self)
        _write_unlink_logs(
            self.env, self._name, snapshots,
            old_value='Record Exists',
            new_value='Record Permanently Deleted (No Soft-Delete Field)',
        )
        return res

    # 3F. Remaining modules under Soft Delete ('soft'): archive centrally instead of blocking deletion
    if 'audit.archived.record' in self.env:
        self.env['audit.archived.record'].sudo().archive_records(self, module_name=module_name)
        for r in self:
            if hasattr(r, 'message_post'):
                try:
                    r.message_post(
                        body=_("Record archived (soft-deleted) by %s instead of permanent deletion.") % self.env.user.name,
                        message_type="notification",
                    )
                except Exception:
                    pass
        _write_unlink_logs(
            self.env, self._name, snapshots,
            old_value='Record Active: True',
            new_value='Record Soft-Deleted (Audit Archive)',
        )
        return True

    raise UserError(_(
        "Permanent deletion is disabled by system policy for model '%s' (Module: %s). "
        "Please cancel, set to inactive, or archive instead — or allow Permanent Delete for this module/model in Audit > Configuration > Deletion Policies."
    ) % (self._description or self._name, module_name))


# ── MailThread Unlink Patch ───────────────────────────────────────────────────
# When a model inherits mail.thread and policy uses soft-delete, prevent mail.thread.unlink()
# from purging chatter messages/followers during soft delete.

_ORIGINAL_MAIL_THREAD_UNLINK = None

def _patched_mail_thread_unlink(self):
    if not self:
        return True
    ctx = self.env.context
    if (
        not ctx.get('hard_delete')
        and not ctx.get('force_unlink')
        and not self.is_transient()
        and _is_audit_installed(self.env)
        and not ctx.get('install_mode')
        and not ctx.get('module_loading')
        and not ctx.get('uninstall_mode')
        and self.env.registry.ready
        and not self._name.startswith(EXCLUDED_PREFIXES)
    ):
        policy, _source = _get_delete_policy(self.env, self._name)
        if policy == 'block':
            return _patched_unlink(self)
        if policy == 'soft' and not _is_line_model_or_parent_ctx(self, ctx):
            # Soft delete directly (active, is_active, state, or Audit Archive) and preserve chatter/messages
            return _patched_unlink(self)
        if policy == 'soft_or_permanent' and _has_soft_delete_support(self):
            return _patched_unlink(self)
    if _ORIGINAL_MAIL_THREAD_UNLINK:
        return _ORIGINAL_MAIL_THREAD_UNLINK(self)
    return _ORIGINAL_UNLINK(self)


def apply_patch():
    global _PATCHED, _ORIGINAL_MAIL_THREAD_UNLINK
    if _PATCHED:
        return
    models.BaseModel.create = _patched_create
    models.BaseModel.write  = _patched_write
    models.BaseModel.unlink = _patched_unlink
    models.BaseModel._search = _patched_search

    try:
        from odoo.addons.mail.models.mail_thread import MailThread
        if MailThread.unlink != _patched_mail_thread_unlink:
            _ORIGINAL_MAIL_THREAD_UNLINK = MailThread.unlink
            MailThread.unlink = _patched_mail_thread_unlink
    except Exception as e:
        _logger.warning('audit_trail: Could not patch MailThread.unlink: %s', e)

    _PATCHED = True
    _logger.info('audit_trail: ORM patch applied (create/write/unlink + MailThread)')


# Apply immediately when this module is imported
apply_patch()
