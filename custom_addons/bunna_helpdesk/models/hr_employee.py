# -*- coding: utf-8 -*-
import logging
from odoo import api, fields, models, tools, _
from odoo.exceptions import AccessError, ValidationError

_logger = logging.getLogger(__name__)


class HrEmployee(models.Model):
    _inherit = "hr.employee"

    is_eligible_sub_service_provider = fields.Boolean(
        string="Eligible Sub-Service Provider",
        compute="_compute_is_eligible_sub_service_provider",
        search="_search_is_eligible_sub_service_provider",
        compute_sudo=True,
        help="True when this employee is listed as a Coach in an active Operating Unit's Divisions tab.",
    )

    @api.depends("active", "job_id", "default_operating_unit_id")
    def _compute_is_eligible_sub_service_provider(self):
        eligible_ids = set(self._get_helpdesk_authorized_coach_ids())
        for emp in self:
            emp.is_eligible_sub_service_provider = emp.id in eligible_ids

    @api.model
    def _search_is_eligible_sub_service_provider(self, operator, value):
        eligible_ids = self._get_helpdesk_authorized_coach_ids()
        is_true = (operator in ("=", "==") and bool(value)) or (operator in ("!=", "<>") and not bool(value))
        return [("id", "in", eligible_ids)] if is_true else [("id", "not in", eligible_ids)]

    def _get_employee_helpdesk_operating_unit_ids(self):
        """Return all Operating Unit IDs this employee belongs to or manages."""
        self.ensure_one()
        emp = self.sudo()
        ou_ids = set()
        if getattr(emp, "default_operating_unit_id", False):
            ou_ids.add(emp.default_operating_unit_id.id)
        if hasattr(emp, "operating_unit_ids") and emp.operating_unit_ids:
            ou_ids.update(emp.operating_unit_ids.ids)
        if hasattr(emp, "operating_unit_id") and emp.operating_unit_id:
            ou_ids.add(emp.operating_unit_id.id)

        user = emp.user_id
        if user:
            u_sudo = user.sudo()
            if getattr(u_sudo, "default_operating_unit_id", False):
                ou_ids.add(u_sudo.default_operating_unit_id.id)
            # Note: operating.unit.create() appends env.user (Admin uid 1/2) to ou.user_ids
            # for every unit created, so only include assigned/m2m OUs for non-system users.
            if u_sudo.id not in (1, 2):
                if hasattr(u_sudo, "assigned_operating_unit_ids") and u_sudo.assigned_operating_unit_ids:
                    ou_ids.update(u_sudo.assigned_operating_unit_ids.ids)
                if hasattr(u_sudo, "operating_unit_ids") and u_sudo.operating_unit_ids:
                    ou_ids.update(u_sudo.operating_unit_ids.ids)

        OU = self.env["operating.unit"].sudo()
        managed_ous = OU.search([("manager_id", "=", emp.id), ("active", "=", True)])
        ou_ids.update(managed_ous.ids)
        if user and user.id not in (1, 2):
            member_ous = OU.search([("user_ids", "in", user.id), ("active", "=", True)])
            ou_ids.update(member_ous.ids)

        return list(ou_ids)

    @api.model
    def _get_ou_division_coach_entries(self, operating_unit_ids=None, emp_ids=None):
        """Return active Coach rows from Operating Unit Divisions (``operating.unit.division``).

        Each entry is a dict with ``operating_unit_id``, ``coach_id``, and ``job_position_id``.
        When ``operating_unit_ids`` is given (including an empty collection), results are filtered
        strictly to those Operating Units' own Divisions tabs without child OUs or OU Managers.
        """
        if operating_unit_ids is not None:
            ou_ids = operating_unit_ids.ids if hasattr(operating_unit_ids, "ids") else list(operating_unit_ids)
            ou_ids = [int(oid) for oid in dict.fromkeys(ou_ids) if oid]
            if not ou_ids:
                return []
        else:
            ou_ids = None

        if emp_ids is not None:
            coach_filter_ids = [int(eid) for eid in dict.fromkeys(emp_ids) if eid]
            if not coach_filter_ids:
                return []
        else:
            coach_filter_ids = None

        for model_name in ("hr.employee", "operating.unit", "hr.version"):
            if model_name in self.env:
                self.env[model_name].flush_model()

        has_job_position = "job_position" in self.env["hr.employee"]._fields
        params = [
            ou_ids is None,
            ou_ids or [],
            coach_filter_ids is None,
            coach_filter_ids or [],
        ]

        if has_job_position:
            query = """
                WITH employee_unit AS (
                    SELECT
                        e.id AS emp_id,
                        e.default_operating_unit_id AS operating_unit_id,
                        COALESCE(e.job_position, v.job_id) AS job_position_id
                    FROM hr_employee e
                    LEFT JOIN hr_version v ON v.id = e.current_version_id
                    WHERE e.active IS TRUE
                      AND e.default_operating_unit_id IS NOT NULL
                    UNION
                    SELECT
                        e.id AS emp_id,
                        rel.operating_unit_id AS operating_unit_id,
                        COALESCE(e.job_position, v.job_id) AS job_position_id
                    FROM hr_employee e
                    LEFT JOIN hr_version v ON v.id = e.current_version_id
                    JOIN hr_employee_operating_unit_rel rel ON rel.hr_employee_id = e.id
                    WHERE e.active IS TRUE
                      AND e.default_operating_unit_id IS NULL
                )
                SELECT DISTINCT
                    sub.operating_unit_id,
                    coach.emp_id AS coach_id,
                    coach.job_position_id
                FROM employee_unit sub
                JOIN hr_employee se ON se.id = sub.emp_id
                JOIN employee_unit coach
                  ON coach.emp_id = se.coach_id
                 AND coach.operating_unit_id = sub.operating_unit_id
                JOIN operating_unit ou
                  ON ou.id = sub.operating_unit_id
                 AND ou.active IS TRUE
                WHERE sub.emp_id <> coach.emp_id
                  AND coach.job_position_id IS NOT NULL
                  AND (ou.manager_id IS NULL OR coach.emp_id <> ou.manager_id)
                  AND (%s OR sub.operating_unit_id = ANY(%s))
                  AND (%s OR coach.emp_id = ANY(%s))
                ORDER BY sub.operating_unit_id, coach.emp_id
            """
        else:
            query = """
                WITH employee_unit AS (
                    SELECT
                        e.id AS emp_id,
                        e.default_operating_unit_id AS operating_unit_id,
                        v.job_id AS job_position_id
                    FROM hr_employee e
                    LEFT JOIN hr_version v ON v.id = e.current_version_id
                    WHERE e.active IS TRUE
                      AND e.default_operating_unit_id IS NOT NULL
                    UNION
                    SELECT
                        e.id AS emp_id,
                        rel.operating_unit_id AS operating_unit_id,
                        v.job_id AS job_position_id
                    FROM hr_employee e
                    LEFT JOIN hr_version v ON v.id = e.current_version_id
                    JOIN hr_employee_operating_unit_rel rel ON rel.hr_employee_id = e.id
                    WHERE e.active IS TRUE
                      AND e.default_operating_unit_id IS NULL
                )
                SELECT DISTINCT
                    sub.operating_unit_id,
                    coach.emp_id AS coach_id,
                    coach.job_position_id
                FROM employee_unit sub
                JOIN hr_employee se ON se.id = sub.emp_id
                JOIN employee_unit coach
                  ON coach.emp_id = se.coach_id
                 AND coach.operating_unit_id = sub.operating_unit_id
                JOIN operating_unit ou
                  ON ou.id = sub.operating_unit_id
                 AND ou.active IS TRUE
                WHERE sub.emp_id <> coach.emp_id
                  AND coach.job_position_id IS NOT NULL
                  AND (ou.manager_id IS NULL OR coach.emp_id <> ou.manager_id)
                  AND (%s OR sub.operating_unit_id = ANY(%s))
                  AND (%s OR coach.emp_id = ANY(%s))
                ORDER BY sub.operating_unit_id, coach.emp_id
            """
        self.env.cr.execute(query, params)
        return [
            {
                "operating_unit_id": row[0],
                "coach_id": row[1],
                "job_position_id": row[2],
            }
            for row in self.env.cr.fetchall()
        ]

    def _get_default_helpdesk_service_provider_ou(self, preferred_parent_ou=None):
        """Return the active Operating Unit whose Divisions tab lists self as a Coach."""
        self.ensure_one()
        emp = self.sudo()
        OU = self.env["operating.unit"].sudo()
        entries = self._get_ou_division_coach_entries(emp_ids=[emp.id])
        ou_ids = list(dict.fromkeys(entry["operating_unit_id"] for entry in entries))
        if not ou_ids:
            return OU.browse()

        if preferred_parent_ou:
            pref_ids = set(preferred_parent_ou.ids if hasattr(preferred_parent_ou, "ids") else preferred_parent_ou)
            for oid in ou_ids:
                if oid in pref_ids:
                    return OU.browse(oid)

        def_ou = getattr(emp, "default_operating_unit_id", False)
        if def_ou and def_ou.id in ou_ids:
            return def_ou
        return OU.browse(ou_ids[0])

    @api.model
    def _get_helpdesk_authorized_coach_ids(self, operating_unit_ids=None):
        """Return sorted active Coach employee IDs listed in Operating Unit Divisions."""
        entries = self._get_ou_division_coach_entries(operating_unit_ids=operating_unit_ids)
        return sorted({entry["coach_id"] for entry in entries})

    @api.model
    def _validate_helpdesk_sub_service_provider(self, emp_or_public, operating_units=None):
        """Validate that the selected Sub-Service Provider is listed in the Operating Unit's Divisions tab."""
        if not emp_or_public:
            return
        emp_id = emp_or_public.id if hasattr(emp_or_public, "id") else int(emp_or_public)
        emp = self.env["hr.employee"].sudo().browse(emp_id).exists()
        if not emp or not emp.active:
            raise ValidationError(_("The selected Sub-Service Provider employee does not exist or is inactive."))

        ou_ids = None
        if operating_units:
            ou_ids = operating_units.ids if hasattr(operating_units, "ids") else list(operating_units)
            ou_ids = [int(oid) for oid in ou_ids if oid]

        eligible_ids = set(self._get_helpdesk_authorized_coach_ids(operating_unit_ids=ou_ids or None))
        if emp.id not in eligible_ids:
            if ou_ids:
                ou_names = ", ".join(operating_units.mapped("name")) if hasattr(operating_units, "mapped") else str(operating_units)
                raise ValidationError(_(
                    "Sub-Service Provider '%s' must be listed in the Divisions tab of Operating Unit (%s)."
                ) % (emp.name, ou_names))
            raise ValidationError(_(
                "Employee '%s' cannot be selected as a Sub-Service Provider because they are not listed as a Coach in any active Operating Unit's Divisions tab."
            ) % emp.name)

    @api.model
    def _filter_readable_public_employee_ids(self, candidate_ids):
        """Return candidate employee IDs readable by the active user on ``hr.employee.public``."""
        ids_list = [int(x) for x in dict.fromkeys(candidate_ids or []) if x]
        if not ids_list:
            return []
        if self.env.uid == 1:
            return ids_list
        try:
            pub_env = self.env["hr.employee.public"].with_env(self.env(su=False))
            readable_set = set(pub_env.search([("id", "in", ids_list)]).ids)
        except AccessError:
            return []
        return [cid for cid in ids_list if cid in readable_set]

    @api.model
    @tools.ormcache("scope_key")
    def _get_cached_authorized_coach_ids(self, scope_key):
        """Division coach ids for an OU scope, independent of the current user."""
        ids = self.sudo()._get_helpdesk_authorized_coach_ids(
            operating_unit_ids=list(scope_key) if scope_key else None,
        )
        return tuple(ids)

    @api.model
    @tools.ormcache()
    def _get_cached_all_authorized_coach_ids(self):
        """All Division coach ids across active OUs, shared by every user's record-rule evaluation."""
        return tuple(self.sudo()._get_helpdesk_authorized_coach_ids())

    @api.model
    @tools.ormcache()
    def _get_cached_assigned_ssp_employee_ids(self):
        """Saved Sub-Service Provider employee IDs on Services/OLAs/Tickets so they stay readable."""
        self.env.cr.execute(
            """
            SELECT DISTINCT sub_service_provider_id FROM helpdesk_service WHERE sub_service_provider_id IS NOT NULL
            UNION
            SELECT DISTINCT sub_service_provider_coach_id FROM helpdesk_ola WHERE sub_service_provider_coach_id IS NOT NULL
            """
        )
        return tuple(row[0] for row in self.env.cr.fetchall() if row[0])

    @api.model
    def _get_eligible_coach_records_map(self, scope_keys):
        """Return {scope_key: hr.employee.public recordset} batched across unique OU scopes."""
        EmpPub = self.env["hr.employee.public"].sudo()
        unique_keys = [tuple(k or ()) for k in dict.fromkeys(scope_keys)]
        if not unique_keys:
            return {}

        raw_by_scope = {}
        if len(unique_keys) == 1:
            sk = unique_keys[0]
            raw_by_scope[sk] = list(self._get_cached_authorized_coach_ids(sk))
        else:
            has_unscoped = any(not sk for sk in unique_keys)
            if has_unscoped:
                entries = self.sudo()._get_ou_division_coach_entries()
            else:
                all_ou_ids = sorted({oid for sk in unique_keys for oid in sk if oid})
                entries = self.sudo()._get_ou_division_coach_entries(operating_unit_ids=all_ou_ids)
            coaches_by_ou = {}
            all_coaches = set()
            for entry in entries:
                cid = entry["coach_id"]
                coaches_by_ou.setdefault(entry["operating_unit_id"], set()).add(cid)
                all_coaches.add(cid)
            all_sorted = sorted(all_coaches)
            for sk in unique_keys:
                if not sk:
                    raw_by_scope[sk] = all_sorted
                else:
                    matched = set()
                    for oid in sk:
                        matched.update(coaches_by_ou.get(oid, ()))
                    raw_by_scope[sk] = sorted(matched)

        all_candidates = [cid for ids_list in raw_by_scope.values() for cid in ids_list]
        readable_set = set(self._filter_readable_public_employee_ids(all_candidates))
        return {
            scope_key: EmpPub.browse([cid for cid in coach_ids if cid in readable_set])
            for scope_key, coach_ids in raw_by_scope.items()
        }

    @api.model
    def _get_org_chart_descendant_emp_ids(self, root_emp_ids):
        """Return active employee IDs for root_emp_ids and all indirect levels via Manager (parent_id)."""
        if not root_emp_ids:
            return []
        Emp = self.env["hr.employee"].sudo()
        root_ids = [int(eid) for eid in root_emp_ids if eid]
        if not root_ids:
            return []
        active_roots = Emp.search([("id", "in", root_ids), ("active", "=", True)]).ids
        all_ids = set(active_roots)
        frontier = list(active_roots)
        while frontier:
            children = Emp.search([
                ("active", "=", True),
                ("id", "not in", list(all_ids)),
                ("parent_id", "in", frontier),
            ])
            if not children:
                break
            all_ids.update(children.ids)
            frontier = children.ids
        return list(all_ids)

    def _is_helpdesk_coach_or_sub_service_provider(self):
        """Return True if any active employee in self is listed in Operating Unit Divisions
        or assigned as a Sub-Service Provider in Helpdesk Service/Ticket/OLA."""
        emps = self.sudo().filtered("active")
        if not emps:
            return False
        if self.env["hr.employee"].sudo()._get_ou_division_coach_entries(emp_ids=emps.ids):
            return True
        if self.env["helpdesk.service"].sudo().search([("sub_service_provider_id", "in", emps.ids)], limit=1):
            return True
        if self.env["helpdesk.ticket"].sudo().search([("sub_service_provider_coach_id", "in", emps.ids)], limit=1):
            return True
        if self.env["helpdesk.ola"].sudo().search([("sub_service_provider_coach_id", "in", emps.ids)], limit=1):
            return True
        if self.env["helpdesk.sla"].sudo().search([("sub_service_provider_coach_id", "in", emps.ids)], limit=1):
            return True
        return False

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        try:
            records._sync_employee_operating_units()
        except Exception as e:
            _logger.warning("Bunna Helpdesk: hr.employee create OU sync skipped: %s", e)
        self.env.registry.clear_cache()
        if "helpdesk.ticket.team" in self.env:
            self.env["helpdesk.ticket.team"]._invalidate_dashboard_cache()
        return records

    @api.model
    def _cleanup_dangling_sub_service_provider_refs(self, emp_ids):
        """Clear Sub-Service Provider references when employees are archived or deleted."""
        ids_list = [int(eid) for eid in (emp_ids or []) if eid]
        if not ids_list:
            return
        queries = [
            "UPDATE helpdesk_service SET sub_service_provider_id = NULL WHERE sub_service_provider_id = ANY(%s);",
            "UPDATE helpdesk_service_sub_category SET sub_service_provider_id = NULL WHERE sub_service_provider_id = ANY(%s);",
            "UPDATE helpdesk_ola SET sub_service_provider_coach_id = NULL WHERE sub_service_provider_coach_id = ANY(%s);",
            "UPDATE helpdesk_sla SET sub_service_provider_coach_id = NULL WHERE sub_service_provider_coach_id = ANY(%s);",
            "UPDATE helpdesk_ticket SET sub_service_provider_coach_id = NULL WHERE sub_service_provider_coach_id = ANY(%s);",
            "UPDATE helpdesk_ticket SET service_sub_service_provider_id = NULL WHERE service_sub_service_provider_id = ANY(%s);",
        ]
        for query in queries:
            try:
                with self.env.cr.savepoint():
                    self.env.cr.execute(query, (ids_list,))
            except Exception:
                pass

    def write(self, vals):
        res = super().write(vals)
        if any(f in vals for f in ("default_operating_unit_id", "operating_unit_id", "operating_unit_ids")):
            try:
                self._sync_employee_operating_units()
            except Exception as e:
                _logger.warning("Bunna Helpdesk: hr.employee write OU sync skipped: %s", e)
        if any(
            f in vals
            for f in (
                "coach_id",
                "parent_id",
                "user_id",
                "active",
                "default_operating_unit_id",
                "operating_unit_id",
                "operating_unit_ids",
                "job_position",
                "job_id",
                "job_title",
                "current_version_id",
            )
        ):
            self.env.registry.clear_cache()
            if "helpdesk.ticket.team" in self.env:
                self.env["helpdesk.ticket.team"]._invalidate_dashboard_cache()
        return res

    def unlink(self):
        emp_ids = list(self.ids)
        res = super().unlink()
        self._cleanup_dangling_sub_service_provider_refs(emp_ids)
        self.env.registry.clear_cache()
        if "helpdesk.ticket.team" in self.env:
            self.env["helpdesk.ticket.team"]._invalidate_dashboard_cache()
        return res

    def _sync_employee_operating_units(self):
        """When an employee is assigned an operating unit, ensure the unit and all its parents have teams synced.
        Guarded so that any failure in helpdesk synchronization never affects HR employee operations.
        """
        try:
            ous = self.mapped("default_operating_unit_id")
            if hasattr(self, "operating_unit_ids"):
                ous |= self.mapped("operating_unit_ids")
            if hasattr(self, "operating_unit_id"):
                ous |= self.mapped("operating_unit_id")

            all_units = self.env["operating.unit"]
            for ou in ous.filtered(lambda o: o.active):
                curr = ou
                visited = set()
                while curr and curr.id not in visited:
                    visited.add(curr.id)
                    all_units |= curr
                    curr = curr.parent_unit if curr.parent_unit and curr.parent_unit != curr else False
            if all_units:
                all_units._sync_helpdesk_teams()
        except Exception as e:
            _logger.warning("Bunna Helpdesk: _sync_employee_operating_units error: %s", e)


