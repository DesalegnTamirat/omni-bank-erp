# -*- coding: utf-8 -*-
import logging
from odoo import models, fields, api, _
from odoo.exceptions import ValidationError

_logger = logging.getLogger(__name__)

class CbsIntegration(models.Model):
    _name = 'cbs.integration'
    _table = 'cbs_integration'
    _description = 'CBS Integration Credentials'
    _rec_name = 'environment'
    _order = 'environment asc, id desc'

    environment = fields.Char(
        string='Environment / Service', 
        required=True, 
        help="Identifier used by integration services, e.g., 'CBS', 'SMS', 'UAT'"
    )
    username = fields.Char(string='Username', required=True)
    password = fields.Char(
        string='Password / Token', 
        required=True,
        help="Stored encrypted in database using cbs_encode(). Enter plain password; the system will encode it automatically upon save."
    )
    endpoint = fields.Char(string='Endpoint URL', required=True)
    status = fields.Selection([
        ('true', 'Active'),
        ('false', 'Inactive'),
    ], string='Status', default='true', required=True)

    def _validate_unique_endpoint(self, endpoint, record_id=None):
        """Validate that the given endpoint is not already registered in the system.
        Normalizes trailing slashes and performs case-insensitive matching.
        """
        if not endpoint:
            return
        clean_ep = endpoint.strip().rstrip('/')
        domain = [
            '|',
            ('endpoint', '=ilike', clean_ep),
            ('endpoint', '=ilike', clean_ep + '/'),
        ]
        if record_id:
            domain = [('id', '!=', record_id)] + domain
        existing = self.search(domain, limit=1)
        if existing:
            raise ValidationError(_(
                "Endpoint '%s' already exists for service '%s'!\n"
                "Each integration endpoint URL must be unique."
            ) % (endpoint.strip(), existing.environment or 'Existing Record'))

    @api.constrains('endpoint')
    def _check_unique_endpoint(self):
        for rec in self:
            if rec.endpoint:
                self._validate_unique_endpoint(rec.endpoint, record_id=rec.id)

    def _encode_password(self, password):
        """Encrypts plain password using PostgreSQL cbs_encode(password) pgcrypto function.
        If the password already starts with 'enc:', it is kept as-is to avoid double-encoding.
        """
        if not password or password.startswith('enc:'):
            return password
        try:
            self.env.cr.execute("SELECT cbs_encode(%s)", (password,))
            res = self.env.cr.fetchone()
            if res and res[0]:
                return res[0]
        except Exception as e:
            _logger.warning("cbs_encode failed, storing as-is: %s", e)
        return password

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('endpoint'):
                vals['endpoint'] = vals['endpoint'].strip()
                self._validate_unique_endpoint(vals['endpoint'])
            if vals.get('password'):
                vals['password'] = self._encode_password(vals['password'])
        return super().create(vals_list)

    def write(self, vals):
        if vals.get('endpoint'):
            vals['endpoint'] = vals['endpoint'].strip()
            for rec in self:
                self._validate_unique_endpoint(vals['endpoint'], record_id=rec.id)
        if vals.get('password'):
            vals['password'] = self._encode_password(vals['password'])
        return super().write(vals)
