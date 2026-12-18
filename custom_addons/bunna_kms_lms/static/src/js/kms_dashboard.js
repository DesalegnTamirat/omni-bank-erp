/** @odoo-module **/

import { Component, useState, onWillStart } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

export class KmsDashboard extends Component {
    static template = "bunna_kms_lms.KmsDashboard";

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.state = useState({
            loading: true,
            activeTab: "overview",
            period: "all",
            dateFrom: "",
            dateTo: "",
            scopeMode: "bank_wide",
            departmentId: "",
            operatingUnitId: "",
            searchText: "",
            docStateFilter: "",
            userInfo: {},
            departments: [],
            operatingUnits: [],
            kpis: {},
            actionCenter: [],
            deptBreakdown: [],
            docs: [],
            library: [],
            cops: [],
            forums: [],
            captures: [],
            lessons: [],
            experts: [],
            mentoring: [],
            kmsChannels: [],
            kmsLeaderboard: [],
            monthlyWinners: [],
            activityFeed: [],
            collapsedSections: {
                actionCenter: false,
                docLifecycle: false,
                deptBreakdown: false,
                activityFeed: true,
            },
            activityGroupedBySubsystem: false,
            activitySubsystemCollapsed: {},
        });

        this.periodOptions = [
            { value: "yesterday", label: "Yesterday" },
            { value: "week", label: "This Week" },
            { value: "month", label: "This Month" },
            { value: "quarter", label: "This Quarter" },
            { value: "semi_annual", label: "Semi Annual" },
            { value: "year", label: "Years" },
            { value: "all", label: "All Time" },
            { value: "custom", label: "Custom Range" },
        ];

        this.scopeOptions = [
            { value: "bank_wide", label: "Bank Wide" },
            { value: "department", label: "Department" },
            { value: "workunit", label: "Work Unit" },
        ];

