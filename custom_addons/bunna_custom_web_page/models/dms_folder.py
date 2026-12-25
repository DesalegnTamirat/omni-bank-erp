# -*- coding: utf-8 -*-
from odoo import api, models


POLICIES_FOLDER_NAME = 'Policies and Documents'


class DmsFolder(models.Model):
    _inherit = 'dms.folder'

    @api.model
    def _get_or_create_policies_folder(self):
        """Return the active 'Policies and Documents' DMS folder, creating or restoring it if absent."""
        Folder = self.sudo()
        folder = Folder.search([('name', '=ilike', POLICIES_FOLDER_NAME)], order='id asc', limit=1)
        if folder:
            return folder
        archived = Folder.with_context(active_test=False).search(
            [('name', '=ilike', POLICIES_FOLDER_NAME)], order='id asc', limit=1
        )
        if archived:
            archived.write({'active': True, 'disabled_by_folder': False})
            return archived
        return Folder.create({
            'name': POLICIES_FOLDER_NAME,
            'description': 'Official bank policies, employee guidelines, and regulatory documents published to the website portal.',
        })
