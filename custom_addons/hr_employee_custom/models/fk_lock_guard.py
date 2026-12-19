# -*- coding: utf-8 -*-
import logging

from odoo.orm.registry import Registry

_logger = logging.getLogger(__name__)

_CONFDELTYPE_TO_ONDELETE = {
    'c': 'cascade',
    'r': 'restrict',
}

if not hasattr(Registry, '_bunna_orig_check_foreign_keys'):
    Registry._bunna_orig_check_foreign_keys = Registry.check_foreign_keys

_ORIGINAL_CHECK_FOREIGN_KEYS = Registry._bunna_orig_check_foreign_keys


def _patched_check_foreign_keys(self, cr):
    """Prevent lock-timeout churn on ``rule_group_rel_group_id_fkey``.

    In Odoo 19, ``ir.rule.groups`` declares ``ondelete='restrict'`` on
    ``(rule_group_rel, group_id)`` whereas ``res.groups.rule_groups`` defaults
    its ``column1`` FK to ``'cascade'``. During module upgrades that touch either
    model (or ``base``), Odoo repeatedly drops and recreates
    ``rule_group_rel_group_id_fkey`` between ``restrict`` and ``cascade``,
    requiring an ``ACCESS EXCLUSIVE`` lock on ``rule_group_rel`` /
    ``res_groups`` that frequently exceeds Odoo's 15s ``lock_timeout`` on
    active databases.

    If ``rule_group_rel(group_id) -> res_groups(id)`` already exists with a
    valid delete action (``cascade`` or ``restrict``), preserve it in
    ``self._foreign_keys`` so ``check_foreign_keys`` does not drop/recreate it
    unnecessarily, while still creating or fixing missing/invalid FKs normally.
    """
    fks = getattr(self, '_foreign_keys', None)
    key = ('rule_group_rel', 'group_id')
    if fks and key in fks:
        val = fks[key]
        if isinstance(val, tuple) and len(val) >= 3 and val[0] == 'res_groups' and val[1] == 'id':
            cr.execute(
                """
                SELECT fk.confdeltype
                FROM pg_constraint AS fk
                JOIN pg_class AS c1 ON fk.conrelid = c1.oid
                JOIN pg_class AS c2 ON fk.confrelid = c2.oid
                JOIN pg_attribute AS a1 ON a1.attrelid = c1.oid AND fk.conkey[1] = a1.attnum
                JOIN pg_attribute AS a2 ON a2.attrelid = c2.oid AND fk.confkey[1] = a2.attnum
                WHERE fk.contype = 'f'
                  AND c1.relname = 'rule_group_rel'
                  AND a1.attname = 'group_id'
                  AND c2.relname = 'res_groups'
                  AND a2.attname = 'id'
                  AND c1.relnamespace = current_schema::regnamespace
                LIMIT 1
                """
            )
            row = cr.fetchone()
            if row:
                confdel = row[0].decode('ascii') if isinstance(row[0], bytes) else str(row[0])
                existing_ondelete = _CONFDELTYPE_TO_ONDELETE.get(confdel)
                expected_ondelete = val[2] if isinstance(val[2], str) else str(val[2])
                if existing_ondelete and existing_ondelete != expected_ondelete.lower():
                    _logger.debug(
                        "Preserving existing rule_group_rel_group_id_fkey (%s) instead of recreating as %s.",
                        existing_ondelete, expected_ondelete,
                    )
                    fks[key] = (val[0], val[1], existing_ondelete, *val[3:])

    return _ORIGINAL_CHECK_FOREIGN_KEYS(self, cr)


Registry.check_foreign_keys = _patched_check_foreign_keys
