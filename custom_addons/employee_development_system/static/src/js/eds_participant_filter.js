/** @odoo-module **/

import { Component, onMounted, onPatched, onWillUnmount, useRef, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

const PAGE_SIZE = 40;

function m2oPair(val) {
    if (!val) {
        return { id: "", name: "" };
    }
    if (Array.isArray(val)) {
        return { id: val[0] ? String(val[0]) : "", name: val[1] || "" };
    }
    if (typeof val === "object") {
        const id = val.id || val.resId || "";
        const name = val.display_name || val.name || "";
        return { id: id ? String(id) : "", name };
    }
    return { id: String(val), name: String(val) };
}

export class EdsParticipantFilter extends Component {
    static template = "employee_development_system.EdsParticipantFilter";
    static props = { ...standardFieldProps };

    setup() {
        this.rootRef = useRef("root");
        this.orm = useService("orm");
        this._loadedSessionId = null;
        this._loadedTotal = -1;
        this._unfilteredIds = null;
        this._searchTimer = null;
        this._blurTimer = null;

        this.state = useState({
            searchQuery: "",
            stateFilter: "",
            jobId: "",
            departmentId: "",
            workUnitId: "",
            competency: "",
            gradeId: "",
            openCombo: "",
            queries: {
                job: "",
                department: "",
                workUnit: "",
                competency: "",
                grade: "",
            },
            matchedCount: 0,
            totalCount: 0,
            loading: false,
            serverOptions: null,
        });

        onMounted(() => {
            this._captureUnfilteredIds();
            this._loadServerOptions();
        });
        onPatched(() => {
            this._loadServerOptionsIfNeeded();
        });
        onWillUnmount(() => {
            if (this._searchTimer) {
                clearTimeout(this._searchTimer);
            }
            if (this._blurTimer) {
                clearTimeout(this._blurTimer);
            }
        });
    }

    get sessionId() {
        return this.props.record?.resId || false;
    }

    get enrollmentList() {
        return this.props.record?.data?.enrollment_ids || null;
    }

    get enrollments() {
        return this.enrollmentList?.records || [];
    }

    _captureUnfilteredIds() {
        const list = this.enrollmentList;
        if (!list) {
            return;
        }
        if (!this.hasActiveFilters && Array.isArray(list._currentIds)) {
            this._unfilteredIds = [...list._currentIds];
            this.state.totalCount = this._unfilteredIds.length;
            this.state.matchedCount = this._unfilteredIds.length;
        }
    }

    async _loadServerOptionsIfNeeded() {
        const sid = this.sessionId;
        if (!this.hasActiveFilters) {
            this._captureUnfilteredIds();
        }
        const total = this._unfilteredIds ? this._unfilteredIds.length : (this.enrollmentList?.count ?? 0);
        if (sid && (this._loadedSessionId !== sid || this._loadedTotal !== total)) {
            await this._loadServerOptions();
        }
    }

    async _loadServerOptions() {
        const sid = this.sessionId;
        if (!sid) {
            return;
        }
        const total = this._unfilteredIds ? this._unfilteredIds.length : (this.enrollmentList?.count ?? 0);
        this._loadedSessionId = sid;
        this._loadedTotal = total;
        try {
            const data = await this.orm.call(
                "eds.session",
                "get_participant_filter_options",
                [[sid]]
            );
            if (data) {
                this.state.serverOptions = data;
                if (data.counts) {
                    this.state.totalCount = data.counts.total;
                    if (!this.hasActiveFilters) {
                        this.state.matchedCount = data.counts.total;
                    }
                }
            }
        } catch (_err) {
            // Fallback for unsaved records
        }
    }

    get autocompleteConfigs() {
        return [
            { key: "workUnit", stateField: "workUnitId", placeholder: "All Work Units..." },
            { key: "department", stateField: "departmentId", placeholder: "All Departments..." },
            { key: "job", stateField: "jobId", placeholder: "All Job Positions..." },
            { key: "competency", stateField: "competency", placeholder: "All Competencies..." },
            { key: "grade", stateField: "gradeId", placeholder: "All Job Grades..." },
        ];
    }

    get pills() {
        const srvCounts = this.state.serverOptions?.counts;
        const data = this.props.record?.data || {};
        const recs = this.enrollments;
        const countBy = (fn) => recs.filter(fn).length;

        const suggested = srvCounts
            ? srvCounts.suggested
            : recs.length
                ? countBy((r) => r.data.state === "suggested")
                : data.suggested_count || 0;
        const invited = srvCounts
            ? srvCounts.invited
            : recs.length
                ? countBy((r) => r.data.state === "invited")
                : data.invited_count || 0;
        const declined = srvCounts
            ? srvCounts.declined
            : recs.length
                ? countBy((r) => r.data.state === "declined")
                : data.declined_count || 0;
        const replaced = srvCounts
            ? srvCounts.replaced
            : recs.length
                ? countBy((r) => r.data.state === "replaced")
                : data.replaced_count || 0;
        const enrolled = srvCounts
            ? srvCounts.enrolled
            : recs.length
                ? countBy((r) => ["enrolled", "completed", "incomplete", "absent"].includes(r.data.state))
                : data.enrolled_count || 0;
        const expired = srvCounts
            ? srvCounts.expired
            : recs.length
                ? countBy((r) => r.data.state === "expired")
                : data.expired_count || 0;

        return [
            { key: "suggested", label: "Suggested", count: suggested, icon: "fa-lightbulb-o", badgeClass: "text-bg-info" },
            { key: "invited", label: "Invite", count: invited, icon: "fa-envelope-o", badgeClass: "text-bg-primary" },
            { key: "declined", label: "Declined", count: declined, icon: "fa-times-circle", badgeClass: "text-bg-danger" },
            { key: "replaced", label: "Replaced", count: replaced, icon: "fa-user-plus", badgeClass: "text-bg-warning" },
            { key: "enrolled", label: "Enrolled", count: enrolled, icon: "fa-check-circle", badgeClass: "text-bg-success" },
            { key: "expired", label: "Expired", count: expired, icon: "fa-clock-o", badgeClass: "text-bg-secondary" },
        ];
    }

    _uniqueM2oOptions(fieldName) {
        const map = new Map();
        for (const rec of this.enrollments) {
            const pair = m2oPair(rec.data[fieldName]);
            if (pair.id && pair.name && !map.has(pair.id)) {
                map.set(pair.id, pair.name);
            }
        }
        return Array.from(map.entries())
            .map(([id, name]) => ({ id, name }))
            .sort((a, b) => a.name.localeCompare(b.name));
    }

    _optionsForKey(key) {
        const srv = this.state.serverOptions;
        if (key === "job") {
            return srv?.jobOptions || this._uniqueM2oOptions("job_position_id");
        }
        if (key === "department") {
            return srv?.departmentOptions || this._uniqueM2oOptions("department_id");
        }
        if (key === "workUnit") {
            return srv?.workUnitOptions || this._uniqueM2oOptions("work_unit_id");
        }
        if (key === "grade") {
            return srv?.gradeOptions || this._uniqueM2oOptions("job_grade_id");
        }
        if (key === "competency") {
            const list = srv?.competencyOptions || [];
            return list.map((name) => ({ id: name, name }));
        }
        return [];
    }

    getFilteredComboOptions(key) {
        const all = this._optionsForKey(key);
        const cfg = this.autocompleteConfigs.find((c) => c.key === key);
        const selectedId = cfg ? this.state[cfg.stateField] : "";
        const q = (this.state.queries[key] || "").trim().toLowerCase();
        // If input matches the currently selected option's exact name, show all options so user can switch easily
        const selectedOpt = selectedId ? all.find((o) => o.id === selectedId) : null;
        if (!q || (selectedOpt && selectedOpt.name.toLowerCase() === q)) {
            return all.slice(0, 80);
        }
        return all.filter((o) => o.name.toLowerCase().includes(q)).slice(0, 80);
    }

    get hasActiveFilters() {
        return Boolean(
            (this.state.searchQuery || "").trim() ||
            this.state.stateFilter ||
            this.state.jobId ||
            this.state.departmentId ||
            this.state.workUnitId ||
            this.state.competency ||
            this.state.gradeId
        );
    }

    openDropdown(key) {
        if (this._blurTimer) {
            clearTimeout(this._blurTimer);
        }
        this.state.openCombo = key;
    }

    closeDropdownDelayed(key) {
        this._blurTimer = setTimeout(() => {
            if (this.state.openCombo === key) {
                this.state.openCombo = "";
            }
        }, 150);
    }

    onComboInput(key, ev) {
        const val = ev.target.value || "";
        this.state.queries[key] = val;
        this.state.openCombo = key;
        if (!val.trim()) {
            const cfg = this.autocompleteConfigs.find((c) => c.key === key);
            if (cfg && this.state[cfg.stateField]) {
                this.state[cfg.stateField] = "";
                this.applyServerFilter();
            }
        }
    }

    onComboKeydown(key, ev) {
        if (ev.key === "Escape") {
            this.state.openCombo = "";
        } else if (ev.key === "Enter") {
            ev.preventDefault();
            const opts = this.getFilteredComboOptions(key);
            if (opts.length) {
                this.selectComboOption(key, opts[0]);
            }
        }
    }

    selectComboOption(key, opt) {
        const cfg = this.autocompleteConfigs.find((c) => c.key === key);
        if (!cfg) {
            return;
        }
        this.state[cfg.stateField] = opt.id;
        this.state.queries[key] = opt.name;
        this.state.openCombo = "";
        this.applyServerFilter();
    }

    clearCombo(key) {
        const cfg = this.autocompleteConfigs.find((c) => c.key === key);
        if (!cfg) {
            return;
        }
        this.state[cfg.stateField] = "";
        this.state.queries[key] = "";
        this.state.openCombo = "";
        this.applyServerFilter();
    }

    onSearchInput(ev) {
        this.state.searchQuery = ev.target.value || "";
        if (this._searchTimer) {
            clearTimeout(this._searchTimer);
        }
        this._searchTimer = setTimeout(() => {
            this.applyServerFilter();
        }, 180);
    }

    clearSearch() {
        this.state.searchQuery = "";
        this.applyServerFilter();
    }

    toggleStateFilter(key) {
        this.state.stateFilter = this.state.stateFilter === key ? "" : key;
        this.applyServerFilter();
    }

    clearFilters() {
        this.state.searchQuery = "";
        this.state.stateFilter = "";
        this.state.jobId = "";
        this.state.departmentId = "";
        this.state.workUnitId = "";
        this.state.competency = "";
        this.state.gradeId = "";
        this.state.openCombo = "";
        for (const k of Object.keys(this.state.queries)) {
            this.state.queries[k] = "";
        }
        this.applyServerFilter();
    }

    async applyServerFilter() {
        const list = this.enrollmentList;
        const sid = this.sessionId;
        if (!list || !sid) {
            return;
        }
        if (!this._unfilteredIds && Array.isArray(list._currentIds)) {
            this._unfilteredIds = [...list._currentIds];
        }

        // Persist any pending boolean_toggle edits before reloading the 40-row page
        if (this.props.record?.dirty && typeof this.props.record.save === "function") {
            await this.props.record.save({ reload: false });
        }

        if (!this.hasActiveFilters) {
            const restoreIds = this._unfilteredIds ? [...this._unfilteredIds] : [...(list._initialCurrentIds || [])];
            list._currentIds = restoreIds;
            list.count = restoreIds.length;
            this.state.matchedCount = restoreIds.length;
            this.state.totalCount = restoreIds.length;
            await list.load({ offset: 0, limit: PAGE_SIZE });
            return;
        }

        this.state.loading = true;
        try {
            const matchingIds = await this.orm.call(
                "eds.session",
                "search_filtered_enrollment_ids",
                [[sid], {
                    searchQuery: this.state.searchQuery,
                    stateFilter: this.state.stateFilter,
                    jobId: this.state.jobId,
                    departmentId: this.state.departmentId,
                    workUnitId: this.state.workUnitId,
                    competency: this.state.competency,
                    gradeId: this.state.gradeId,
                }]
            );
            list._currentIds = matchingIds;
            list.count = matchingIds.length;
            this.state.matchedCount = matchingIds.length;
            await list.load({ offset: 0, limit: PAGE_SIZE });
        } finally {
            this.state.loading = false;
        }
    }
}

registry.category("fields").add("eds_participant_filter", {
    component: EdsParticipantFilter,
    supportedTypes: ["html", "char"],
});
