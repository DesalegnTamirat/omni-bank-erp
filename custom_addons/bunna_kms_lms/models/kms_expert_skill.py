# -*- coding: utf-8 -*-
from odoo import models, fields, api, _

class KmsExpertSkill(models.Model):
    """
    FR-KMS-026: Searchable Expert / Skill Taxonomy Directory
    Catalog of institutional competencies, specialized banking skills, and practice domains.
    """
    _name = 'kms.expert.skill'
    _description = 'Bank Expert Competency & Skill Domain'
    _order = 'domain_id, name'

    name = fields.Char(string='Competency / Skill Title', required=True)
    code = fields.Char(string='Code', required=True)
    
    domain_id = fields.Many2one('kms.expert.domain', string='Banking Practice Domain', required=True)

    description = fields.Text(string='Competency Description & Criteria')
    active = fields.Boolean(default=True)
    expert_count = fields.Integer(
        string='Tagged Experts Count',
        compute='_compute_expert_count',
        help='Automatically counted from Subject Matter Expert profiles tagged with this skill.',
    )

    def _compute_expert_count(self):
        for rec in self:
            rec.expert_count = self.env['kms.expert.directory'].search_count([('skill_ids', 'in', rec.id)])
