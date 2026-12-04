# -*- coding: utf-8 -*-
import logging
import re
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
        help="True when this employee is assigned as a Coach to other active employees and is authorized with Helpdesk access rights.",
    )

    @api.depends("active", "user_id", "user_id.active", "user_id.share", "user_id.group_ids")
    def _compute_is_eligible_sub_service_provider(self):
        eligible_ids = set(self._get_helpdesk_authorized_coach_ids())
        for emp in self:
            emp.is_eligible_sub_service_provider = emp.id in eligible_ids

    @api.model
    def _search_is_eligible_sub_service_provider(self, operator, value):
        eligible_ids = self._get_helpdesk_authorized_coach_ids()
        is_true = (operator in ("=", "==") and bool(value)) or (operator in ("!=", "<>") and not bool(value))
        return [("id", "in", eligible_ids)] if is_true else [("id", "not in", eligible_ids)]

    @api.model
    def _get_ou_and_child_ids(self, operating_units):
        """Return list of operating.unit IDs including all recursive child units."""
        if not operating_units:
            return []
        ou_ids = operating_units.ids if hasattr(operating_units, "ids") else list(operating_units)
        ou_ids = [oid for oid in ou_ids if oid]
        if not ou_ids:
            return []
        OU = self.env["operating.unit"].sudo()
        all_ids = set(ou_ids)
        frontier = list(ou_ids)
        while frontier:
            children = OU.search([("parent_unit", "in", frontier), ("id", "not in", list(all_ids))])
            if not children:
                break
            all_ids.update(children.ids)
            frontier = children.ids
        return list(all_ids)

    @api.model
    @tools.ormcache()
    def _get_helpdesk_privilege_group_ids(self):
        """Return tuple of Helpdesk privilege res.groups IDs (cached in registry ormcache)."""
        Group = self.env["res.groups"].sudo()
        priv = self.env.ref("bunna_helpdesk.res_groups_privilege_helpdesk", raise_if_not_found=False)
        groups = Group.search([("privilege_id", "=", priv.id)]) if priv else Group.browse()
        own_grp = self.env.ref("bunna_helpdesk.group_helpdesk_user_own", raise_if_not_found=False)
        if own_grp:
            groups |= own_grp
        return tuple(groups.ids)

    @api.model
    def _get_helpdesk_privilege_groups(self):
        """Return res.groups belonging to the Helpdesk privilege category or base Helpdesk user group."""
        return self.env["res.groups"].sudo().browse(self._get_helpdesk_privilege_group_ids())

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
    def _normalize_org_name(self, name):
        """Normalize an Operating Unit, Department, or Job title for tolerant matching."""
        return re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).strip()

    @api.model
    def _build_hr_org_fallback_context(self):
        """Return the HR/OU org lookup maps, served from the registry cache.

        Building these maps reads every active employee, user, job, department and
        operating unit, and it used to run on every Sub-Service Provider / Service
        Provider dropdown evaluation. The result only depends on HR/OU master data
        (cleared via ``registry.clear_cache()`` on the relevant writes), and the two
        memo dicts inside it are pure functions of that data, so sharing is safe.
        """
        return self._get_cached_hr_org_context()

    @api.model
    @tools.ormcache()
    def _get_cached_hr_org_context(self):
        return self._build_hr_org_fallback_context_uncached()

    @api.model
    def _build_hr_org_fallback_context_uncached(self):
        """Precompute lightweight HR hierarchy, job title, department, and OU lookup maps
        using bulk search_read(load=None) queries so HR/OU resolution scales cleanly to large orgs."""
        Emp = self.env["hr.employee"].sudo()
        OU = self.env["operating.unit"].sudo()
        Users = self.env["res.users"].sudo()

        has_job_position = "job_position" in Emp._fields
        has_emp_def_ou = "default_operating_unit_id" in Emp._fields
        has_emp_ou_ids = "operating_unit_ids" in Emp._fields
        has_emp_ou_id = "operating_unit_id" in Emp._fields

        emp_fields = ["id", "parent_id", "coach_id", "user_id", "job_title", "job_id"]
        if has_job_position:
            emp_fields.append("job_position")
        if has_emp_def_ou:
            emp_fields.append("default_operating_unit_id")
        if has_emp_ou_ids:
            emp_fields.append("operating_unit_ids")
        if has_emp_ou_id:
            emp_fields.append("operating_unit_id")

        emp_rows = Emp.search([("active", "=", True)]).read(emp_fields, load=None)
        emp_info = {r["id"]: r for r in emp_rows}
        active_emp_ids = set(emp_info)

        bosses_by_emp = {}
        children_by_boss = {}
        leader_ids = set()
        user_to_emp_id = {}
        for r in emp_rows:
            eid = r["id"]
            pid = r["parent_id"] if r["parent_id"] in active_emp_ids and r["parent_id"] != eid else False
            cid = r["coach_id"] if r["coach_id"] in active_emp_ids and r["coach_id"] != eid else False
            bosses_by_emp[eid] = (pid, cid)
            if pid:
                leader_ids.add(pid)
                children_by_boss.setdefault(pid, set()).add(eid)
            if cid:
                leader_ids.add(cid)
                children_by_boss.setdefault(cid, set()).add(eid)
            uid = r.get("user_id")
            if uid:
                user_to_emp_id[uid] = eid

        job_names = {j["id"]: j["name"] for j in self.env["hr.job"].sudo().search([]).read(["name"], load=None)}
        job_pos_names = {}
        if has_job_position:
            pos_model = Emp._fields["job_position"].comodel_name
            job_pos_names = {p["id"]: p["name"] for p in self.env[pos_model].sudo().search([]).read(["name"], load=None)}

        leaders_by_title = {}
        for lid in leader_ids:
            r = emp_info.get(lid)
            if not r:
                continue
            raw_titles = [
                r.get("job_title"),
                job_names.get(r["job_id"]) if r.get("job_id") else False,
                job_pos_names.get(r["job_position"]) if has_job_position and r.get("job_position") else False,
            ]
            for raw in raw_titles:
                norm = self._normalize_org_name(raw)
                if norm:
                    leaders_by_title.setdefault(norm, set()).add(lid)

        dept_managers_by_name = {}
        if "hr.department" in self.env:
            for dept in self.env["hr.department"].sudo().search(
                [("active", "=", True), ("manager_id", "!=", False)]
            ).read(["name", "manager_id"], load=None):
                mid = dept.get("manager_id")
                if mid in active_emp_ids:
                    norm = self._normalize_org_name(dept.get("name"))
                    if norm:
                        dept_managers_by_name.setdefault(norm, set()).add(mid)

        u_fields = ["id", "active", "share"]
        has_u_def_ou = "default_operating_unit_id" in Users._fields
        has_u_ass_ous = "assigned_operating_unit_ids" in Users._fields
        has_u_ous = "operating_unit_ids" in Users._fields
        if has_u_def_ou:
            u_fields.append("default_operating_unit_id")
        if has_u_ass_ous:
            u_fields.append("assigned_operating_unit_ids")
        if has_u_ous:
            u_fields.append("operating_unit_ids")

        user_info = {}
        if user_to_emp_id:
            for ur in Users.search([("active", "=", True), ("id", "in", list(user_to_emp_id))]).read(u_fields, load=None):
                user_info[ur["id"]] = ur

        emp_ids_by_ou = {}
        ous_by_emp_id = {}

        def _link_emp_ou(eid, oid):
            emp_ids_by_ou.setdefault(oid, set()).add(eid)
            ous_by_emp_id.setdefault(eid, set()).add(oid)

        for r in emp_rows:
            eid = r["id"]
            if has_emp_def_ou and r.get("default_operating_unit_id"):
                _link_emp_ou(eid, r["default_operating_unit_id"])
            if has_emp_ou_ids and r.get("operating_unit_ids"):
                for oid in r["operating_unit_ids"]:
                    _link_emp_ou(eid, oid)
            if has_emp_ou_id and r.get("operating_unit_id"):
                _link_emp_ou(eid, r["operating_unit_id"])
            uid = r.get("user_id")
            ur = user_info.get(uid) if uid else None
            if ur:
                if has_u_def_ou and ur.get("default_operating_unit_id"):
                    _link_emp_ou(eid, ur["default_operating_unit_id"])
                if uid not in (1, 2):
                    if has_u_ass_ous and ur.get("assigned_operating_unit_ids"):
                        for oid in ur["assigned_operating_unit_ids"]:
                            _link_emp_ou(eid, oid)
                    if has_u_ous and ur.get("operating_unit_ids"):
                        for oid in ur["operating_unit_ids"]:
                            _link_emp_ou(eid, oid)

        ou_rows = OU.search([("active", "=", True)], order="id asc").read(
            ["id", "name", "manager_id", "parent_unit", "user_ids"], load=None
        )
        ou_info = {}
        ou_ids_ordered = []
        explicit_mgr_ous = {}
        child_ous_map = {}
        parent_unit_by_ou = {}
        for orow in ou_rows:
            oid = orow["id"]
            ou_info[oid] = orow
            ou_ids_ordered.append(oid)
            mgr_id = orow.get("manager_id")
            if mgr_id in active_emp_ids:
                explicit_mgr_ous.setdefault(mgr_id, set()).add(oid)
            else:
                orow["manager_id"] = False
        for orow in ou_rows:
            oid = orow["id"]
            puid = orow.get("parent_unit")
            if puid in ou_info:
                parent_unit_by_ou[oid] = puid
                child_ous_map.setdefault(puid, []).append(oid)
            for uid in orow.get("user_ids") or ():
                if uid not in (1, 2):
                    eid = user_to_emp_id.get(uid)
                    if eid and eid in active_emp_ids:
                        _link_emp_ou(eid, oid)

        child_leaders_by_boss = {}
        for lid in leader_ids:
            pid, cid = bosses_by_emp.get(lid, (False, False))
            for bid in (pid, cid):
                if bid and bid != lid and bid in active_emp_ids:
                    child_leaders_by_boss.setdefault(bid, set()).add(lid)

        return {
            "emp_info": emp_info,
            "active_emp_ids": active_emp_ids,
            "bosses_by_emp": bosses_by_emp,
            "children_by_boss": children_by_boss,
            "user_info": user_info,
            "ou_info": ou_info,
            "ou_ids_ordered": ou_ids_ordered,
            "parent_unit_by_ou": parent_unit_by_ou,
            "leader_ids": leader_ids,
            "leaders_by_title": leaders_by_title,
            "dept_managers_by_name": dept_managers_by_name,
            "emp_ids_by_ou": emp_ids_by_ou,
            "ous_by_emp_id": ous_by_emp_id,
            "explicit_mgr_ous": explicit_mgr_ous,
            "child_ous_map": child_ous_map,
            "child_leaders_by_boss": child_leaders_by_boss,
            "ou_descendants_cache": {},
            "resolved_cache": {},
        }

    @api.model
    def _ctx_get_ou_and_child_ids(self, ctx, start_ou_ids):
        """Return set of Operating Unit IDs including all recursive active child units using ctx."""
        cache = ctx["ou_descendants_cache"]
        if len(start_ou_ids) == 1 and start_ou_ids[0] in cache:
            return cache[start_ou_ids[0]]
        child_map = ctx["child_ous_map"]
        all_ids = {oid for oid in start_ou_ids if oid in ctx["ou_info"]}
        frontier = list(all_ids)
        while frontier:
            nxt = []
            for oid in frontier:
                for coid in child_map.get(oid, ()):
                    if coid not in all_ids:
                        all_ids.add(coid)
                        nxt.append(coid)
            frontier = nxt
        if len(start_ou_ids) == 1:
            cache[start_ou_ids[0]] = all_ids
        return all_ids

    @api.model
    def _resolve_single_ou_root_managers(self, ou, ctx=None, visited_ous=None, allow_child_fallback=True):
        """Resolve (root_manager_ids_set, include_roots_in_descendants) for one Operating Unit.
        Uses explicit operating.unit.manager_id when set; otherwise falls back to HR job title /
        department manager matching ou.name, topmost HR leaders inside ou, or child OU managers."""
        oid = ou if isinstance(ou, int) else (ou.id if ou else 0)
        if not oid:
            return set(), False
        if ctx is None:
            if not isinstance(ou, int):
                ou_sudo = ou.sudo()
                if not ou_sudo.active:
                    return set(), False
                if ou_sudo.manager_id and ou_sudo.manager_id.active:
                    return {ou_sudo.manager_id.id}, False
            ctx = self._build_hr_org_fallback_context()

        ou_data = ctx["ou_info"].get(oid)
        if not ou_data:
            return set(), False
        if ou_data["manager_id"]:
            return {ou_data["manager_id"]}, False

        cache_key = (oid, allow_child_fallback)
        if cache_key in ctx["resolved_cache"]:
            return ctx["resolved_cache"][cache_key]

        visited_ous = set(visited_ous or ()) | {oid}
        bosses_by_emp = ctx["bosses_by_emp"]
        leader_ids = ctx["leader_ids"]
        ou_members = ctx["emp_ids_by_ou"].get(oid, set())

        # Tier 1: Match active HR leaders/department managers whose job title/position or department matches ou.name
        norm_ou = self._normalize_org_name(ou_data["name"])
        if norm_ou:
            title_matches = set(ctx["leaders_by_title"].get(norm_ou, ()))
            dept_matches = set(ctx["dept_managers_by_name"].get(norm_ou, ())) & leader_ids
            candidates = title_matches | dept_matches
            if candidates:
                in_ou = candidates & ou_members
                resolved = in_ou or candidates
                ctx["resolved_cache"][cache_key] = (resolved, False)
                return resolved, False

        # Tier 2: Topmost HR leader(s) belonging directly to this Operating Unit
        ou_leaders = ou_members & leader_ids
        if ou_leaders:
            topmost = set()
            for lid in ou_leaders:
                has_boss_in_ou = False
                seen = {lid}
                frontier = [lid]
                while frontier and not has_boss_in_ou:
                    next_frontier = []
                    for nid in frontier:
                        pid, cid = bosses_by_emp.get(nid, (False, False))
                        for bid in (pid, cid):
                            if bid and bid not in seen:
                                if bid in ou_leaders:
                                    has_boss_in_ou = True
                                    break
                                seen.add(bid)
                                next_frontier.append(bid)
                        if has_boss_in_ou:
                            break
                    frontier = next_frontier
                if not has_boss_in_ou:
                    topmost.add(lid)

            if len(topmost) >= 2:
                shared_boss_ids = set()
                for lid in topmost:
                    pid, cid = bosses_by_emp.get(lid, (False, False))
                    bid = pid or cid
                    if not bid:
                        shared_boss_ids = set()
                        break
                    shared_boss_ids.add(bid)
                    if len(shared_boss_ids) > 1:
                        break
                if len(shared_boss_ids) == 1:
                    shared_boss_id = next(iter(shared_boss_ids))
                    if not (ctx["explicit_mgr_ous"].get(shared_boss_id, set()) - {oid}):
                        ou_and_children = self._ctx_get_ou_and_child_ids(ctx, [oid])
                        sub_leaders = ctx["child_leaders_by_boss"].get(shared_boss_id, set())
                        sub_ous = set()
                        for slid in sub_leaders:
                            sub_ous |= ctx["ous_by_emp_id"].get(slid, set())
                        if sub_ous and sub_ous.issubset(ou_and_children):
                            ctx["resolved_cache"][cache_key] = ({shared_boss_id}, False)
                            return {shared_boss_id}, False

            if topmost:
                ctx["resolved_cache"][cache_key] = (topmost, False)
                return topmost, False

        # Tier 3: Child OUs fallback when an upper OU has no explicit manager or direct HR leaders
        if allow_child_fallback:
            child_roots = set()
            for child_oid in ctx["child_ous_map"].get(oid, ()):
                if child_oid in visited_ous:
                    continue
                c_roots, _c_inc = self._resolve_single_ou_root_managers(
                    child_oid, ctx=ctx, visited_ous=visited_ous, allow_child_fallback=True
                )
                child_roots.update(c_roots)
            if child_roots:
                ctx["resolved_cache"][cache_key] = (child_roots, True)
                return child_roots, True

        ctx["resolved_cache"][cache_key] = (set(), False)
        return set(), False

    @api.model
    def _get_child_ou_manager_ids(self, operating_units=None, org_ctx=None):
        """Return active employee IDs who are resolved Managers/Heads of strict child
        Operating Units under operating_units (or of any active OU with a parent_unit when omitted)."""
        ctx = org_ctx if org_ctx is not None else self._build_hr_org_fallback_context()
        if operating_units is not None:
            ou_ids = operating_units.ids if hasattr(operating_units, "ids") else list(operating_units)
            ou_ids = [int(oid) for oid in ou_ids if oid]
            if not ou_ids:
                return set()
            all_scope_ids = self._ctx_get_ou_and_child_ids(ctx, ou_ids)
            child_ou_ids = sorted(all_scope_ids - set(ou_ids))
        else:
            child_ou_ids = [oid for oid in ctx["ou_ids_ordered"] if oid in ctx["parent_unit_by_ou"]]

        if not child_ou_ids:
            return set()

        mgr_ids = set()
        for coid in child_ou_ids:
            c_roots, _c_inc = self._resolve_single_ou_root_managers(coid, ctx=ctx, allow_child_fallback=False)
            mgr_ids.update(c_roots)
        return mgr_ids

    @api.model
    def _get_ou_manager_subordinate_scope(self, operating_units, org_ctx=None):
        """Given selected Operating Unit(s), return (eligible_descendant_ids, blocked_upper_ids).
        Walks strictly downward via parent_id or coach_id from each selected OU's Manager
        (falling back to HR Org Chart / Job Title / OU Hierarchy resolution when manager_id is empty,
        and excluding the OU Manager(s) themselves, parent OU Managers, and managers above them)."""
        if not operating_units:
            return set(), set()
        ou_ids = operating_units.ids if hasattr(operating_units, "ids") else list(operating_units)
        ou_ids = [int(oid) for oid in ou_ids if oid]
        if not ou_ids:
            return set(), set()

        ctx = org_ctx if org_ctx is not None else self._build_hr_org_fallback_context()
        selected_ou_ids = [oid for oid in ou_ids if oid in ctx["ou_info"]]
        if not selected_ou_ids:
            return set(), set()

        excluded_root_ids = set()
        included_root_ids = set()
        for oid in selected_ou_ids:
            r_ids, include_roots = self._resolve_single_ou_root_managers(oid, ctx=ctx)
            if include_roots:
                included_root_ids.update(r_ids)
            else:
                excluded_root_ids.update(r_ids)

        all_root_ids = excluded_root_ids | included_root_ids
        if not all_root_ids:
            return set(), set()

        blocked_upper_ids = set()
        parent_map = ctx["parent_unit_by_ou"]
        frontier_ous = list(selected_ou_ids)
        visited_ous = set(selected_ou_ids)
        while frontier_ous:
            next_parents = []
            for oid in frontier_ous:
                pou_id = parent_map.get(oid)
                if pou_id and pou_id not in visited_ous:
                    visited_ous.add(pou_id)
                    next_parents.append(pou_id)
            if not next_parents:
                break
            for pou_id in next_parents:
                p_roots, _p_inc = self._resolve_single_ou_root_managers(pou_id, ctx=ctx, allow_child_fallback=False)
                for pmgr_id in p_roots:
                    if pmgr_id not in all_root_ids:
                        blocked_upper_ids.add(pmgr_id)
            frontier_ous = next_parents

        bosses_by_emp = ctx["bosses_by_emp"]
        for mgr_id in all_root_ids:
            pid, cid = bosses_by_emp.get(mgr_id, (False, False))
            for boss_id in (pid, cid):
                if boss_id and boss_id not in all_root_ids:
                    blocked_upper_ids.add(boss_id)

        excluded_ids = excluded_root_ids | blocked_upper_ids
        child_ou_mgr_ids = self._get_child_ou_manager_ids(selected_ou_ids, org_ctx=ctx) - excluded_ids
        seed_ids = (all_root_ids | child_ou_mgr_ids) - blocked_upper_ids
        visited = set(all_root_ids) | blocked_upper_ids | child_ou_mgr_ids
        frontier = sorted(seed_ids)
        descendants = (included_root_ids | child_ou_mgr_ids) - excluded_ids

        children_by_boss = ctx["children_by_boss"]
        while frontier:
            next_frontier = []
            for fid in frontier:
                for ch_id in children_by_boss.get(fid, ()):
                    if ch_id not in visited:
                        visited.add(ch_id)
                        descendants.add(ch_id)
                        next_frontier.append(ch_id)
            frontier = next_frontier

        return descendants, excluded_ids

    def _get_default_helpdesk_service_provider_ou(self, preferred_parent_ou=None, org_ctx=None):
        """Return the nearest active Operating Unit whose Manager sits above self
        via parent_id or coach_id so self is a valid Sub-Service Provider for that OU."""
        self.ensure_one()
        emp = self.sudo()
        OU = self.env["operating.unit"].sudo()
        ctx = org_ctx if org_ctx is not None else self._build_hr_org_fallback_context()

        preferred_scope_ids = set()
        if preferred_parent_ou:
            pref_ids = preferred_parent_ou.ids if hasattr(preferred_parent_ou, "ids") else list(preferred_parent_ou)
            preferred_scope_ids = self._ctx_get_ou_and_child_ids(ctx, pref_ids)

        own_ou_ids = ctx["ous_by_emp_id"].get(emp.id, set())
        emp_row = ctx["emp_info"].get(emp.id) or {}
        def_ou_id = emp_row.get("default_operating_unit_id") or False

        ous_by_mgr_id = {}
        for oid in ctx["ou_ids_ordered"]:
            r_ids, _include_roots = self._resolve_single_ou_root_managers(oid, ctx=ctx)
            for mid in r_ids:
                ous_by_mgr_id.setdefault(mid, []).append(oid)

        visited = {emp.id}
        frontier = [emp.id]
        candidate_ou_ids = []
        seen_ou_ids = set()

        def _collect_valid_ou_ids(ou_id_list):
            for oid in ou_id_list:
                if oid in seen_ou_ids:
                    continue
                seen_ou_ids.add(oid)
                descendants, excluded = self._get_ou_manager_subordinate_scope([oid], org_ctx=ctx)
                if emp.id in descendants and emp.id not in excluded:
                    candidate_ou_ids.append(oid)

        if emp.id in ous_by_mgr_id:
            _collect_valid_ou_ids(ous_by_mgr_id[emp.id])

        bosses_by_emp = ctx["bosses_by_emp"]
        while frontier and not (
            candidate_ou_ids and (not preferred_scope_ids or any(oid in preferred_scope_ids for oid in candidate_ou_ids))
        ):
            next_frontier = []
            for curr_id in frontier:
                pid, cid = bosses_by_emp.get(curr_id, (False, False))
                for mgr_id in (pid, cid):
                    if mgr_id and mgr_id not in visited:
                        visited.add(mgr_id)
                        next_frontier.append(mgr_id)
                        if mgr_id in ous_by_mgr_id:
                            _collect_valid_ou_ids(ous_by_mgr_id[mgr_id])
            if candidate_ou_ids and (not preferred_scope_ids or any(oid in preferred_scope_ids for oid in candidate_ou_ids)):
                break
            frontier = next_frontier

        if not candidate_ou_ids:
            parent_map = ctx["parent_unit_by_ou"]
            parent_candidates = []
            for oid in ous_by_mgr_id.get(emp.id, ()):
                puid = parent_map.get(oid)
                if puid:
                    parent_candidates.append(puid)
            if parent_candidates:
                _collect_valid_ou_ids(parent_candidates)

        if not candidate_ou_ids:
            return OU.browse()

        if preferred_scope_ids:
            scoped = [oid for oid in candidate_ou_ids if oid in preferred_scope_ids]
            if scoped:
                candidate_ou_ids = scoped

        for oid in candidate_ou_ids:
            if oid == def_ou_id:
                return OU.browse(oid)
        for oid in candidate_ou_ids:
            if oid in own_ou_ids:
                return OU.browse(oid)
        return OU.browse(candidate_ou_ids[0])

    @api.model
    def _get_helpdesk_authorized_coach_ids(self, operating_unit_ids=None, require_ou_manager_parent=False, org_ctx=None, auth_uid_cache=None):
        """
        Return IDs of active employees who:
        1. Serve as Coach (coach_id) or Manager (parent_id) of at least one other active employee,
           or manage a subordinate Child Operating Unit.
        2. Have an active internal user with Helpdesk access rights.
        3. (If operating_unit_ids provided) Are strict subordinates below the selected Operating Unit
           Manager(s) and not excluded upper managers.
        4. (If require_ou_manager_parent=True and operating_unit_ids is None) Sit below at least one
           active Operating Unit Manager so selecting them can auto-fill Service Provider.
        """
        Emp = self.env["hr.employee"].sudo()
        if org_ctx is None:
            org_ctx = self._build_hr_org_fallback_context()
        excluded_sub_targets = set()
        scoped_descendant_ids = None

        if operating_unit_ids is not None:
            if not operating_unit_ids:
                return []
            scoped_descendant_ids, excluded_sub_targets = self._get_ou_manager_subordinate_scope(
                operating_unit_ids, org_ctx=org_ctx
            )
            if not scoped_descendant_ids:
                return []

        # 1. Identify all active employees serving as HR coach/manager or Child OU Manager in memory
        leader_ids = set()
        for eid, (pid, cid) in org_ctx["bosses_by_emp"].items():
            if eid in excluded_sub_targets:
                continue
            if cid:
                leader_ids.add(cid)
            if pid:
                leader_ids.add(pid)

        leader_ids |= self._get_child_ou_manager_ids(operating_unit_ids, org_ctx=org_ctx)

        if scoped_descendant_ids is not None:
            leader_ids &= scoped_descendant_ids

        if require_ou_manager_parent and operating_unit_ids is None:
            valid_parent_descendants = set()
            for oid in org_ctx["ou_ids_ordered"]:
                descendants, excluded = self._get_ou_manager_subordinate_scope([oid], org_ctx=org_ctx)
                valid_parent_descendants |= (descendants - excluded)
            leader_ids &= valid_parent_descendants

        if not leader_ids:
            return []

        # Filter to leaders with active internal user accounts before checking Helpdesk group membership
        user_info = org_ctx["user_info"]
        emp_info = org_ctx["emp_info"]
        candidate_leader_ids = []
        for lid in sorted(leader_ids):
            uid = (emp_info.get(lid) or {}).get("user_id")
            ur = user_info.get(uid) if uid else None
            if ur and ur.get("active") and not ur.get("share"):
                candidate_leader_ids.append(lid)

        if not candidate_leader_ids:
            return []

        # 2. Check Helpdesk access rights on the candidate leader users
        hd_groups = self._get_helpdesk_privilege_groups()
        if auth_uid_cache is None:
            leader_emps = Emp.browse(candidate_leader_ids)
            authorized_coaches = leader_emps.filtered(
                lambda c: bool(hd_groups & c.user_id.sudo().group_ids)
            )
            return sorted(authorized_coaches.ids)

        hd_group_ids = set(hd_groups.ids)
        missing_uids = [
            uid for lid in candidate_leader_ids
            for uid in ((emp_info.get(lid) or {}).get("user_id"),)
            if uid and uid not in auth_uid_cache
        ]
        if missing_uids:
            for u in self.env["res.users"].sudo().browse(list(dict.fromkeys(missing_uids))):
                auth_uid_cache[u.id] = bool(hd_group_ids & set(u.group_ids.ids))
        return sorted(
            lid for lid in candidate_leader_ids
            if auth_uid_cache.get((emp_info.get(lid) or {}).get("user_id"))
        )

    @api.model
    def _validate_helpdesk_sub_service_provider(self, emp_or_public, operating_units=None):
        """Validate that the selected Sub-Service Provider is an authorized active Coach/Manager
        strictly subordinate to the selected Service Provider Operating Unit's Manager."""
        if not emp_or_public:
            return
        emp_id = emp_or_public.id if hasattr(emp_or_public, "id") else int(emp_or_public)
        emp = self.env["hr.employee"].sudo().browse(emp_id).exists()
        if not emp or not emp.active:
            raise ValidationError(_("The selected Sub-Service Provider employee does not exist or is inactive."))

        # Check Helpdesk authorization
        hd_groups = self._get_helpdesk_privilege_groups()
        user = emp.user_id
        if not user or not user.active or user.share or not bool(hd_groups & user.sudo().group_ids):
            raise ValidationError(_(
                "Employee '%s' is not authorized to act as a Sub-Service Provider (missing active internal Helpdesk access rights)."
            ) % emp.name)

        excluded_sub_targets = set()
        if operating_units:
            scoped_descendants, excluded_sub_targets = self._get_ou_manager_subordinate_scope(operating_units)
            if emp.id not in scoped_descendants:
                ou_names = ", ".join(operating_units.mapped("name")) if hasattr(operating_units, "mapped") else str(operating_units)
                raise ValidationError(_(
                    "Sub-Service Provider '%s' must be a subordinate under the Manager of Operating Unit (%s)."
                ) % (emp.name, ou_names))

        # Check active Coach or Manager status (must have subordinates of their own)
        sub_domain = [
            ("active", "=", True),
            ("id", "!=", emp.id),
            "|",
            ("coach_id", "=", emp.id),
            ("parent_id", "=", emp.id),
        ]
        if excluded_sub_targets:
            sub_domain.insert(1, ("id", "not in", list(excluded_sub_targets)))
        is_leader = bool(self.env["hr.employee"].sudo().search(sub_domain, limit=1))
        if not is_leader:
            is_leader = emp.id in self._get_child_ou_manager_ids(operating_units)
        if not is_leader:
            raise ValidationError(_(
                "Employee '%s' cannot be selected as a Sub-Service Provider because they are not assigned as a Coach or Manager to any active subordinate."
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
    def _get_eligible_coach_records_map(self, scope_keys):
        """Return {scope_key: hr.employee.public recordset} batched across unique OU scopes."""
        EmpPub = self.env["hr.employee.public"].sudo()
        unique_keys = list(dict.fromkeys(scope_keys))
        if not unique_keys:
            return {}
        org_ctx = self._build_hr_org_fallback_context()
        auth_uid_cache = {}
        raw_by_scope = {}
        all_candidates = []
        for scope_key in unique_keys:
            if scope_key:
                coach_ids = self._get_helpdesk_authorized_coach_ids(
                    operating_unit_ids=list(scope_key),
                    org_ctx=org_ctx,
                    auth_uid_cache=auth_uid_cache,
                )
            else:
                coach_ids = self._get_helpdesk_authorized_coach_ids(
                    require_ou_manager_parent=True,
                    org_ctx=org_ctx,
                    auth_uid_cache=auth_uid_cache,
                )
            raw_by_scope[scope_key] = coach_ids
            all_candidates.extend(coach_ids)

        readable_set = set(self._filter_readable_public_employee_ids(all_candidates))
        return {
            scope_key: EmpPub.browse([cid for cid in coach_ids if cid in readable_set])
            for scope_key, coach_ids in raw_by_scope.items()
        }

    @api.model
    def _get_org_chart_descendant_emp_ids(self, root_emp_ids):
        """Return active employee IDs for root_emp_ids and all descendants via parent_id or coach_id."""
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
                "|",
                ("parent_id", "in", frontier),
                ("coach_id", "in", frontier),
            ])
            if not children:
                break
            all_ids.update(children.ids)
            frontier = children.ids
        return list(all_ids)

    def _is_helpdesk_coach_or_sub_service_provider(self):
        """Return True if any active employee in self is a Coach/Manager of subordinates
        or assigned as a Sub-Service Provider in Helpdesk Service/Ticket/OLA."""
        emps = self.sudo().filtered("active")
        if not emps:
            return False
        Emp = self.env["hr.employee"].sudo()
        if Emp.search([
            ("active", "=", True),
            ("id", "not in", emps.ids),
            "|",
            ("coach_id", "in", emps.ids),
            ("parent_id", "in", emps.ids),
        ], limit=1):
            return True
        if self.env["helpdesk.service"].sudo().search([("sub_service_provider_id", "in", emps.ids)], limit=1):
            return True
        if self.env["helpdesk.ticket"].sudo().search([("sub_service_provider_coach_id", "in", emps.ids)], limit=1):
            return True
        if self.env["helpdesk.ola"].sudo().search([("sub_service_provider_coach_id", "in", emps.ids)], limit=1):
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
        return records

    def write(self, vals):
        res = super().write(vals)
        if any(f in vals for f in ("default_operating_unit_id", "operating_unit_id", "operating_unit_ids")):
            try:
                self._sync_employee_operating_units()
            except Exception as e:
                _logger.warning("Bunna Helpdesk: hr.employee write OU sync skipped: %s", e)
        if any(f in vals for f in ("coach_id", "parent_id", "user_id", "active", "default_operating_unit_id", "operating_unit_id", "operating_unit_ids")):
            self.env.registry.clear_cache()
        return res

    def unlink(self):
        res = super().unlink()
        self.env.registry.clear_cache()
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

    @api.model
    def _resolve_employee_managed_ou_label(self, emp, managed_ous, parent_scope_ids=None):
        """Pick the display name among active Operating Units managed by emp."""
        if not managed_ous:
            return False
        if parent_scope_ids:
            scoped = [ou for ou in managed_ous if ou.id in parent_scope_ids]
            if scoped:
                return scoped[0].name
        def_ou = getattr(emp, "default_operating_unit_id", False)
        if def_ou and def_ou.id in {ou.id for ou in managed_ous}:
            return def_ou.name
        return managed_ous[0].name

    def _get_sub_service_provider_position_map(self):
        """Return {emp_id: label} for Sub-Service Provider dropdowns/fields:
        - When emp is an active Operating Unit Manager, return their managed Operating Unit name
          (preferring the child unit below sub_service_provider_parent_ou_id when managing multiple OUs).
        - Otherwise, return emp's job position title, falling back to Helpdesk role label or name."""
        if not self:
            return {}
        emps = self.env["hr.employee"].sudo().browse(self.ids)
        OU = self.env["operating.unit"].sudo()
        managed_ous = OU.search([("manager_id", "in", emps.ids), ("active", "=", True)], order="id asc")
        ous_by_mgr = {}
        for ou in managed_ous:
            ous_by_mgr.setdefault(ou.manager_id.id, []).append(ou)

        parent_scope_ids = None
        parent_ou_ctx = self.env.context.get("sub_service_provider_parent_ou_id")
        if parent_ou_ctx:
            try:
                parent_ou_id = int(parent_ou_ctx[0] if isinstance(parent_ou_ctx, (list, tuple)) else parent_ou_ctx)
            except (TypeError, ValueError):
                parent_ou_id = 0
            if parent_ou_id:
                parent_scope_ids = set(self.env["hr.employee"].sudo()._get_ou_and_child_ids([parent_ou_id])) - {parent_ou_id}

        role_selection = self._get_helpdesk_role_selection_map()
        result = {}
        for emp in emps:
            emp_ous = ous_by_mgr.get(emp.id)
            if emp_ous:
                result[emp.id] = self._resolve_employee_managed_ou_label(
                    emp, emp_ous, parent_scope_ids=parent_scope_ids
                )
            else:
                result[emp.id] = self._resolve_employee_position_label(
                    emp, role_selection=role_selection, fallback_name=True
                )
        return result

    @api.depends("name", "job_id", "job_title")
    @api.depends_context("show_sub_service_provider_position", "sub_service_provider_parent_ou_id")
    def _compute_display_name(self):
        super()._compute_display_name()
        if not self.env.context.get("show_sub_service_provider_position"):
            return
        pos_map = self._get_sub_service_provider_position_map()
        for rec in self:
            if pos_map.get(rec.id):
                rec.display_name = pos_map[rec.id]

    @api.model
    def name_search(self, name="", domain=None, operator="ilike", limit=100):
        if not self.env.context.get("show_sub_service_provider_position"):
            return super().name_search(name=name, domain=domain, operator=operator, limit=limit)
        search_domain = list(domain or [])
        records = self.search(search_domain)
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
