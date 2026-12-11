/** @odoo-module **/

import { Component, onMounted, onPatched, useRef, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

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
        this.state = useState({
            stateFilter: "",
            jobId: "",
            departmentId: "",
            workUnitId: "",
            competency: "",
            gradeId: "",
            visibleCount: 0,
            totalCount: 0,
        });
        onMounted(() => this.applyFilters());
        onPatched(() => this.applyFilters());
    }

    get enrollments() {
        return this.props.record?.data?.enrollment_ids?.records || [];
    }

    get pills() {
        const data = this.props.record?.data || {};
        const recs = this.enrollments;
        const countBy = (fn) => recs.filter(fn).length;
        const suggested = recs.length
            ? countBy((r) => r.data.state === "suggested")
            : data.suggested_count || 0;
        const invited = recs.length
            ? countBy((r) => r.data.state === "invited")
            : data.invited_count || 0;
        const declined = recs.length
            ? countBy((r) => r.data.state === "declined")
            : data.declined_count || 0;
        const replaced = recs.length
            ? countBy((r) => r.data.state === "replaced")
            : data.replaced_count || 0;
        const enrolled = recs.length
            ? countBy((r) => ["enrolled", "completed", "incomplete", "absent"].includes(r.data.state))
            : data.enrolled_count || 0;
        const expired = recs.length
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

    get jobOptions() {
        return this._uniqueM2oOptions("job_position_id");
    }

    get departmentOptions() {
        return this._uniqueM2oOptions("department_id");
    }

    get workUnitOptions() {
        return this._uniqueM2oOptions("work_unit_id");
    }

    get gradeOptions() {
        return this._uniqueM2oOptions("job_grade_id");
    }

    get competencyOptions() {
        const set = new Set();
        for (const rec of this.enrollments) {
            const raw = rec.data.competency_summary || "";
            for (const part of raw.split(",")) {
                const name = part.trim();
                if (name) {
                    set.add(name);
                }
            }
        }
        return Array.from(set).sort((a, b) => a.localeCompare(b));
    }

    get hasActiveFilters() {
        return Boolean(
            this.state.stateFilter ||
            this.state.jobId ||
            this.state.departmentId ||
            this.state.workUnitId ||
            this.state.competency ||
            this.state.gradeId
        );
    }

    toggleStateFilter(key) {
        this.state.stateFilter = this.state.stateFilter === key ? "" : key;
        this.applyFilters();
    }

    onSelectFilter(field, ev) {
        this.state[field] = ev.target.value;
        this.applyFilters();
    }

    clearFilters() {
        this.state.stateFilter = "";
        this.state.jobId = "";
        this.state.departmentId = "";
        this.state.workUnitId = "";
        this.state.competency = "";
        this.state.gradeId = "";
        this.applyFilters();
    }

    _matchesRecord(rec) {
        const d = rec.data || {};
        if (this.state.stateFilter) {
            if (this.state.stateFilter === "enrolled") {
                if (!["enrolled", "completed", "incomplete", "absent"].includes(d.state)) {
                    return false;
                }
            } else if (d.state !== this.state.stateFilter) {
                return false;
            }
        }
        if (this.state.jobId && m2oPair(d.job_position_id).id !== this.state.jobId) {
            return false;
        }
        if (this.state.departmentId && m2oPair(d.department_id).id !== this.state.departmentId) {
            return false;
        }
        if (this.state.workUnitId && m2oPair(d.work_unit_id).id !== this.state.workUnitId) {
            return false;
        }
        if (this.state.gradeId && m2oPair(d.job_grade_id).id !== this.state.gradeId) {
            return false;
        }
        if (this.state.competency) {
            const comps = (d.competency_summary || "")
                .split(",")
                .map((s) => s.trim())
                .filter(Boolean);
            if (!comps.includes(this.state.competency)) {
                return false;
            }
        }
        return true;
    }

    applyFilters() {
        const root = this.rootRef.el;
        if (!root) {
            return;
        }
        const tabPane = root.closest(".tab-pane") || root.closest(".o_form_sheet");
        if (!tabPane) {
            return;
        }
        const lists = tabPane.querySelectorAll('.o_field_one2many[name="enrollment_ids"]');
        const recs = this.enrollments;
        const recById = new Map(recs.map((r) => [r.id, r]));

        let visible = 0;
        let total = recs.length;

        for (const listEl of lists) {
            if (listEl.classList.contains("o_invisible_modifier")) {
                continue;
            }
            const rows = listEl.querySelectorAll("tbody tr.o_data_row");
            rows.forEach((tr, idx) => {
                const rec = recById.get(tr.dataset.id) || recs[idx];
                if (!rec) {
                    return;
                }
                const show = this._matchesRecord(rec);
                tr.classList.toggle("d-none", !show);
                if (show) {
                    visible += 1;
                }
            });
        }

        if (this.state.visibleCount !== visible || this.state.totalCount !== total) {
            this.state.visibleCount = visible;
            this.state.totalCount = total;
        }
    }
}

registry.category("fields").add("eds_participant_filter", {
    component: EdsParticipantFilter,
    supportedTypes: ["html", "char"],
});
