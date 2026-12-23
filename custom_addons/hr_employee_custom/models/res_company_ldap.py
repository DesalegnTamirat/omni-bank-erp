# Part of Odoo. See LICENSE file for full copyright and licensing details.

import logging
import socket
import time

import ldap
from ldap.filter import filter_format

from odoo import _, fields, models, tools
from odoo.exceptions import AccessDenied
from odoo.tools.misc import str2bool

_logger = logging.getLogger(__name__)

# ── Timeouts / circuit breaker ───────────────────────────────────────────────
_LDAP_CONNECT_TIMEOUT = 3      # seconds to wait for TCP connect
_LDAP_OP_TIMEOUT = 5           # seconds for bind / other operations
_LDAP_SEARCH_TIMEOUT = 10      # was 60
_LDAP_DOWN_SECONDS = 60        # skip a dead server for this long
_LDAP_DOWN_UNTIL = {}          # (host, port) -> monotonic time (per worker process)


def _ldap_key(conf):
    return (conf['ldap_server'], conf['ldap_server_port'])


def _ldap_is_down(conf):
    return _LDAP_DOWN_UNTIL.get(_ldap_key(conf), 0) > time.monotonic()


def _mark_ldap_down(conf):
    _LDAP_DOWN_UNTIL[_ldap_key(conf)] = time.monotonic() + _LDAP_DOWN_SECONDS


def _mark_ldap_up(conf):
    _LDAP_DOWN_UNTIL.pop(_ldap_key(conf), None)


def _trace(step, start):
    """Log the duration of one step and return the start time of the next."""
    now = time.monotonic()
    _logger.info("LDAPTIME %s: %.0f ms", step, (now - start) * 1000)
    return now


class LDAPWrapper:
    def __init__(self, obj):
        self.__obj__ = obj

    def passwd_s(self, *args, **kwargs):
        self.__obj__.passwd_s(*args, **kwargs)

    def search_st(self, *args, **kwargs):
        return self.__obj__.search_st(*args, **kwargs)

    def simple_bind_s(self, *args, **kwargs):
        self.__obj__.simple_bind_s(*args, **kwargs)

    def unbind(self, *args, **kwargs):
        self.__obj__.unbind(*args, **kwargs)


