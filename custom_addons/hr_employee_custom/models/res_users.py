# -*- coding: utf-8 -*-
# Migrated from the standalone hr_contract module (models/res_users.py)
# so that hr_employee_custom no longer depends on the hr_contract module.
# Fields and logic are unchanged.

from odoo import models, fields, api, _
from odoo import api, models, SUPERUSER_ID
from odoo.exceptions import AccessDenied
from odoo.modules.registry import Registry
import logging
from .employee_profile import _clean_b64

_logger = logging.getLogger(__name__)

class User(models.Model):
    _inherit = 'res.users'

    vehicle = fields.Char(related='employee_id.vehicle')

    @property
    def SELF_READABLE_FIELDS(self):
        return super().SELF_READABLE_FIELDS + ['vehicle']

    def read(self, fields=None, load='_classic_read'):
        records = super().read(fields=fields, load=load)
        image_fields = {
            'image_1920', 'image_1024', 'image_512', 'image_256', 'image_128',
            'avatar_1920', 'avatar_1024', 'avatar_512', 'avatar_256', 'avatar_128'
        }
        requested_img_fields = [f for f in image_fields if not fields or f in fields]
        if requested_img_fields and records:
            user_ids = [r['id'] for r in records if isinstance(r, dict) and r.get('id')]
            if user_ids:
                try:
                    with self.env.cr.savepoint(flush=False):
                        self.env.cr.execute("""
                            SELECT e.user_id, p.profile_picture 
                            FROM employee_profile_photo p
                            JOIN hr_employee e ON e.id = p.employee_id
                            WHERE e.user_id = ANY(%s) 
                              AND p.profile_picture IS NOT NULL 
                              AND length(p.profile_picture) > 0
                        """, (user_ids,))
                        photos_by_user = {}
                        for uid, pic_data in self.env.cr.fetchall():
                            pic_b64 = _clean_b64(pic_data)
                            if pic_b64:
                                photos_by_user[uid] = pic_b64

                        if photos_by_user:
                            for u_dict in records:
                                if not isinstance(u_dict, dict):
                                    continue
                                uid = u_dict.get('id')
                                pic_b64 = photos_by_user.get(uid)
                                if pic_b64:
                                    for img_f in requested_img_fields:
                                        if img_f in u_dict:
                                            val = u_dict.get(img_f)
                                            is_svg = isinstance(val, str) and (val.startswith(('PHN2', 'PD94')) or '<svg' in val[:60])
                                            if not val or is_svg or img_f.startswith('avatar_') or not u_dict.get('image_1920'):
                                                u_dict[img_f] = pic_b64
                except Exception as e:
                    _logger.warning("Error loading profile pictures in read() for users: %s", e)
        return records


