# -*- coding: utf-8 -*-
import logging

from odoo import api, fields, models, tools, SUPERUSER_ID, _
from odoo.exceptions import AccessError

_logger = logging.getLogger(__name__)

# Administrative / system configuration models blocked from direct navigation for non-authorized users
ADMIN_ONLY_MODELS = frozenset({
    # Apps and modules
    'ir.module.module',
    'ir.module.category',
    'ir.module.module.dependency',
    'ir.module.module.exclusion',

    # System configuration and code
    'ir.config_parameter',
    'res.config.settings',
    'ir.cron',
    'ir.cron.trigger',
    'ir.actions.actions',
    'ir.actions.server',
    'ir.actions.act_window',
    'ir.actions.report',
    'ir.actions.client',
    'ir.actions.act_url',
    'ir.model',
    'ir.model.fields',
    'ir.model.fields.selection',
    'ir.model.constraint',
    'ir.model.relation',
    'ir.model.data',
    'ir.default',
    'ir.sequence',
    'ir.filters',
    'ir.asset',
    'ir.exports',

    # Security and user administration (preferences uses popup action base.action_res_users_my)
    'ir.rule',
    'ir.model.access',
    'res.users',
    'res.groups',
    'res.groups.privilege',
    'res.users.apikeys',
    'res.users.log',
    'res.device',
    'res.device.log',

    # Mail and messaging internals
    'ir.mail_server',
    'fetchmail.server',
    'mail.template',
    'ir.logging',

    # Views and menus
    'ir.ui.view',
    'ir.ui.menu',

    # Integrations and Audit configuration
    'cbs.integration.config',
    'ad.ldap.service',
    'audit.module.access.policy',
    'audit.delete.policy',
    'audit.rule',
    'audit.config',
})

# Path-style URLs (/odoo/apps, /odoo/settings, /odoo/users) restricted to system administrators
ADMIN_ONLY_PATHS = frozenset({'apps', 'settings'})

# Action XML IDs explicitly exempted as user self-service dialogs even when res_model is res.users
SELF_SERVICE_ACTION_XMLIDS = frozenset({
    'base.action_res_users_my',
    'audit_trail.action_my_profile_confirmation',
})


def invalidate_module_access_cache(env):
    """Clear registry and ormcache entries when module access policies or group memberships change."""
    registry = getattr(env, 'registry', None)
    if not registry:
        return
    try:
        registry.clear_cache()
    except Exception:
        _logger.debug('audit_trail: registry.clear_cache() failed during policy invalidation', exc_info=True)