class CompanyLDAP(models.Model):
    _name = 'res.company.ldap'
    _description = 'Company LDAP configuration'
    _order = 'sequence, id'
    _rec_name = 'ldap_server'

    sequence = fields.Integer(string='Sequence', default=10)
    company = fields.Many2one('res.company', string='Company', required=True, ondelete='cascade')
    ldap_server = fields.Char(string='LDAP Server address', required=True, default='127.0.0.1')
    ldap_server_port = fields.Integer(string='LDAP Server port', required=True, default=389)
    ldap_binddn = fields.Char(
        string='LDAP binddn',
        help="The user account on the LDAP server that is used to query the directory. "
             "Leave empty to connect anonymously.",
    )
    ldap_password = fields.Char(
        string='LDAP password',
        help="The password of the user account on the LDAP server that is used to query the directory.",
    )
    ldap_filter = fields.Char(
        string='LDAP filter',
        required=True,
        help="""\
Filter used to look up user accounts in the LDAP database. It is an\
arbitrary LDAP filter in string representation. Any `%s` placeholder\
will be replaced by the login (identifier) provided by the user, the filter\
should contain at least one such placeholder.

The filter must result in exactly one (1) result, otherwise the login will\
be considered invalid.

Example (actual attributes depend on LDAP server and setup):

    (&(objectCategory=person)(objectClass=user)(sAMAccountName=%s))

or

    (|(mail=%s)(uid=%s))
""",
    )
    ldap_base = fields.Char(
        string='LDAP base',
        required=True,
        help="DN of the user search scope: all descendants of this base will be searched for users.",
    )
    user = fields.Many2one(
        'res.users',
        string='Template User',
        help="User to copy when creating new users",
    )
    create_user = fields.Boolean(
        string='Create User',
        default=True,
        help="Automatically create local user accounts for new users authenticating via LDAP",
    )
    ldap_tls = fields.Boolean(
        string='Use TLS',
        help="Request secure TLS/SSL encryption when connecting to the LDAP server. "
             "This option requires a server with STARTTLS enabled, "
             "otherwise all authentication attempts will fail.",
    )

    def _get_ldap_dicts(self):
        """
        Retrieve res_company_ldap resources from the database in dictionary
        format.
        :return: ldap configurations
        :rtype: list of dictionaries
        """
        res = self.sudo().search_read([('ldap_server', '!=', False)], [
            'id',
            'company',
            'ldap_server',
            'ldap_server_port',
            'ldap_binddn',
            'ldap_password',
            'ldap_filter',
            'ldap_base',
            'user',
            'create_user',
            'ldap_tls'
        ], order='sequence, id')
        return res

    def _connect(self, conf):
        """
        Connect to an LDAP server specified by an ldap
        configuration dictionary.

        :param dict conf: LDAP configuration
        :return: an LDAP object
        """
        uri = f"ldap://{conf['ldap_server']}:{conf['ldap_server_port']}"

        # OPT_NETWORK_TIMEOUT fails on Windows here, so check reachability ourselves
        try:
            socket.create_connection(
                (conf['ldap_server'], conf['ldap_server_port']),
                timeout=_LDAP_CONNECT_TIMEOUT,
            ).close()
        except OSError as e:
            raise ldap.SERVER_DOWN({'desc': str(e)})

        connection = ldap.initialize(uri)
        connection.set_option(ldap.OPT_TIMEOUT, _LDAP_OP_TIMEOUT)
        params = self.env['ir.config_parameter'].sudo()
        ldap_chase_ref_disabled = params.get_param('auth_ldap.disable_chase_ref')
        if not ldap_chase_ref_disabled:
            # Create it only when missing, so a manually set value is kept
            params.set_param('auth_ldap.disable_chase_ref', 'True')
            ldap_chase_ref_disabled = 'True'
        if str2bool(ldap_chase_ref_disabled):
            connection.set_option(ldap.OPT_REFERRALS, ldap.OPT_OFF)
        if conf['ldap_tls']:
            connection.start_tls_s()
        return LDAPWrapper(connection)

    def _get_entry(self, conf, login):
        filter_tmpl = conf['ldap_filter']
        placeholders = filter_tmpl.count('%s')
        if not placeholders:
            _logger.warning("LDAP filter %r contains no placeholder ('%%s').", filter_tmpl)

        formatted_filter = filter_format(filter_tmpl, [login] * placeholders)
        results = self._query(conf, formatted_filter)

        # Get rid of results (dn, attrs) without a dn
        results = [entry for entry in results if entry[0]]

        dn, entry = False, False
        if len(results) == 1:
            dn, _ = entry = results[0]
        return dn, entry

    def _skip_ldap_for_login(self, login):
        """Local-only accounts (default: admin) never go to LDAP.
        Configure with system parameter auth_ldap.skip_logins (comma separated)."""
        raw = self.env['ir.config_parameter'].sudo().get_param('auth_ldap.skip_logins', 'admin')
        skip = {x.strip().lower() for x in (raw or '').split(',') if x.strip()}
        return (login or '').strip().lower() in skip

    def _authenticate(self, conf, login, password):
        start = time.monotonic()
        entry = False
        try:
            entry = self._authenticate_steps(conf, login, password)
            return entry
        finally:
            _trace("TOTAL authenticate (%s)" % ("OK" if entry else "REFUSED"), start)

    def _authenticate_steps(self, conf, login, password):
        """
        Authenticate a user against the specified LDAP server.

        In order to prevent an unintended 'unauthenticated authentication',
        which is an anonymous bind with a valid dn and a blank password,
        check for empty passwords explicitly (:rfc:`4513#section-6.3.1`)
        :param dict conf: LDAP configuration
        :param login: username
        :param password: Password for the LDAP user
        :return: LDAP entry of authenticated user or False
        :rtype: dictionary of attributes
        """
        _logger.info("LDAPTRACE 1 authenticate start login=%s server=%s", login, conf['ldap_server'])
        if not password:
            _logger.info("LDAPTRACE REFUSED: empty password")
            return False
        if self._skip_ldap_for_login(login):
            _logger.info("LDAPTRACE SKIPPED: local-only login")
            return False
        if _ldap_is_down(conf):
            _logger.info('LDAP server %s is marked down, skipping authentication', conf['ldap_server'])
            return False

        dn, entry = self._get_entry(conf, login)
        if not dn:
            _logger.info("LDAPTRACE REFUSED: user not found, not unique, or search failed")
            return False
        _logger.info("LDAPTRACE 5 user found, checking password")
        start = time.monotonic()
        try:
            conn = self._connect(conf)
            conn.simple_bind_s(dn, password)
            conn.unbind()
        except ldap.INVALID_CREDENTIALS:
            _logger.info("LDAPTRACE REFUSED: wrong LDAP password")
            return False
        except (ldap.SERVER_DOWN, ldap.TIMEOUT) as e:
            _mark_ldap_down(conf)
            _logger.error('LDAP server unreachable, skipping it for %ss: %s', _LDAP_DOWN_SECONDS, e)
            return False
        except ldap.LDAPError as e:
            _logger.error('An LDAP exception occurred: %s', e)
            return False
        finally:
            _logger.info("LDAPTRACE 6 password step ended")
            _trace("user password check", start)
        return entry

    def _query(self, conf, filter, retrieve_attributes=None):
        """
        Query an LDAP server with the filter argument and scope subtree.

        Allow for all authentication methods of the simple authentication
        method:

        - authenticated bind (non-empty binddn + valid password)
        - anonymous bind (empty binddn + empty password)
        - unauthenticated authentication (non-empty binddn + empty password)

        .. seealso::
           :rfc:`4513#section-5.1` - LDAP: Simple Authentication Method.

        :param dict conf: LDAP configuration
        :param filter: valid LDAP filter
        :param list retrieve_attributes: LDAP attributes to be retrieved.
        If not specified, return all attributes.
        :return: ldap entries
        :rtype: list of tuples (dn, attrs)
        """
        results = []
        if _ldap_is_down(conf):
            _logger.info("LDAPTRACE SKIPPED: server marked down")
            return results
        start = step_start = time.monotonic()
        step = "connect"
        try:
            _logger.info("LDAPTRACE 2 connecting")
            conn = self._connect(conf)
            step_start = _trace(step, step_start)
            step = "service bind"
            ldap_password = conf['ldap_password'] or ''
            ldap_binddn = conf['ldap_binddn'] or ''
            conn.simple_bind_s(ldap_binddn, ldap_password)
            step_start = _trace(step, step_start)
            step = "search"
            results = conn.search_st(conf['ldap_base'], ldap.SCOPE_SUBTREE, filter,
                                     retrieve_attributes, timeout=_LDAP_SEARCH_TIMEOUT)
            step_start = _trace(step, step_start)
            step = "unbind"
            conn.unbind()
            _trace(step, step_start)
            step = None
            _logger.info("LDAPTRACE 4b search returned %s entries", len(results))
            _mark_ldap_up(conf)
        except ldap.INVALID_CREDENTIALS:
            _logger.error('LDAP bind failed.')
        except (ldap.SERVER_DOWN, ldap.TIMEOUT) as e:
            _mark_ldap_down(conf)
            _logger.error('LDAP server unreachable, skipping it for %ss: %s', _LDAP_DOWN_SECONDS, e)
        except ldap.LDAPError as e:
            _logger.error('An LDAP exception occurred: %s', e)
        if step:
            _trace(step + " FAILED", step_start)
        _trace("TOTAL search", start)
        return results

    def _map_ldap_attributes(self, conf, login, ldap_entry):
        """
        Compose values for a new resource of model res_users,
        based upon the retrieved ldap entry and the LDAP settings.
        :param dict conf: LDAP configuration
        :param login: the new user's login
        :param tuple ldap_entry: single LDAP result (dn, attrs)
        :return: parameters for a new resource of model res_users
        :rtype: dict
        """
        cid = conf['company'][0] if isinstance(conf.get('company'), (list, tuple)) else conf.get('company')
        if not cid and self.env.company:
            cid = self.env.company.id
        data = {
            'name': ldap_entry[1]['cn'][0].decode('utf-8') if isinstance(ldap_entry[1]['cn'][0], bytes) else ldap_entry[1]['cn'][0],
            'login': login,
            'company_id': cid,
            'company_ids': [(4, cid)] if cid else [],
        }
        group_user = self.env.ref('base.group_user', raise_if_not_found=False)
        if group_user:
            data['group_ids'] = [(4, group_user.id)]
        if hasattr(tools, 'single_email_re') and tools.single_email_re.match(login):
            data['email'] = login
        elif hasattr(tools, 'email_normalize') and tools.email_normalize(login):
            data['email'] = login
        return data

    def _get_or_create_user(self, conf, login, ldap_entry):
        """
        Retrieve an active resource of model res_users with the specified
        login. Create the user if it is not initially found.

        :param dict conf: LDAP configuration
        :param login: the user's login
        :param tuple ldap_entry: single LDAP result (dn, attrs)
        :return: res_users id
        :rtype: int
        """
        login = login.lower().strip()
        self.env.cr.execute("SELECT id, active FROM res_users WHERE lower(login)=%s", (login,))
        res = self.env.cr.fetchone()
        if res:
            if res[1]:
                return res[0]
        elif conf.get('create_user'):
            _logger.debug("Creating new Odoo user \"%s\" from LDAP", login)
            values = self._map_ldap_attributes(conf, login, ldap_entry)
            SudoUser = self.env['res.users'].sudo().with_context(no_reset_password=True)
            template_user_id = conf['user'][0] if isinstance(conf.get('user'), (list, tuple)) else conf.get('user')
            if template_user_id:
                values['active'] = True
                return SudoUser.browse(template_user_id).copy(default=values).id
            else:
                return SudoUser.create(values).id

        raise AccessDenied(_("No local user found for LDAP login and not configured to create one"))

    def _change_password(self, conf, login, old_passwd, new_passwd):
        changed = False
        if _ldap_is_down(conf):
            return False
        dn, entry = self._get_entry(conf, login)
        if not dn:
            return False
        try:
            conn = self._connect(conf)
            conn.simple_bind_s(dn, old_passwd)
            conn.passwd_s(dn, old_passwd, new_passwd)
            changed = True
            conn.unbind()
        except ldap.INVALID_CREDENTIALS:
            pass
        except (ldap.SERVER_DOWN, ldap.TIMEOUT) as e:
            _mark_ldap_down(conf)
            _logger.error('LDAP server unreachable: %s', e)
        except ldap.LDAPError as e:
            _logger.error('An LDAP exception occurred: %s', e)
        return changed