class HrVersion(models.Model):
    _inherit = "hr.version"

    def write(self, vals):
        res = super().write(vals)
        if any(f in vals for f in ("job_id", "job_title")):
            self.env.registry.clear_cache()
        return res

    def unlink(self):
        res = super().unlink()
        self.env.registry.clear_cache()
        return res


class HrEmployeePublic(models.Model):
    _inherit = "hr.employee.public"

    @api.model
    @tools.ormcache()
    def _get_helpdesk_role_selection_map(self):
        try:
            users_model = self.env["res.users"].sudo()
            if "helpdesk_role" in users_model._fields:
                sel = users_model._fields["helpdesk_role"].selection
                if isinstance(sel, (list, tuple)):
                    return dict(sel)
                return dict(users_model.fields_get(["helpdesk_role"])["helpdesk_role"].get("selection") or [])
        except Exception:
            pass
        return {}

    @api.model
    def _resolve_employee_position_label(self, emp, role_selection=None, fallback_name=True):
        """Resolve job position title for emp using hr.employee job fields or Helpdesk role."""
        pos = False
        if hasattr(emp, "job_position") and emp.job_position:
            pos = emp.job_position.name
        if not pos and emp.job_id:
            pos = emp.job_id.name
        if not pos and emp.job_title:
            pos = emp.job_title
        if not pos and hasattr(emp, "job_name") and emp.job_name:
            pos = emp.job_name
        if not pos and emp.user_id and hasattr(emp.user_id, "helpdesk_role") and emp.user_id.helpdesk_role:
            roles = role_selection if role_selection is not None else self._get_helpdesk_role_selection_map()
            pos = roles.get(emp.user_id.helpdesk_role)
        if not pos and fallback_name:
            pos = emp.name
        return (pos or "").strip()

    def _get_sub_service_provider_position_map(self):
        """Return {emp_id: position_name} for Sub-Service Provider dropdowns/fields
        using the Position (hr.job) from the Operating Unit's Divisions tab."""
        if not self:
            return {}
        Emp = self.env["hr.employee"].sudo()
        emps = Emp.browse(self.ids).exists()
        entries = Emp._get_ou_division_coach_entries(emp_ids=emps.ids)

        parent_ou_id = 0
        parent_ou_ctx = self.env.context.get("sub_service_provider_parent_ou_id")
        if parent_ou_ctx:
            try:
                parent_ou_id = int(parent_ou_ctx[0] if isinstance(parent_ou_ctx, (list, tuple)) else parent_ou_ctx)
            except (TypeError, ValueError):
                parent_ou_id = 0

        entries_by_emp_ou = {}
        entries_by_emp = {}
        job_ids = set()
        for entry in entries:
            cid = entry["coach_id"]
            oid = entry["operating_unit_id"]
            jid = entry["job_position_id"]
            if jid:
                job_ids.add(jid)
                entries_by_emp_ou.setdefault((cid, oid), jid)
                entries_by_emp.setdefault(cid, []).append((oid, jid))

        job_names = {
            job.id: job.name
            for job in self.env["hr.job"].sudo().browse(sorted(job_ids))
            if job.name
        }

        role_selection = self._get_helpdesk_role_selection_map()
        result = {}
        for emp in emps:
            job_id = entries_by_emp_ou.get((emp.id, parent_ou_id)) if parent_ou_id else False
            if not job_id:
                emp_entries = entries_by_emp.get(emp.id) or []
                def_ou = getattr(emp, "default_operating_unit_id", False)
                if def_ou:
                    for oid, jid in emp_entries:
                        if oid == def_ou.id:
                            job_id = jid
                            break
                if not job_id and emp_entries:
                    job_id = emp_entries[0][1]
            pos = job_names.get(job_id) if job_id else False
            result[emp.id] = pos or self._resolve_employee_position_label(
                emp, role_selection=role_selection, fallback_name=True
            )
        return result

    @api.depends("name", "job_id", "job_title")
    @api.depends_context("show_sub_service_provider_position", "sub_service_provider_parent_ou_id")
    def _compute_display_name(self):
        existing = self.exists()
        if existing:
            super(HrEmployeePublic, existing)._compute_display_name()
        missing = self - existing
        valid_ids = list(existing.ids)
        if missing:
            emp_fallback = self.env["hr.employee"].sudo().browse(missing.ids).exists()
            emp_name_map = {e.id: e.name for e in emp_fallback}
            for rec in missing:
                if rec.id in emp_name_map:
                    rec.display_name = emp_name_map[rec.id]
                    valid_ids.append(rec.id)
                else:
                    rec.display_name = False
        if not valid_ids or not self.env.context.get("show_sub_service_provider_position"):
            return
        pos_map = self.browse(valid_ids)._get_sub_service_provider_position_map()
        for rec in self:
            if pos_map.get(rec.id):
                rec.display_name = pos_map[rec.id]

    @api.model
    def name_search(self, name="", domain=None, operator="ilike", limit=100):
        if not self.env.context.get("show_sub_service_provider_position"):
            return super().name_search(name=name, domain=domain, operator=operator, limit=limit)
        search_domain = list(domain or [])
        if self.env.context.get("helpdesk_service_eligible_filter"):
            # Service form: eligible coaches are resolved only when the dropdown is opened,
            # not while the form loads.
            ou_ctx = self.env.context.get("sub_service_provider_parent_ou_id")
            ou_id = 0
            if ou_ctx:
                try:
                    ou_id = int(ou_ctx[0] if isinstance(ou_ctx, (list, tuple)) else ou_ctx)
                except (TypeError, ValueError):
                    ou_id = 0
            scope_key = (ou_id,) if ou_id else ()
            eligible = self.env["hr.employee"]._get_eligible_coach_records_map([scope_key]).get(scope_key)
            search_domain.append(("id", "in", eligible.ids if eligible else []))
        # Without a typed name only the first `limit` rows are shown, so never load the whole set
        records = self.search(search_domain, limit=(limit or None) if not name else None)
        pos_map = records._get_sub_service_provider_position_map()
        if name:
            needle = name.strip().lower()
            matched = self.browse([
                rec.id for rec in records
                if needle in (pos_map.get(rec.id) or rec.name or "").lower()
            ])
        else:
            matched = records
        if limit:
            matched = matched[:limit]
        return [(rec.id, pos_map.get(rec.id) or rec.display_name or rec.name) for rec in matched]