# ─────────────────────────────────────────────────────────────────────────
# Merged from the standalone 'operating_unit' module (OCA/operating-unit)
# so that hr_employee_custom no longer depends on a separate addon.
# Kept as its own class (rather than folded into User above) to preserve
# the original module's logic unchanged and make future diffing/upgrades
# against upstream 'operating_unit' easier.
# ─────────────────────────────────────────────────────────────────────────
class ResUsersOperatingUnit(models.Model):

    _inherit = "res.users"

    @api.model
    def operating_unit_default_get(self, uid2=False):
        if not uid2:
            uid2 = self.env.uid
        user = self.env["res.users"].browse(uid2)
        return user.default_operating_unit_id

    @api.model
    def _default_operating_unit(self):
        return self.operating_unit_default_get()

    @api.model
    def _default_operating_units(self):
        return self._default_operating_unit()

    operating_unit_ids = fields.One2many(
        comodel_name="operating.unit",
        compute="_compute_operating_unit_ids",
        inverse="_inverse_operating_unit_ids",
        string="Allowed Operating Units",
    )

    assigned_operating_unit_ids = fields.Many2many(
        comodel_name="operating.unit",
        relation="operating_unit_users_rel",
        column1="user_id",
        column2="operating_unit_id",
        string="Operating Units",
        default=lambda self: self._default_operating_units(),
    )

    default_operating_unit_id = fields.Many2one(
        comodel_name="operating.unit",
        string="Default Operating Unit",
        default=lambda self: self._default_operating_unit(),
    )

    @api.onchange("default_operating_unit_id")
    def _onchange_default_operating_unit_id(self):
        for record in self:
            if (
                record.default_operating_unit_id
                and record.default_operating_unit_id.id
                not in record.operating_unit_ids.ids
            ):
                record.operating_unit_ids |= record.default_operating_unit_id

    @api.onchange("operating_unit_ids")
    def _onchange_operating_unit_ids(self):
        for record in self:
            if (
                record.default_operating_unit_id
                and record.default_operating_unit_id.id
                not in record.operating_unit_ids.ids
            ):
                record.default_operating_unit_id = False

    @api.depends("group_ids", "assigned_operating_unit_ids")
    def _compute_operating_unit_ids(self):
        for user in self:
            if user.has_group("hr_employee_custom.group_manager_operating_unit"):
                dom = []
                if self.env.context.get("allowed_company_ids"):
                    dom = [
                        "|",
                        ("company_id", "=", False),
                        ("company_id", "in", self.env.context["allowed_company_ids"]),
                    ]
                else:
                    dom = []
                user.operating_unit_ids = self.env["operating.unit"].sudo().search(dom)
            else:
                user.operating_unit_ids = user.assigned_operating_unit_ids

    @api.model
    def default_get(self, fields):
        vals = super().default_get(fields)
        if (
            self.env["ir.config_parameter"]
            .sudo()
            .get_param("base_setup.default_user_rights", "False")
            == "True"
        ):
            default_user = self.env.ref("base.default_user")
            vals[
                "default_operating_unit_id"
            ] = default_user.default_operating_unit_id.id
            vals["operating_unit_ids"] = [(6, 0, default_user.operating_unit_ids.ids)]
        return vals

    def _inverse_operating_unit_ids(self):
        for user in self:
            user.assigned_operating_unit_ids = user.operating_unit_ids
        self.env.registry.clear_cache()

    def _ensure_default_ou_in_assigned(self):
        for user in self:
            if (
                user.default_operating_unit_id
                and user.default_operating_unit_id.id not in user.assigned_operating_unit_ids.ids
            ):
                user.sudo().with_context(_skip_default_ou_sync=True).write({
                    "assigned_operating_unit_ids": [(4, user.default_operating_unit_id.id)]
                })

    @api.model_create_multi
    def create(self, vals_list):
        users = super().create(vals_list)
        if not self.env.context.get("_skip_default_ou_sync"):
            users.filtered("default_operating_unit_id")._ensure_default_ou_in_assigned()
        return users

    def write(self, vals):
        res = super().write(vals)
        if (
            not self.env.context.get("_skip_default_ou_sync")
            and vals.get("default_operating_unit_id")
        ):
            self._ensure_default_ou_in_assigned()
        return res