        onWillStart(async () => {
            await this.loadDashboard();
        });
    }

    async loadDashboard() {
        this.state.loading = true;
        try {
            const deptId =
                this.state.scopeMode === "department" && this.state.departmentId
                    ? parseInt(this.state.departmentId, 10)
                    : false;
            const ouId =
                this.state.scopeMode === "workunit" && this.state.operatingUnitId
                    ? parseInt(this.state.operatingUnitId, 10)
                    : false;
            const data = await this.orm.call("kms.document", "get_kms_dashboard_data", [
                this.state.period,
                deptId,
                ouId,
                this.state.scopeMode,
                this.state.dateFrom || false,
                this.state.dateTo || false,
            ]);
            this.state.userInfo = data.user_info || {};
            this.state.departments = data.departments || [];
            this.state.operatingUnits = data.operating_units || [];
            this.state.kpis = data.kpis || {};
            this.state.actionCenter = data.action_center || [];
            this.state.deptBreakdown = data.dept_breakdown || [];
            this.state.docs = data.docs || [];
            this.state.library = data.library || [];
            this.state.cops = data.cops || [];
            this.state.forums = data.forums || [];
            this.state.captures = data.captures || [];
            this.state.lessons = data.lessons || [];
            this.state.experts = data.experts || [];
            this.state.mentoring = data.mentoring || [];
            this.state.kmsChannels = data.kms_channels || [];
            this.state.kmsLeaderboard = data.kms_leaderboard || [];
            this.state.monthlyWinners = data.monthly_winners || [];
            this.state.activityFeed = data.activity_feed || [];
        } finally {
            this.state.loading = false;
        }
    }

    setTab(tab) {
        this.state.activeTab = tab;
    }

    async onPeriodChange(ev) {
        const period = typeof ev === "string" ? ev : ev.target.value;
        this.state.period = period;
        if (period === "custom") {
            const today = new Date();
            const pad = (n) => String(n).padStart(2, "0");
            const todayStr = `${today.getFullYear()}-${pad(today.getMonth() + 1)}-${pad(today.getDate())}`;
            if (!this.state.dateFrom) {
                this.state.dateFrom = `${today.getFullYear()}-${pad(today.getMonth() + 1)}-01`;
            }
            if (!this.state.dateTo) {
                this.state.dateTo = todayStr;
            }
        }
        await this.loadDashboard();
    }

    async onCustomDateChange() {
        if (this.state.period === "custom" && (this.state.dateFrom || this.state.dateTo)) {
            await this.loadDashboard();
        }
    }

    async onScopeChange(ev) {
        const mode = ev.target.value;
        this.state.scopeMode = mode;
        if (mode === "bank_wide") {
            this.state.departmentId = "";
            this.state.operatingUnitId = "";
        } else if (mode === "department") {
            this.state.operatingUnitId = "";
        } else if (mode === "workunit") {
            this.state.departmentId = "";
        }
        await this.loadDashboard();
    }

    async onDepartmentChange(ev) {
        this.state.departmentId = ev.target.value;
        this.state.scopeMode = this.state.departmentId ? "department" : this.state.scopeMode;
        await this.loadDashboard();
    }

    async onOperatingUnitChange(ev) {
        this.state.operatingUnitId = ev.target.value;
        this.state.scopeMode = this.state.operatingUnitId ? "workunit" : this.state.scopeMode;
        await this.loadDashboard();
    }

    isDepartmentSelected(deptId) {
        return `${this.state.departmentId || ""}` === `${deptId}`;
    }

    isWorkUnitSelected(ouId) {
        return `${this.state.operatingUnitId || ""}` === `${ouId}`;
    }

    setDocStateFilter(st) {
        this.state.docStateFilter = st;
    }

    toggleSection(sectionKey) {
        this.state.collapsedSections[sectionKey] = !this.state.collapsedSections[sectionKey];
    }

    toggleActivityGrouping() {
        this.state.activityGroupedBySubsystem = !this.state.activityGroupedBySubsystem;
        if (this.state.collapsedSections.activityFeed) {
            this.state.collapsedSections.activityFeed = false;
        }
    }

    isActivityGroupCollapsed(subsystem) {
        return Boolean(this.state.activitySubsystemCollapsed[subsystem]);
    }

    toggleActivityGroup(subsystem) {
        this.state.activitySubsystemCollapsed[subsystem] = !this.isActivityGroupCollapsed(subsystem);
    }

    setAllActivityGroups(collapsed) {
        for (const grp of this.groupedActivity) {
            this.state.activitySubsystemCollapsed[grp.subsystem] = collapsed;
        }
    }

    get _query() {
        return (this.state.searchText || "").trim().toLowerCase();
    }

    get filteredDocs() {
        const q = this._query;
        const st = this.state.docStateFilter;
        return this.state.docs.filter((d) => {
            if (st && d.state !== st) return false;
            if (q && !`${d.code} ${d.name} ${d.category} ${d.department}`.toLowerCase().includes(q)) return false;
            return true;
        });
    }

    get filteredLibrary() {
        const q = this._query;
        if (!q) return this.state.library;
        return this.state.library.filter((l) =>
            `${l.title} ${l.author} ${l.material_type}`.toLowerCase().includes(q)
        );
    }

    get filteredCops() {
        const q = this._query;
        if (!q) return this.state.cops;
        return this.state.cops.filter((c) =>
            `${c.code} ${c.name} ${c.category} ${c.department} ${c.facilitator}`.toLowerCase().includes(q)
        );
    }

    get filteredForums() {
        const q = this._query;
        if (!q) return this.state.forums;
        return this.state.forums.filter((f) =>
            `${f.code} ${f.name} ${f.creator}`.toLowerCase().includes(q)
        );
    }

    get filteredCaptures() {
        const q = this._query;
        if (!q) return this.state.captures;
        return this.state.captures.filter((c) =>
            `${c.code} ${c.name} ${c.method} ${c.department} ${c.expert}`.toLowerCase().includes(q)
        );
    }

    get filteredLessons() {
        const q = this._query;
        if (!q) return this.state.lessons;
        return this.state.lessons.filter((l) =>
            `${l.code} ${l.name} ${l.department}`.toLowerCase().includes(q)
        );
    }

    get filteredExperts() {
        const q = this._query;
        if (!q) return this.state.experts;
        return this.state.experts.filter((e) =>
            `${e.name} ${e.department} ${e.job} ${e.domain} ${(e.skills || []).join(" ")}`.toLowerCase().includes(q)
        );
    }

    get filteredMentoring() {
        const q = this._query;
        if (!q) return this.state.mentoring;
        return this.state.mentoring.filter((m) =>
            `${m.name} ${m.mentor} ${m.mentee} ${m.department} ${m.competency}`.toLowerCase().includes(q)
        );
    }

    get filteredActivity() {
        const q = this._query;
        if (!q) return this.state.activityFeed;
        return this.state.activityFeed.filter((log) =>
            `${log.timestamp} ${log.user} ${log.subsystem} ${log.action_label} ${log.document_name} ${log.details}`.toLowerCase().includes(q)
        );
    }

    get groupedActivity() {
        const groups = {};
        for (const log of this.filteredActivity) {
            const key = log.subsystem || "Other";
            if (!groups[key]) {
                groups[key] = { subsystem: key, rows: [] };
            }
            groups[key].rows.push(log);
        }
        return Object.values(groups);
    }

    get docLifecycleSummary() {
        const k = this.state.kpis;
        const total = Math.max(k.docs_total || 0, 1);
        return {
            approvedPct: Math.round(((k.docs_approved || 0) / total) * 100),
            reviewPct: Math.round(((k.docs_review || 0) / total) * 100),
            draftPct: Math.round(((k.docs_draft || 0) / total) * 100),
            archivedPct: Math.round(((k.docs_archived || 0) / total) * 100),
        };
    }

    async openAction(xmlId) {
        await this.action.doAction(xmlId);
    }

    async openRecord(model, resId) {
        if (!model || !resId) return;
        await this.action.doAction({
            type: "ir.actions.act_window",
            res_model: model,
            res_id: resId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    async openNewDocument() {
        await this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "kms.document",
            views: [[false, "form"]],
            target: "current",
        });
    }

    async openActionCenterItem(item) {
        if (item.action_xmlid) {
            await this.openAction(item.action_xmlid);
        } else if (item.model && item.res_id) {
            await this.openRecord(item.model, item.res_id);
        }
    }

    openSecureDocViewer(docId) {
        window.open(`/kms/document/view/${docId}`, "_blank");
    }

    async openDocExternalLink(docId) {
        const res = await this.orm.call("kms.document", "action_open_external_link", [docId]);
        if (res && res.url) {
            window.open(res.url, "_blank");
        }
    }

    openProtectedFileOpener() {
        window.open("/kms/protected/open", "_blank");
    }

    async includeMyselfAsMentor() {
        const act = await this.orm.call("kms.mentor.profile", "action_include_myself_as_mentor", []);
        if (act) {
            if (act.type === "ir.actions.act_window" && !Array.isArray(act.views)) {
                const modes = (act.view_mode || "form")
                    .split(",")
                    .map((m) => m.trim())
                    .filter(Boolean);
                act.views = modes.map((m) => [false, m]);
            }
            await this.action.doAction(act);
        }
    }
}

registry.category("actions").add("bunna_kms_dashboard", KmsDashboard);
