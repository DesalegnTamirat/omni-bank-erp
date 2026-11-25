# -*- coding: utf-8 -*-
from odoo import models, fields, api

class EmployeeProfilePhoto(models.Model):
    _name = "employee.profile.photo"
    _description = "Employee Profile Photo"

    employee_id = fields.Many2one(
        'hr.employee',
        string='Employee',
        ondelete='cascade',
        required=True,
        index=True
    )
    profile_picture = fields.Binary("Profile Image", attachment=False)

    _employee_id_uniq = models.Constraint(
        'unique(employee_id)',
        'An employee can only have one profile photo record.'
    )

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        for record, vals in zip(records, vals_list):
            if 'profile_picture' in vals and record.employee_id:
                pic = vals['profile_picture']
                record.employee_id.sudo().write({'image_1920': pic})
                if record.employee_id.user_id:
                    record.employee_id.user_id.sudo().write({'image_1920': pic})
        return records

    def write(self, vals):
        res = super().write(vals)
        if 'profile_picture' in vals:
            pic = vals['profile_picture']
            for record in self:
                if record.employee_id:
                    record.employee_id.sudo().write({'image_1920': pic})
                    if record.employee_id.user_id:
                        record.employee_id.user_id.sudo().write({'image_1920': pic})
        return res