class Users(models.Model):
    _inherit = 'res.users'

    def _has_valid_employee_and_contract(self):
        """
        Validates whether the user has both:
        1. An active record in hr.employee (Master Data)
        2. A valid record in hr.version (Contract Data)
        System Administrators (SUPERUSER_ID or base.group_system) are always valid.
        """
        self.ensure_one()
        if self.id == SUPERUSER_ID or self.has_group('base.group_system'):
            return True

        employee = self.env['hr.employee'].sudo().search([
            ('user_id', '=', self.id),
            ('active', '=', True),
        ], limit=1)
        if not employee:
            return False

        has_contract = self.env['hr.version'].sudo().search_count([
            ('employee_id', '=', employee.id),
            ('state', '!=', 'cancel'),
        ])
        return bool(has_contract)

    def _get_employee_validation_status(self):
        """
        Returns a dictionary indicating the status of master and contract data.
        """
        self.ensure_one()
        if self.id == SUPERUSER_ID or self.has_group('base.group_system'):
            return {'is_valid': True, 'missing_master': False, 'missing_contract': False}

        employee = self.env['hr.employee'].sudo().search([
            ('user_id', '=', self.id),
            ('active', '=', True),
        ], limit=1)
        if not employee:
            return {'is_valid': False, 'missing_master': True, 'missing_contract': True}

        has_contract = self.env['hr.version'].sudo().search_count([
            ('employee_id', '=', employee.id),
            ('state', '!=', 'cancel'),
        ])
        return {
            'is_valid': bool(has_contract),
            'missing_master': False,
            'missing_contract': not bool(has_contract),
        }

    @api.model
    def _get_login_domain(self, login):
        clean_login = (login or '').strip()
        return [('login', '=ilike', clean_login)]

    @api.model
    def _get_login_order(self):
        return 'active desc, id desc'

    def _login(self, credential, user_agent_env=None):
        # Resolve username case-insensitively to canonical registered login
        if isinstance(credential, dict) and credential.get('login'):
            raw_login = credential['login'].strip()
            matched_user = self.sudo().search([('login', '=ilike', raw_login)], order='active desc, id desc', limit=1)
            if matched_user:
                credential['login'] = matched_user.login

        try:
            return super()._login(credential, user_agent_env=user_agent_env)
        except AccessDenied:
            login = credential.get('login', '') if isinstance(credential, dict) else ''
            Ldap = self.env['res.company.ldap'].sudo()
            for conf in Ldap._get_ldap_dicts():
                entry = Ldap._authenticate(conf, login, credential.get('password'))
                if entry:
                    return {
                        'uid': Ldap._get_or_create_user(conf, login, entry),
                        'auth_method': 'ldap',
                        'mfa': 'default',
                    }
            raise

    def _check_credentials(self, credential, env):
        try:
            return super()._check_credentials(credential, env)
        except AccessDenied:
            if not (isinstance(credential, dict) and credential.get('type') == 'password' and credential.get('password')):
                raise
            env_interactive = env.get('interactive', False) if isinstance(env, dict) else False
            has_rpc_api_keys_only = hasattr(self.env.user, '_rpc_api_keys_only') and self.env.user._rpc_api_keys_only()
            passwd_allowed = env_interactive or not has_rpc_api_keys_only
            if passwd_allowed and self.env.user.active:
                Ldap = self.env['res.company.ldap'].sudo()
                for conf in Ldap._get_ldap_dicts():
                    if Ldap._authenticate(conf, self.env.user.login, credential['password']):
                        return {
                            'uid': self.env.user.id,
                            'auth_method': 'ldap',
                            'mfa': 'default',
                        }
            raise

    @api.model
    def change_password(self, old_passwd, new_passwd):
        if new_passwd:
            Ldap = self.env['res.company.ldap'].sudo()
            for conf in Ldap._get_ldap_dicts():
                changed = Ldap._change_password(conf, self.env.user.login, old_passwd, new_passwd)
                if changed:
                    self.env.user._set_empty_password()
                    return True
        return super().change_password(old_passwd, new_passwd)

    def _set_empty_password(self):
        self.flush_recordset(['password'])
        self.env.cr.execute(
            'UPDATE res_users SET password=NULL WHERE id=%s',
            (self.id,)
        )
        self.invalidate_recordset(['password'])

    @api.model
    def _register_hook(self):
        super()._register_hook()
        try:
            with self.env.cr.savepoint(flush=False):
                self.env.cr.execute("SELECT pg_try_advisory_xact_lock(hashtext('hr_emp_custom_res_users_hook'))")
                if not self.env.cr.fetchone()[0]:
                    return
                base_group = self.env.ref('base.group_user', raise_if_not_found=False)
                user_group = self.env.ref('hr_employee_custom.group_hr_employee_user', raise_if_not_found=False)
                if base_group and user_group and user_group.id not in base_group.implied_ids.ids:
                    base_group.sudo().write({'implied_ids': [(4, user_group.id)]})
        except Exception:
            pass

    role = fields.Selection(inverse='_inverse_role')

    def _inverse_role(self):
        group_admin = self.env.ref('base.group_system', raise_if_not_found=False)
        group_user = self.env.ref('base.group_user', raise_if_not_found=False)
        for user in self:
            if not user.id or not user.role:
                continue
            if user.role == 'group_system' and group_admin:
                if group_admin not in user.group_ids:
                    user.sudo().write({'group_ids': [(4, group_admin.id)]})
            elif user.role == 'group_user' and group_user:
                cmds = []
                if group_user not in user.group_ids:
                    cmds.append((4, group_user.id))
                if group_admin and group_admin in user.group_ids:
                    cmds.append((3, group_admin.id))
                if cmds:
                    user.sudo().write({'group_ids': cmds})

    @api.onchange('role')
    def _onchange_role(self):
        group_admin = self.env['res.groups'].new(origin=self.env.ref('base.group_system'))
        group_user = self.env['res.groups'].new(origin=self.env.ref('base.group_user'))
        for user in self:
            if user.role:
                groups = user.group_ids - (group_admin + group_user)
                user.group_ids = groups + (group_admin if user.role == 'group_system' else group_user)
                if not user.company_id:
                    user.company_id = self.env.company
                if not user.company_ids and user.company_id:
                    user.company_ids = user.company_id

    @api.model_create_multi
    def create(self, vals_list):
        default_company = self.env.company or self.env['res.company'].sudo().search([], limit=1)
        for vals in vals_list:
            if 'is_redirect_home' in self._fields and 'is_redirect_home' not in vals:
                vals['is_redirect_home'] = True
            if default_company:
                if not vals.get('company_id'):
                    vals['company_id'] = default_company.id
                if not vals.get('company_ids') and vals.get('company_id'):
                    vals['company_ids'] = [(4, vals['company_id'])]
        users = super().create(vals_list)
        user_group = self.env.ref('hr_employee_custom.group_hr_employee_user', raise_if_not_found=False)
        for user in users:
            if user.company_id and not user.company_ids:
                user.sudo().write({'company_ids': [(4, user.company_id.id)]})
            if user_group and user.has_group('base.group_user') and not user.has_group('hr_employee_custom.group_hr_employee_user'):
                user.sudo().write({'group_ids': [(4, user_group.id)]})
        return users

    def write(self, vals):
        res = super().write(vals)
        user_group = self.env.ref('hr_employee_custom.group_hr_employee_user', raise_if_not_found=False)
        for user in self.filtered('id'):
            if user.company_id and not user.company_ids:
                user.sudo().write({'company_ids': [(4, user.company_id.id)]})
            if user_group and ('group_ids' in vals or 'groups_id' in vals):
                if user.has_group('base.group_user') and not user.has_group('hr_employee_custom.group_hr_employee_user'):
                    user.sudo().write({'group_ids': [(4, user_group.id)]})
        return res

    def init(self):
        super().init()
        # ——Home menu ——
        # Ensure users are redirected to Home menu instead of Apps upon module install or upgrade
        try:
            with self.env.cr.savepoint(flush=False):
                self.env.cr.execute("""
                    SELECT 1 FROM information_schema.columns
                    WHERE table_name = 'res_users' AND column_name = 'is_redirect_home'
                    LIMIT 1
                """)
                if not self.env.cr.fetchone():
                    return
                self.env.cr.execute("""
                    SELECT 1 FROM res_users
                    WHERE (is_redirect_home IS NULL OR is_redirect_home = FALSE) AND action_id IS NULL
                    LIMIT 1
                """)
                if self.env.cr.fetchone():
                    self.env.cr.execute("SET LOCAL lock_timeout = '3s';")
                    self.env.cr.execute("""
                        UPDATE res_users
                        SET is_redirect_home = TRUE
                        WHERE (is_redirect_home IS NULL OR is_redirect_home = FALSE) AND action_id IS NULL
                    """)
        except Exception:
            pass
