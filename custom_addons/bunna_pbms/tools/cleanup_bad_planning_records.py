# -*- coding: utf-8 -*-
"""Manual cleanup tool for bad PBMS planning category cards.

The same repair now runs automatically during `-u bunna_pbms` (see
models/pbms_upgrade_repair.py and data/pbms_upgrade_repair.xml). Use this
script only to preview the result or to run the repair on its own.

What it does:
  1. Finds active planning cards with no requirement lines and no plan-level data.
     - Archives an empty card if another active card exists for the same
       operating unit, cycle, category and consolidation type.
     - Archives an empty card that is already in a non-editable review state
       (for example submitted / chief_review / district_endorsed).
     - Keeps a lone empty draft card, because it may be a user's new request.
  2. Recomputes plan_manager_id and respective_chief_id on all kept active cards.
  3. Reports any kept card whose Chief stage still has no designated manager.

Valid cards (cards with lines or plan-level data) are never archived.
States and lines are never changed.

Always pass the target Odoo config file and database. There are no defaults:

Dry-run (default; rolls back):
    python tools/cleanup_bad_planning_records.py --config /path/odoo.conf --db your_db

Apply the changes:
    python tools/cleanup_bad_planning_records.py --config /path/odoo.conf --db your_db --apply

If the `odoo` package is not already importable, set the ODOO_SOURCE
environment variable to the Odoo source folder before running the script.

Before --apply, assign the PBMS Respective Chief group to the correct manager
(for example AC) if that manager does not have it yet. Otherwise some routing
fields can stay empty after recompute.
"""
import argparse
import os
import sys

ODOO_SOURCE = os.environ.get("ODOO_SOURCE")
if ODOO_SOURCE:
    sys.path.insert(0, ODOO_SOURCE)

try:
    import odoo  # noqa: E402
except ImportError:
    raise SystemExit(
        "Cannot import odoo. Run with the Odoo Python environment, or set "
        "ODOO_SOURCE to the Odoo source folder."
    )
from odoo import api, SUPERUSER_ID  # noqa: E402
from odoo.modules.registry import Registry  # noqa: E402


def label(plan):
    return "plan %s (%s / %s / cycle %s / %s)" % (
        plan.id,
        plan.request_number or "-",
        plan.category or "-",
        plan.cycle_id.id if plan.cycle_id else "-",
        plan.state,
    )


def routing_label(env, pair):
    manager_id, chief_id = pair
    users = env["res.users"].sudo()
    manager = users.browse(manager_id).login if manager_id else "-"
    chief = users.browse(chief_id).login if chief_id else "-"
    return "manager=%s respective_chief=%s" % (manager, chief)


def main():
    parser = argparse.ArgumentParser(description="Clean up bad PBMS planning category cards.")
    parser.add_argument("--config", required=True, help="Odoo config file (for example odoo.conf).")
    parser.add_argument("--db", required=True, help="Target database name.")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Commit the changes. Without this flag the script runs a dry-run and rolls back.",
    )
    args = parser.parse_args()

    if not os.path.isfile(args.config):
        raise SystemExit("Config file not found: %s" % args.config)

    odoo.tools.config.parse_config(["-c", args.config, "-d", args.db])
    registry = Registry(args.db)

    with registry.cursor() as cr:
        env = api.Environment(cr, SUPERUSER_ID, {})
        Plan = env["pbms.planning.category"]

        result = Plan._pbms_repair_planning_records(archive=args.apply)
        print("Scanning %s active planning card(s) ..." % len(result["plans"]))

        for plan, reason in result["archived"]:
            print("ARCHIVE  %s - %s" % (label(plan), reason))
        for plan, empty in result["kept"]:
            if empty:
                print("KEEP     %s - lone empty editable card" % label(plan))
            else:
                print("KEEP     %s - valid data (%s line(s))" % (label(plan), len(plan.line_ids)))

        if result["archived"]:
            heading = "Archived" if args.apply else "Archive candidates"
            count = len(result["archived"])
            print("\n%s %s card(s): %s" % (
                heading,
                count,
                ", ".join(str(plan.id) for plan, _reason in result["archived"]),
            ))

        print("\nRouting recompute on kept cards:")
        changed = len(result["routing_changed"])
        for plan, _empty in result["kept"]:
            before = result["routing_before"].get(plan.id)
            after = result["routing_after"].get(plan.id)
            if before != after:
                print(
                    "CHANGED  %s - %s -> %s"
                    % (label(plan), routing_label(env, before), routing_label(env, after))
                )
            else:
                print("UNCHANGED %s - %s" % (label(plan), routing_label(env, after)))

        print("\nRouting changes: %s card(s)." % changed)
        for plan in result["warnings"]:
            print(
                "WARN     %s - still no designated manager/chief. "
                "Check the direct manager's PBMS Respective Chief group, then rerun."
                % label(plan)
            )

        print("\nSummary: scanned=%s archived=%s kept=%s warnings=%s" % (
            len(result["plans"]),
            len(result["archived"]),
            len(result["kept"]),
            len(result["warnings"]),
        ))

        if args.apply:
            cr.commit()
            print("COMMITTED changes to database '%s'." % args.db)
        else:
            cr.rollback()
            print("DRY-RUN complete; rolled back. Add --apply to commit.")


if __name__ == "__main__":
    main()
