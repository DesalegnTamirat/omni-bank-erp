# -*- coding: utf-8 -*-
from odoo import models, fields, api, _

class KmsDocumentSecurityLevel(models.Model):
    """
    FR-KMS-002 / FR-KMS-032: Configurable Security Classification
    Allows administrators in any organization to define security levels and access/download policies.
    """
    _name = 'kms.document.security.level'
    _description = 'Document Security Classification'
    _order = 'sequence, name'

    name = fields.Char(string='Classification Name', required=True, translate=True)
    code = fields.Char(string='Code', required=True)
    description = fields.Text(string='Description / Access Scope')
    sequence = fields.Integer(
        string='Display Order',
        default=10,
        help='Controls the display order in lists and dropdowns (lower numbers appear first).',
    )
    company_id = fields.Many2one('res.company', string='Company', index=True)
    default_view_only = fields.Boolean(
        string='Force View-Only by Default',
        default=False,
        help='FR-KMS-017: Documents assigned this classification automatically default to view-only.',
    )
    allow_download = fields.Boolean(
        string='Download Permitted (With Watermark/Encryption)',
        default=True,
        help='FR-KMS-013: If unchecked, downloads are blocked regardless of document flag.',
    )
    restrict_by_department = fields.Boolean(
        string='Restrict Access to Document / Allowed Departments',
        default=False,
        help='FR-KMS-010: Enforces departmental visibility restriction.',
    )
    restrict_by_branch = fields.Boolean(
        string='Restrict Access to Allowed Work Units',
        default=False,
        help='FR-KMS-010: Enforces work unit visibility restriction.',
    )
    active = fields.Boolean(string='Active', default=True)


class KmsDocumentType(models.Model):
    """
    FR-KMS-001 / Configurable Document Type
    Allows bank compliance managers to define document types
    (e.g. SOP, Policy, Manual, Guideline, Form/Template, Regulatory Content).
    """
    _name = 'kms.document.type'
    _description = 'Document Type Definition'
    _order = 'sequence, name'

    name = fields.Char(string='Document Type', required=True, translate=True)
    code = fields.Char(string='Code', required=True)
    description = fields.Text(string='Description')
    sequence = fields.Integer(
        string='Display Order',
        default=10,
        help='Controls the display order in lists and dropdowns (lower numbers appear first).',
    )
    company_id = fields.Many2one('res.company', string='Company', index=True)
    active = fields.Boolean(string='Active', default=True)


class KmsLibraryMaterialType(models.Model):
    """
    FR-KMS-005 / Configurable Digital Library Material Classification
    (e.g. E-Book / Text Book, Whitepaper / Industry Report, Research Article / Journal,
     Training Reference Guide, External Regulatory Publication).
    """
    _name = 'kms.library.material.type'
    _description = 'Digital Library Material Classification'
    _order = 'sequence, name'

    name = fields.Char(string='Classification Name', required=True, translate=True)
    code = fields.Char(string='Code', required=True)
    description = fields.Text(string='Description')
    sequence = fields.Integer(
        string='Display Order',
        default=10,
        help='Controls the display order in lists and dropdowns (lower numbers appear first).',
    )
    active = fields.Boolean(string='Active', default=True)


class LmsCourseCategory(models.Model):
    """
    FR-LMS-001 / Configurable Course Classification Category
    (e.g. Mandatory Compliance, Induction & Onboarding, Credit & Risk, Core Banking, IT Security, Leadership).
    """
    _name = 'lms.course.category'
    _description = 'LMS Course Category'
    _order = 'sequence, name'

    name = fields.Char(string='Category Name', required=True, translate=True)
    code = fields.Char(string='Code', required=True)
    description = fields.Text(string='Description / Target Scope')
    sequence = fields.Integer(
        string='Display Order',
        default=10,
        help='Controls the display order in lists and dropdowns (lower numbers appear first).',
    )
    active = fields.Boolean(string='Active', default=True)


class KmsCopCategory(models.Model):
    """
    FR-KMS-021 / Configurable Communities of Practice Category
    (e.g. Branch Operations, Credit Assessment, Digital Banking, Regulatory Compliance, Customer Experience).
    """
    _name = 'kms.cop.category'
    _description = 'Community of Practice Category'
    _order = 'sequence, name'

    name = fields.Char(string='Category Name', required=True, translate=True)
    code = fields.Char(string='Code', required=True)
    description = fields.Text(string='Scope & Objective')
    sequence = fields.Integer(
        string='Display Order',
        default=10,
        help='Controls the display order in lists and dropdowns (lower numbers appear first).',
    )
    active = fields.Boolean(string='Active', default=True)


class KmsKnowledgeCaptureType(models.Model):
    """
    FR-KMS-029 / Configurable Tacit Knowledge Capture Type
    (e.g. Structured Debrief Session, Lessons Learned Retrospective, Project Post-Mortem, Incident Review).
    """
    _name = 'kms.knowledge.capture.type'
    _description = 'Knowledge Capture Type'
    _order = 'sequence, name'

    name = fields.Char(string='Capture Type Name', required=True, translate=True)
    code = fields.Char(string='Code', required=True)
    description = fields.Text(string='Methodology & Guidelines')
    sequence = fields.Integer(
        string='Display Order',
        default=10,
        help='Controls the display order in lists and dropdowns (lower numbers appear first).',
    )
    active = fields.Boolean(string='Active', default=True)


class KmsExpertDomain(models.Model):
    """
    FR-KMS-026 / Configurable Subject Matter Expertise Domain
    (e.g. Credit Appraisal & Risk Analysis, Trade Finance & Guarantees, Treasury & FX, IFB, IT & Cybersecurity, Audit & Compliance, Legal Advisory, Talent Management).
    """
    _name = 'kms.expert.domain'
    _description = 'Subject Matter Expertise Domain'
    _order = 'sequence, name'

    name = fields.Char(string='Domain Name', required=True, translate=True)
    code = fields.Char(string='Code', required=True)
    description = fields.Text(string='Description')
    sequence = fields.Integer(
        string='Display Order',
        default=10,
        help='Controls the display order in lists and dropdowns (lower numbers appear first).',
    )
    active = fields.Boolean(string='Active', default=True)


class KmsCopThreadCategory(models.Model):
    """
    FR-KMS-031 / Configurable Discussion & Q&A Category
    (e.g. Operational Inquiry, Best Practice Sharing, Policy Interpretation Question, System Issue / Workaround, General Problem Solving).
    """
    _name = 'kms.cop.thread.category'
    _description = 'Discussion & Q&A Thread Category'
    _order = 'sequence, name'

    name = fields.Char(string='Category Name', required=True, translate=True)
    code = fields.Char(string='Code', required=True)
    description = fields.Text(string='Description / Guidelines')
    sequence = fields.Integer(
        string='Display Order',
        default=10,
        help='Controls the display order in lists and dropdowns (lower numbers appear first).',
    )
    active = fields.Boolean(string='Active', default=True)


class KmsCopThreadTag(models.Model):
    """
    FR-KMS-031 / Configurable Discussion Tags
    """
    _name = 'kms.cop.thread.tag'
    _description = 'Discussion / Q&A Tag'
    _order = 'name'

    name = fields.Char(string='Tag Name', required=True, translate=True)
    color = fields.Integer(string='Color Index', default=10)