class AuditModuleAccessPolicy(models.Model):
    """
    Centralized server-side Module Access Policy configuration.
    Governs which security groups can open a module's menus, actions, and URL routes,
    without revoking underlying record-level permissions (ir.model.access / ir.rule).

    Conflict resolution:
    1. Inactive policy -> no module-level restriction added.
    2. Access Enabled = False -> denied for non-superuser users (with base/audit recovery safeguard for System Admin).
    3. Denied Groups -> ALWAYS takes precedence over Allowed Groups and implied group inheritance.
    4. Allowed Groups (when set) -> user's effective groups (all_group_ids) must intersect Allowed Groups.
    5. Menu/Action groups -> menu ancestor chain and action groups must still be satisfied.
    """
    _name = 'audit.module.access.policy'
    _description = 'Centralized Module Access Policy'
    _order = 'application desc, module_name asc'

    name = fields.Char(
        string='Module Name',
        related='module_id.shortdesc',
        store=True,
        readonly=True,
    )
    module_id = fields.Many2one(
        'ir.module.module',
        string='Module',
        required=True,
        ondelete='cascade',
        domain="[('state', '=', 'installed')]",
    )
    module_name = fields.Char(
        string='Module Technical Name',
        related='module_id.name',
        store=True,
        readonly=True,
        index=True,
    )
    application = fields.Boolean(
        string='Application',
        related='module_id.application',
        store=True,
        readonly=True,
    )
    allowed_group_ids = fields.Many2many(
        'res.groups',
        'audit_module_policy_allowed_group_rel',
        'policy_id',
        'group_id',
        string='Allowed Groups',
        help='If set, only users holding at least one of these groups (and not in Denied Groups) may open this module.',
    )
    denied_group_ids = fields.Many2many(
        'res.groups',
        'audit_module_policy_denied_group_rel',
        'policy_id',
        'group_id',
        string='Denied Groups',
        help='Users holding any of these groups are ALWAYS denied access, overriding Allowed Groups and implied groups. '
             'Avoid adding baseline groups like "Internal User" unless intentionally denying all internal staff.',
    )
    access_enabled = fields.Boolean(
        string='Access Enabled',
        default=True,
        help='Uncheck to disable module entry access across the system (System Administrators retain recovery access for base/audit_trail).',
    )
    description = fields.Text(
        string='Description',
        help='Purpose and governance notes for this module access policy.',
    )
    active = fields.Boolean(
        string='Active',
        default=True,
    )
    menu_count = fields.Integer(
        string='Menus',
        compute='_compute_menu_count',
    )

    _module_id_uniq = models.Constraint(
        'UNIQUE(module_id)',
        'Only one Module Access Policy can exist per module.',
    )

    def _compute_menu_count(self):
        mod_names = [rec.module_name for rec in self if rec.module_name]
        counts = {}
        if mod_names:
            groups = self.env['ir.model.data'].sudo().read_group(
                domain=[('module', 'in', mod_names), ('model', '=', 'ir.ui.menu')],
                fields=['module'],
                groupby=['module'],
            )
            for g in groups:
                counts[g['module']] = g.get('module_count', 0)
        for rec in self:
            rec.menu_count = counts.get(rec.module_name, 0)

    # ── Sync & UI Actions ────────────────────────────────────────────────
    @api.model
    def _sync_modules_internal(self):
        """Ensure every installed (or currently upgrading) module has a policy record."""
        installed = self.env['ir.module.module'].sudo().search([
            ('state', 'in', ('installed', 'to upgrade'))
        ])
        existing_mod_ids = set(
            self.with_context(active_test=False).sudo().search([]).mapped('module_id').ids
        )
        missing = installed.filtered(lambda m: m.id not in existing_mod_ids)
        if missing:
            vals_list = [
                {
                    'module_id': mod.id,
                    'access_enabled': True,
                    'active': True,
                }
                for mod in missing
            ]
            self.sudo().create(vals_list)
        return len(missing)

    def action_sync_modules(self):
        added = self._sync_modules_internal()
        invalidate_module_access_cache(self.env)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Modules Synchronized'),
                'message': _('%d new installed module policy record(s) synchronized.') % added,
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'reload'},
            },
        }

    def action_view_module_menus(self):
        self.ensure_one()
        menu_ids = self.env['ir.model.data'].sudo().search([
            ('module', '=', self.module_name),
            ('model', '=', 'ir.ui.menu'),
        ]).mapped('res_id')
        return {
            'type': 'ir.actions.act_window',
            'name': _('Menus Owned by %s') % (self.name or self.module_name),
            'res_model': 'ir.ui.menu',
            'view_mode': 'list,form',
            'domain': [('id', 'in', menu_ids)],
        }

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        invalidate_module_access_cache(self.env)
        return records

    def write(self, vals):
        res = super().write(vals)
        invalidate_module_access_cache(self.env)
        return res

    def unlink(self):
        res = super().unlink()
        invalidate_module_access_cache(self.env)
        return res

    # ── Fast Cached Metadata Lookups ─────────────────────────────────────
    @api.model
    @tools.ormcache()
    def _get_policy_snapshot(self):
        """
        Return cached mapping:
          {module_name: {'name': str, 'enabled': bool, 'allowed': frozenset(int), 'denied': frozenset(int)}}
        """
        policies = self.sudo().search([('active', '=', True)])
        snapshot = {}
        for pol in policies:
            if not pol.module_name:
                continue
            snapshot[pol.module_name] = {
                'name': pol.name or pol.module_name,
                'enabled': bool(pol.access_enabled),
                'allowed': frozenset(pol.allowed_group_ids.ids),
                'denied': frozenset(pol.denied_group_ids.ids),
            }
        return snapshot

    @api.model
    @tools.ormcache()
    def _get_menu_metadata_snapshot(self):
        """
        Return cached menu graph and owning modules:
          (menu_info: {menu_id: (parent_id or 0, frozenset(group_ids), module_name, complete_name)},
           action_to_menus: {'model,id': tuple(menu_id, ...)})
        """
        Imd = self.env['ir.model.data'].sudo()
        menu_mods = {}
        for row in Imd.search_read(
            [('model', '=', 'ir.ui.menu'), ('module', '!=', False)],
            ['res_id', 'module'],
        ):
            # Keep first module owner for deterministic resolution
            menu_mods.setdefault(row['res_id'], row['module'])

        Menu = self.env['ir.ui.menu'].sudo().with_context(active_test=False)
        menus = Menu.search_read([], ['id', 'parent_id', 'group_ids', 'action', 'name', 'complete_name'])
        menu_info = {}
        action_to_menus = {}
        for m in menus:
            mid = m['id']
            pid = m['parent_id'][0] if m.get('parent_id') else 0
            gids = frozenset(m.get('group_ids') or ())
            cname = m.get('complete_name') or m.get('name') or str(mid)
            menu_info[mid] = (pid, gids, menu_mods.get(mid, ''), cname)
            act = m.get('action')
            if act:
                action_to_menus.setdefault(act, []).append(mid)

        action_to_menus_frozen = {k: tuple(v) for k, v in action_to_menus.items()}
        return menu_info, action_to_menus_frozen

    @api.model
    def _resolve_owner_module(self, model_name, res_id):
        """Resolve the Odoo module that created a given record via ir.model.data."""
        if not res_id:
            return ''
        imd = self.env['ir.model.data'].sudo().search(
            [('model', '=', model_name), ('res_id', '=', int(res_id))],
            limit=1,
        )
        return imd.module or ''

    @api.model
    def _resolve_model_owner_modules(self, model_name):
        """Return tuple of modules that declare ir.model.data model_<name> or actions opening the model."""
        if not model_name:
            return ()
        Imd = self.env['ir.model.data'].sudo()
        model_rec = self.env['ir.model'].sudo().search([('model', '=', model_name)], limit=1)
        if not model_rec:
            return ()
        imds = Imd.search([('model', '=', 'ir.model'), ('res_id', '=', model_rec.id)])
        return tuple(dict.fromkeys(m for m in imds.mapped('module') if m))

    @api.model
    def get_user_effective_group_ids(self, user=None):
        """
        Return effective security group IDs including implied groups.
        In Odoo 19, res.users.all_group_ids holds direct + implied groups.
        """
        u = (user or self.env.user).sudo()
        if not u or not u.exists():
            return frozenset()
        if hasattr(u, 'all_group_ids'):
            return frozenset(u.all_group_ids.ids) | frozenset(u.group_ids.ids)
        return frozenset(u.group_ids.ids)

    # ── Core Decision Evaluators ─────────────────────────────────────────
    @api.model
    def _evaluate_policy_for_module(self, module_name, user, eff_groups, policy_snapshot=None):
        """
        Evaluate centralized module access policy for (module_name, user).
        Returns (allowed: bool, reason: str).
        """
        if not module_name:
            return True, ''

        snapshot = policy_snapshot if policy_snapshot is not None else self._get_policy_snapshot()
        pol = snapshot.get(module_name)
        if not pol:
            return True, ''

        is_sys_admin = user.has_group('base.group_system')
        mod_label = pol['name']

        # Safeguard against accidental system lockout on critical governance modules
        if not pol['enabled']:
            if module_name in ('base', 'audit_trail') and is_sys_admin:
                return True, ''
            return False, _("Module '%s' (%s) is disabled by Module Access Policy.") % (mod_label, module_name)

        # Explicit DENY ALWAYS wins over Allowed Groups and implied groups
        denied_set = pol['denied']
        if denied_set and (eff_groups & denied_set):
            return False, _("Access explicitly denied to module '%s' (%s) by Denied Groups policy.") % (
                mod_label, module_name
            )

        # Explicit ALLOWLIST check
        allowed_set = pol['allowed']
        if allowed_set and not (eff_groups & allowed_set):
            if module_name == 'audit_trail' and is_sys_admin and not denied_set:
                return True, ''
            return False, _("User lacks required Allowed Group for module '%s' (%s).") % (mod_label, module_name)

        return True, ''

    @api.model
    def check_module_access(self, module_name, user=None):
        """Public helper to verify whether a user is permitted to access module_name."""
        u = user or self.env.user
        if not u or u.id == SUPERUSER_ID:
            return True, ''
        eff_groups = self.get_user_effective_group_ids(u)
        return self._evaluate_policy_for_module(module_name, u, eff_groups)

    @api.model
    def _check_menu_chain_dict(self, menu_id, user, eff_groups, menu_info, policy_snapshot):
        """
        Walk menu -> parent_id -> root and verify BOTH ancestor group_ids AND module policies.
        Returns (allowed: bool, reason: str, failing_menu_id: int or False).
        """
        visited = set()
        cur_id = menu_id
        while cur_id and cur_id in menu_info and cur_id not in visited:
            visited.add(cur_id)
            parent_id, gids, mod_name, cname = menu_info[cur_id]
            if mod_name:
                ok, reason = self._evaluate_policy_for_module(mod_name, user, eff_groups, policy_snapshot)
                if not ok:
                    return False, reason, cur_id
            if gids and not (eff_groups & gids):
                return False, _("Menu '%s' is restricted to authorized security groups.") % cname, cur_id
            cur_id = parent_id
        return True, '', False

    @api.model
    def filter_visible_menu_ids(self, visible_ids, user=None):
        """
        Filter core visible menu IDs by enforcing:
          1) Downward ancestor group inheritance (child inherits parent menu group restrictions)
          2) Active audit.module.access.policy rules on each menu and its ancestors
        """
        u = user or self.env.user
        if not u or u.id == SUPERUSER_ID:
            return visible_ids

        eff_groups = self.get_user_effective_group_ids(u)
        policy_snapshot = self._get_policy_snapshot()
        menu_info, _action_to_menus = self._get_menu_metadata_snapshot()

        memo = {}
        filtered = set()
        for mid in visible_ids:
            if mid not in menu_info:
                filtered.add(mid)
                continue
            ok = memo.get(mid)
            if ok is None:
                ok, _reason, _fail_id = self._check_menu_chain_dict(mid, u, eff_groups, menu_info, policy_snapshot)
                memo[mid] = ok
            if ok:
                filtered.add(mid)
        return frozenset(filtered)

    @api.model
    def authorize_action(self, action_ref, user=None, menu_id=None):
        """
        Authorize opening or executing an action (by record, ID, XML ID, or URL path).
        Enforces:
          1) Path-based blocklist (apps, settings)
          2) Action's own group_ids / groups_id (using effective all_group_ids)
          3) Action's owning module access policy
          4) Linked menu ancestor chain groups & module policies (fixes un-grouped actions behind restricted menus)
          5) Admin-only model guard on act_window actions (excluding whitelisted self-service dialogs)

        Returns dict: {'allowed': bool, 'reason': str, 'module': str, 'menu_id': int|False, 'action': record|False}
        """
        u = user or self.env.user
        if not u or u.id == SUPERUSER_ID:
            return {'allowed': True, 'reason': '', 'module': '', 'menu_id': False, 'action': False}

        is_sys_admin = u.has_group('base.group_system')
        eff_groups = self.get_user_effective_group_ids(u)
        policy_snapshot = self._get_policy_snapshot()

        # 1. Resolve action record safely with sudo() for metadata inspection ONLY
        action = self._find_action_record(action_ref)
        if isinstance(action_ref, str) and action_ref.strip('/').lower() in ADMIN_ONLY_PATHS and not is_sys_admin:
            ok_base, reason_base = self._evaluate_policy_for_module('base', u, eff_groups, policy_snapshot)
            return {
                'allowed': False,
                'reason': reason_base or _("Path '/%s' is restricted to System Administrators.") % action_ref.strip('/'),
                'module': 'base',
                'menu_id': False,
                'action': action,
            }

        if not action:
            return {'allowed': True, 'reason': '', 'module': '', 'menu_id': False, 'action': False}

        concrete = self.env[action.type].sudo().browse(action.id)
        if not concrete.exists():
            return {'allowed': True, 'reason': '', 'module': '', 'menu_id': False, 'action': False}

        act_module = self._resolve_owner_module(action.type, action.id)
        xmlid = self._get_xmlid(action.type, action.id)

        # Explicit self-service dialogs remain reachable unless their owning module is hard-disabled/denied for non-system users
        if xmlid in SELF_SERVICE_ACTION_XMLIDS:
            ok, reason = self._evaluate_policy_for_module(act_module, u, eff_groups, policy_snapshot)
            if not ok and not is_sys_admin:
                return {'allowed': False, 'reason': reason, 'module': act_module, 'menu_id': False, 'action': concrete}
            return {'allowed': True, 'reason': '', 'module': act_module, 'menu_id': False, 'action': concrete}

        # 2. Action's own group restrictions (checked against all_group_ids)
        group_field = next((f for f in ('group_ids', 'groups_id') if f in concrete._fields), None)
        if group_field:
            req_groups = concrete[group_field]
            if req_groups and not (eff_groups & set(req_groups.ids)):
                return {
                    'allowed': False,
                    'reason': _("Action '%s' requires authorized security group(s).") % (concrete.name or concrete.id),
                    'module': act_module,
                    'menu_id': False,
                    'action': concrete,
                }

        # 3. Module access policy for the action's owning module
        if act_module:
            ok, reason = self._evaluate_policy_for_module(act_module, u, eff_groups, policy_snapshot)
            if not ok:
                return {'allowed': False, 'reason': reason, 'module': act_module, 'menu_id': False, 'action': concrete}

        # 4. Menu ancestor chain check (if linked to menu(s))
        menu_info, action_to_menus = self._get_menu_metadata_snapshot()
        act_key = f"{action.type},{action.id}"
        linked_menu_ids = action_to_menus.get(act_key, ())

        if menu_id and int(menu_id) in menu_info:
            ok, reason, fail_mid = self._check_menu_chain_dict(int(menu_id), u, eff_groups, menu_info, policy_snapshot)
            if not ok:
                return {
                    'allowed': False,
                    'reason': reason,
                    'module': act_module or menu_info[fail_mid][2],
                    'menu_id': fail_mid,
                    'action': concrete,
                }
        elif linked_menu_ids:
            # Action is authorized if at least ONE menu referencing it is fully authorized
            last_reason = ''
            last_fail_mid = False
            any_allowed = False
            for mid in linked_menu_ids:
                ok, reason, fail_mid = self._check_menu_chain_dict(mid, u, eff_groups, menu_info, policy_snapshot)
                if ok:
                    any_allowed = True
                    break
                last_reason = reason
                last_fail_mid = fail_mid
            if not any_allowed:
                fail_mod = menu_info.get(last_fail_mid, (0, frozenset(), '', ''))[2] if last_fail_mid else ''
                return {
                    'allowed': False,
                    'reason': last_reason or _("All menus linked to this action are restricted."),
                    'module': act_module or fail_mod,
                    'menu_id': last_fail_mid,
                    'action': concrete,
                }

        # 5. Window action model checks (preserve shared models unless action targets admin-only models)
        if action.type == 'ir.actions.act_window':
            res_model = concrete.res_model
            if res_model in ADMIN_ONLY_MODELS and not is_sys_admin:
                return {
                    'allowed': False,
                    'reason': _("Model '%s' is restricted to System Administrators.") % res_model,
                    'module': act_module,
                    'menu_id': False,
                    'action': concrete,
                }
            if res_model and res_model in self.env:
                try:
                    self.env[res_model].with_user(u).check_access('read')
                except AccessError:
                    return {
                        'allowed': False,
                        'reason': _("Read access denied on model '%s'.") % res_model,
                        'module': act_module,
                        'menu_id': False,
                        'action': concrete,
                    }

        return {'allowed': True, 'reason': '', 'module': act_module, 'menu_id': False, 'action': concrete}

    @api.model
    def check_direct_path_access(self, url_path, user=None):
        """
        Inspect direct backend URLs such as:
          /odoo/action-70
          /odoo/action-2179/hr.applicant/42
          /odoo/settings
          /odoo/apps
          /odoo/res.users/5
          /odoo/m-audit.rule
        and authorize before rendering/loading.
        """
        u = user or self.env.user
        if not u or u.id == SUPERUSER_ID:
            return {'allowed': True, 'reason': '', 'module': '', 'menu_id': False, 'action_ref': ''}

        path = (url_path or '').strip('/')
        if path.startswith('odoo/'):
            sub = path[5:]
        elif path.startswith('scoped_app/'):
            sub = path[11:]
        else:
            return {'allowed': True, 'reason': '', 'module': '', 'menu_id': False, 'action_ref': ''}

        if not sub:
            return {'allowed': True, 'reason': '', 'module': '', 'menu_id': False, 'action_ref': ''}

        segments = [s for s in sub.split('/') if s]
        is_sys_admin = u.has_group('base.group_system')
        eff_groups = self.get_user_effective_group_ids(u)
        policy_snapshot = self._get_policy_snapshot()

        # Pass 1: Authorize any explicit action-<id> or known action path slug in URL segments
        Actions = self.env['ir.actions.actions'].sudo()
        for idx, seg in enumerate(segments):
            low = seg.lower()
            if low in ADMIN_ONLY_PATHS and idx == 0:
                if not is_sys_admin:
                    return {
                        'allowed': False,
                        'reason': _("Path '/odoo/%s' is restricted to System Administrators.") % low,
                        'module': 'base',
                        'menu_id': False,
                        'action_ref': low,
                    }
                ok, reason = self._evaluate_policy_for_module('base', u, eff_groups, policy_snapshot)
                if not ok:
                    return {
                        'allowed': False,
                        'reason': reason,
                        'module': 'base',
                        'menu_id': False,
                        'action_ref': low,
                    }

            if low.startswith('action-') and low[7:].isdigit():
                aid = int(low[7:])
                res = self.authorize_action(aid, user=u)
                if not res['allowed']:
                    return {
                        'allowed': False,
                        'reason': res['reason'],
                        'module': res['module'],
                        'menu_id': res['menu_id'],
                        'action_ref': low,
                    }
            elif idx == 0 and '.' not in seg and 'path' in Actions._fields:
                slug_act = Actions.search([('path', '=', seg)], limit=1)
                if slug_act:
                    res = self.authorize_action(slug_act.id, user=u)
                    if not res['allowed']:
                        return {
                            'allowed': False,
                            'reason': res['reason'],
                            'module': res['module'],
                            'menu_id': res['menu_id'],
                            'action_ref': seg,
                        }

        # Pass 2: Direct model slug URLs (/odoo/res.users, /odoo/m-res.users/1, /odoo/audit.log)
        first_seg = segments[0]
        candidate_model = first_seg[2:] if first_seg.startswith('m-') else first_seg
        if '.' in candidate_model and candidate_model in self.env:
            if candidate_model in ADMIN_ONLY_MODELS and not is_sys_admin:
                owners = self._resolve_model_owner_modules(candidate_model)
                return {
                    'allowed': False,
                    'reason': _("Direct navigation to '%s' is restricted to Administrators.") % candidate_model,
                    'module': owners[0] if owners else 'base',
                    'menu_id': False,
                    'action_ref': candidate_model,
                }
            # Also block direct /odoo/<model> URL if every owning module of that model denies the user
            owners = self._resolve_model_owner_modules(candidate_model)
            if owners:
                active_owner_checks = [
                    self._evaluate_policy_for_module(m, u, eff_groups, policy_snapshot)
                    for m in owners
                ]
                if all(not ok for ok, _r in active_owner_checks):
                    return {
                        'allowed': False,
                        'reason': active_owner_checks[0][1],
                        'module': owners[0],
                        'menu_id': False,
                        'action_ref': candidate_model,
                    }

        return {'allowed': True, 'reason': '', 'module': '', 'menu_id': False, 'action_ref': ''}

    @api.model
    def _find_action_record(self, action_ref):
        Actions = self.env['ir.actions.actions'].sudo()
        if not action_ref:
            return False
        if hasattr(action_ref, '_name') and action_ref._name.startswith('ir.actions.'):
            return Actions.browse(action_ref.id).exists()
        if isinstance(action_ref, int) or (isinstance(action_ref, str) and action_ref.isdigit()):
            return Actions.browse(int(action_ref)).exists()
        if isinstance(action_ref, str):
            clean_ref = action_ref.strip('/')
            if '.' in clean_ref:
                rec = self.env.ref(clean_ref, raise_if_not_found=False)
                if rec and rec._name.startswith('ir.actions.'):
                    return Actions.browse(rec.id).exists()
            if 'path' in Actions._fields:
                rec = Actions.search([('path', '=', clean_ref)], limit=1)
                if rec:
                    return rec
        return False

    @api.model
    def _get_xmlid(self, model_name, res_id):
        if not model_name or not res_id:
            return ''
        imd = self.env['ir.model.data'].sudo().search(
            [('model', '=', model_name), ('res_id', '=', int(res_id))],
            limit=1,
        )
        return f"{imd.module}.{imd.name}" if imd and imd.module and imd.name else ''
