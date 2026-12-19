# -*- coding: utf-8 -*-
"""Automatic repair step run on every upgrade of bunna_pbms.

Fixes two kinds of production data left behind by older code:
  1. Empty planning cards left in non-editable review states (or empty
     duplicates of a valid card for the same unit/cycle/category/type).
     These are archived. Cards with valid data are never archived, and
     states / lines are never changed.
  2. Stored routing fields (plan_manager_id, respective_chief_id) on all
     remaining active cards, recomputed from the current direct-manager
     hierarchy and role groups.

The same logic backs tools/cleanup_bad_planning_records.py, so the manual
dry-run tool and the upgrade step cannot drift apart.
"""
import logging

from odoo import api, models
from odoo.tools.float_utils import float_is_zero

_logger = logging.getLogger(__name__)

PBMS_MONTH_FIELDS = tuple("m%02d" % i for i in range(1, 13))
EDITABLE_STATES = frozenset(("draft", "returned", "info_requested"))
CHIEF_STAGE_STATES = frozenset(("chief_review", "district_approved"))


class PbmsPlanningCategoryUpgradeRepair(models.Model):
    _inherit = "pbms.planning.category"

    def _pbms_plan_card_is_empty(self):
        """True only when the card has no lines and no plan-level numbers."""
        self.ensure_one()
        if self.line_ids:
            return False
        if self._pbms_has_valid_planning_data():
            return False
        for field_name in PBMS_MONTH_FIELDS + ("annual_total", "opening_balance", "prior_year_actual"):
            if not float_is_zero(self[field_name] or 0.0, precision_digits=2):
                return False
        return True

    def _pbms_plan_card_key(self):
        self.ensure_one()
        return (
            self.org_unit_id.id if self.org_unit_id else False,
            self.cycle_id.id if self.cycle_id else False,
            self.category or False,
            bool(self.is_consolidated_district_plan),
            bool(self.is_consolidated_ho_plan),
        )

    @api.model
    def _pbms_repair_planning_records(self, archive=True):
        """Scan active planning cards, archive empty bad cards, recompute routing.

        With archive=True the archive writes are applied in the current
        transaction. With archive=False the archive candidates are only
        returned (routing fields are still computed so a dry-run can show
        the changes; the caller is expected to roll back).
        """
        Plan = self.env["pbms.planning.category"].sudo().with_context(active_test=False)
        plans = Plan.search([("active", "=", True)], order="id")

        empty_map = {plan.id: plan._pbms_plan_card_is_empty() for plan in plans}
        grouped = {}
        for plan in plans:
            grouped.setdefault(plan._pbms_plan_card_key(), []).append(plan)

        to_archive = Plan.browse()
        archived = []
        kept = Plan.browse()

        for plan in plans:
            empty = empty_map[plan.id]
            same_key = grouped.get(plan._pbms_plan_card_key(), [])
            other_valid = any(
                p.id != plan.id and not empty_map.get(p.id, False) for p in same_key
            )

            if empty and other_valid:
                to_archive |= plan
                archived.append((plan, "empty duplicate of a valid card for the same unit/cycle/category"))
                continue

            if empty and plan.state not in EDITABLE_STATES:
                to_archive |= plan
                archived.append((plan, "empty card left in non-editable state %s" % plan.state))
                continue

            if empty and len(same_key) > 1:
                first = min(same_key, key=lambda p: p.id)
                if plan.id != first.id:
                    to_archive |= plan
                    archived.append((
                        plan,
                        "extra empty card; keeping oldest empty card %s" % first.id,
                    ))
                    continue

            kept |= plan

        if to_archive and archive:
            to_archive.with_context(
                bypass_plan_lock=True,
                skip_sync_category_records=True,
                skip_reviewer_check=True,
            ).write({"active": False})
            self.env.flush_all()

        routing_before = {
            plan.id: (plan.plan_manager_id.id or False, plan.respective_chief_id.id or False)
            for plan in kept
        }
        if kept:
            kept._compute_plan_routing_users()
            self.env.flush_all()
            kept.invalidate_recordset()

        routing_after = {
            plan.id: (plan.plan_manager_id.id or False, plan.respective_chief_id.id or False)
            for plan in kept
        }
        routing_changed = [
            plan for plan in kept
            if routing_before.get(plan.id) != routing_after.get(plan.id)
        ]

        warnings = []
        for plan in kept:
            chief_stage = plan.state in CHIEF_STAGE_STATES or (
                plan.category == "initiative_budget"
                and plan.state == "district_endorsed"
                and plan.chief_approver_id
                and plan.chief_approver_id.sudo()._pbms_is_deputy_chief()
                and not plan.chief_approver_id.sudo()._pbms_is_actual_chief()
            )
            if chief_stage and not plan.plan_manager_id and not plan.respective_chief_id:
                warnings.append(plan)

        return {
            "plans": plans,
            "archived": archived,
            "kept": [(plan, empty_map[plan.id]) for plan in kept],
            "routing_before": routing_before,
            "routing_after": routing_after,
            "routing_changed": routing_changed,
            "warnings": warnings,
        }

    @api.model
    def _pbms_repair_after_upgrade(self):
        """Called from data/pbms_upgrade_repair.xml on every -u bunna_pbms."""
        try:
            result = self._pbms_repair_planning_records(archive=True)
        except Exception:
            _logger.exception("PBMS upgrade repair of planning cards failed")
            return False
        _logger.info(
            "PBMS upgrade repair: scanned=%s archived=%s kept=%s routing_changed=%s warnings=%s",
            len(result["plans"]),
            len(result["archived"]),
            len(result["kept"]),
            len(result["routing_changed"]),
            len(result["warnings"]),
        )
        if result["archived"]:
            _logger.info(
                "PBMS upgrade repair archived card ids: %s",
                ", ".join(str(plan.id) for plan, _reason in result["archived"]),
            )
        for plan in result["warnings"]:
            _logger.warning(
                "PBMS upgrade repair: card %s (%s) is at a Chief stage but still has "
                "no manager/chief. Check the manager's PBMS role group.",
                plan.id,
                plan.request_number or "-",
            )
        return True
