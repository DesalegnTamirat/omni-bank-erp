# -*- coding: utf-8 -*-
from odoo import fields, models


class MergedBranch(models.Model):
    """Stores merged CBS branch/SOL mappings synced externally via API."""
    _name = 'merged.branch'
    _description = 'Merged Branch (SOL)'
    _table = 'merged_branch'
    _rec_name = 'sol_id'
    _order = 'merged_date desc, id desc'
    _log_access = False

    sol_id = fields.Char(string='SOL ID', size=8, required=True, index=True)
    sol_desc = fields.Char(string='SOL Description', size=132)
    dist_id = fields.Char(string='District ID', size=150)
    dist_name = fields.Char(string='District Name', size=132)
    merged_date = fields.Date(string='Merged Date')
    merged_to = fields.Char(string='Merged To SOL', size=8, index=True)
    to_sol_desc = fields.Char(string='To SOL Description', size=132)
    to_dist_id = fields.Char(string='To District ID', size=150)
    to_dist_name = fields.Char(string='To District Name', size=132)
    sol_cls_flg = fields.Char(string='SOL Close Flag', size=2)
    create_date = fields.Datetime(
        string='Created At',
        default=fields.Datetime.now,
        readonly=True,
    )

    def init(self):
        """Ensure unique constraint uq_merged_branch_sol exists on (sol_id, merged_to)."""
        self.env.cr.execute("""
            DO $$
            BEGIN
                IF NOT EXISTS (
                    SELECT 1 FROM pg_constraint
                    WHERE conname = 'uq_merged_branch_sol'
                      AND conrelid = 'merged_branch'::regclass
                ) THEN
                    ALTER TABLE merged_branch
                    ADD CONSTRAINT uq_merged_branch_sol UNIQUE (sol_id, merged_to);
                END IF;
            END $$;
        """)
