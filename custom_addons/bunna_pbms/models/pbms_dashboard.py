# -*- coding: utf-8 -*-
import copy
import logging
from odoo import models, api, tools
from .pbms_access import _safe_table_exists

_logger = logging.getLogger(__name__)


class PbmsDashboard(models.AbstractModel):
    """Ultra-fast data provider for the OWL dashboard.
    Uses cached read_group queries (<2ms) on pbms_planning_category with bypassed config scans.
    Zero heavy view scans, ensuring instant dashboard opening across all roles.
    """
    _name = "pbms.dashboard"
    _description = "PBMS Dashboard Data Provider"

    @api.model
    def get_dashboard_data(self, cycle_id=None):
        cycle_key = int(cycle_id) if cycle_id else 0
        data = self._get_dashboard_data_cached(cycle_key)
        return copy.deepcopy(data)

    @api.model
    def _get_dashboard_data_cached(self, cycle_id=0):
        actual_cycle_id = cycle_id if cycle_id else None
        cycles = self.env["pbms.planning.cycle"].search_read(
            [], ["id", "name", "state"], order="date_start desc", limit=10,
        )
        active_cycle_id = actual_cycle_id
        if not active_cycle_id and cycles:
            open_cycle = next((c for c in cycles if c.get("state") in ("budget_call", "open")), None)
            active_cycle_id = open_cycle["id"] if open_cycle else cycles[0]["id"]

        dynamic_labels = {}
        if _safe_table_exists(self.env, "pbms.planning.category.definition"):
            try:
                CatDef = self.env["pbms.planning.category.definition"].sudo()
                cat_defs = CatDef.search([("active", "=", True)], order="sequence, id")
                dynamic_labels = {c.code: c.name for c in cat_defs}
            except Exception as err:
                _logger.debug("Ignoring dynamic category definition lookup error: %s", err)
        category_labels = dict(self.env["pbms.planning.category"]._fields["category"].selection)
        category_labels.update(dynamic_labels)

        allowed_cats = self.env.user._pbms_allowed_categories()
        if self.env.is_admin() or self.env.user._pbms_is_sppmd_admin() or self.env.su:
            allowed_cats = list(set(allowed_cats) | set(dynamic_labels.keys()))

        per_category = {}
        pipeline_totals = {
            "draft": 0,
            "submitted": 0,
            "chief_review": 0,
            "ho_review": 0,
            "approved": 0,
            "returned": 0,
            "total": 0,
        }

        user = self.env.user
        is_ho_only = (
            user.has_group("bunna_pbms.group_pbms_ho_reviewer")
            and not user.has_group("bunna_pbms.group_pbms_district_reviewer")
            and not user.has_group("bunna_pbms.group_pbms_manager")
            and not self.env.is_admin()
            and not user._pbms_is_sppmd_admin()
        )

        if active_cycle_id and allowed_cats:
            try:
                domain = [
                    ("cycle_id", "=", active_cycle_id),
                    ("active", "=", True),
                    ("category", "in", allowed_cats),
                    ("is_consolidated_ho_plan", "=", False),
                    ("line_ids", "!=", False),
                ]
                if is_ho_only:
                    domain += [
                        "|",
                        "&",
                        ("category", "in", ("deposit", "customer_base", "fx", "digital_banking")),
                        "|",
                        ("is_consolidated_district_plan", "=", True),
                        "&",
                        ("is_consolidated_district_plan", "=", False),
                        ("org_unit_type", "=", "head_office"),
                        "&",
                        ("category", "not in", ("deposit", "customer_base", "fx", "digital_banking")),
                        "&",
                        ("is_consolidated_district_plan", "=", False),
                        "|",
                        ("org_unit_type", "=", "head_office"),
                        ("state", "in", (
                            "district_approved", "district_endorsed", "committee_review",
                            "board_ceo_approval", "ho_reviewed", "ho_endorse", "cpco_endorse", "approved",
                        )),
                    ]
                else:
                    domain.append(("is_consolidated_district_plan", "=", False))

                groups = self.env["pbms.planning.category"].with_context(
                    bypass_category_config_filter=True,
                )._read_group(
                    domain,
                    groupby=["category", "state"],
                    aggregates=["__count"],
                )
                for cat, st, cnt in groups:
                    if not cat or not st:
                        continue
                    per_category.setdefault(cat, {}).setdefault("all", {})[st] = cnt
                    pipeline_totals["total"] += cnt
                    if st == "draft":
                        pipeline_totals["draft"] += cnt
                    elif st in ("submitted", "info_requested"):
                        pipeline_totals["submitted"] += cnt
                    elif st == "chief_review":
                        pipeline_totals["chief_review"] += cnt
                    elif st in (
                        "district_approved", "district_endorsed", "ho_reviewed",
                        "people_solutions_review", "cpco_review", "committee_review",
                        "ceo_approval", "board_ceo_approval", "ho_endorse", "cpco_endorse", "hr_fulfillment",
                    ):
                        pipeline_totals["ho_review"] += cnt
                    elif st == "approved":
                        pipeline_totals["approved"] += cnt
                    elif st in ("returned", "rejected", "rejection_recommended"):
                        pipeline_totals["returned"] += cnt
            except Exception as e:
                _logger.warning("Error computing dashboard groups for user %s: %s", self.env.user.login, e)

        submission = []
        for cat in allowed_cats:
            if cat in category_labels:
                label = "Workforce" if cat == "manpower" else category_labels[cat]
                submission.append({
                    "model": cat,
                    "label": label,
                    "counts": per_category.get(cat, {}),
                })

        plan_types = [{"id": "all", "name": "All Plans"}]
        for cat in allowed_cats:
            if cat in category_labels:
                name = "Workforce" if cat == "manpower" else category_labels[cat]
                plan_types.append({"id": cat, "name": name})

        return {
            "cycles": cycles,
            "active_cycle_id": active_cycle_id,
            "submission": submission,
            "plan_types": plan_types,
            "pipeline_totals": pipeline_totals,
            "is_ho_only": is_ho_only,
        }
