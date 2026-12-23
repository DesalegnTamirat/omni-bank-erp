/** @odoo-module **/

import { Component, onMounted, onWillStart, onWillUnmount, useEffect, useRef, useState } from "@odoo/owl";
import { loadBundle } from "@web/core/assets";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";
import { ControlPanel } from "@web/search/control_panel/control_panel";

const REPORT_SECTION_ACTIONS = {
    tickets: "bunna_helpdesk.action_helpdesk_unified_report_tickets",
    sla: "bunna_helpdesk.action_helpdesk_unified_report_sla",
    csat: "bunna_helpdesk.action_helpdesk_unified_report_csat",
    all: "bunna_helpdesk.action_helpdesk_unified_report",
};

patch(ControlPanel.prototype, {
    get bunnaReportSection() {
        if (this.env.config?.viewType !== "list") {
            return false;
        }
        return this.env.searchModel?.globalContext?.bunna_report_section || false;
    },

    async openBunnaSummaryReport() {
        const sec = this.bunnaReportSection;
        if (!sec) {
            return;
        }
        try {
            await this.actionService.restore();
            return;
        } catch (_err) {
            // Fall back to opening the unified report directly (e.g., after a hard browser refresh)
        }
        const xmlId = REPORT_SECTION_ACTIONS[sec] || REPORT_SECTION_ACTIONS.tickets;
        await this.actionService.doAction(xmlId, { clearBreadcrumbs: true });
    },
});

export class HelpdeskUnifiedReport extends Component {
    static template = "bunna_helpdesk.HelpdeskUnifiedReport";
    static props = {
        action: { type: Object, optional: true },
        actionId: { type: Number, optional: true },
        className: { type: String, optional: true },
        updateActionState: { type: Function, optional: true },
    };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");

        this.ratioChartCanvas = useRef("ratioChartCanvas");
        this.ticketsPivotChartCanvas = useRef("ticketsPivotChartCanvas");
        this.slaChartCanvas = useRef("slaChartCanvas");
        this.csatChartCanvas = useRef("csatChartCanvas");

        this._charts = {};

        const params = (this.props.action && this.props.action.params) || {};
        let ctx = (this.props.action && this.props.action.context) || {};
        if (typeof ctx === "string") {
            try {
                ctx = JSON.parse(ctx.replace(/'/g, '"'));
            } catch (_e) {
                ctx = {};
            }
        }
        const activeSection = params.initial_section || ctx.initial_section || "tickets";

        this.state = useState({
            period: "month",
            dateFrom: "",
            dateTo: "",
            scopeBy: "all",
            scopeValue: "",
            activeSection,
            ticketsPivotPreset: "provider",
            slaPivotPreset: "overview",
            csatPivotPreset: "provider",
            expandedSp: {},
            expandedSsp: {},
            expandedSrv: {},
            showCharts: false,
            showSummaryCards: true,
            loading: true,
            loadedOnce: false,
            lastUpdated: "",
            data: {
                meta: {
                    company_name: "Bunna Bank",
                    user_name: "",
                    is_full_bank_scope: false,
                    period: "month",
                    date_from: "",
                    date_to: "",
                    scope_by: "all",
                    scope_value: 0,
                    base_domain: [],
                },
                pivot_views: {
                    tickets_search: false,
                    tickets_main_search: false,
                    sla_search: false,
                    csat_search: false,
                    tickets: {},
                    sla: {},
                    csat: {},
                    list_views: {},
                },
                filter_options: {
                    service_providers: [],
                    sub_service_providers: [],
                    teams: [],
                    services: [],
                    channels: [],
                    case_types: [],
                    agents: [],
                },
                resolution_ratio: {
                    total_cases: 0,
                    total_all_tickets: 0,
                    void_count: 0,
                    first: { count: 0, pct: 0, ticket_ids: [] },
                    second: { count: 0, pct: 0, ticket_ids: [] },
                    pending: { count: 0, pct: 0, in_progress: 0, escalated: 0, other: 0, ticket_ids: [] },
                    total_ticket_ids: [],
                },
                top_4_cases: {
                    rows: [],
                    totals: { escalated: 0, in_progress: 0, resolved: 0, closed: 0, total: 0 },
                },
                tickets: {
                    kpi: {
                        total_tickets: 0,
                        active_cases: 0,
                        escalated: 0,
                        in_progress: 0,
                        resolved: 0,
                        closed: 0,
                        void: 0,
                        reopened: 0,
                        ola_breached: 0,
                        avg_resolution_hours: 0,
                    },
                    by_service_provider: [],
                    by_sub_service_provider: [],
                    by_team: [],
                    by_service: [],
                    by_channel: [],
                    by_case_type: [],
                    by_agent: [],
                    by_agent_channel: [],
                    pivot_totals: {},
                },
                sla: {
                    kpi: {
                        total: 0,
                        reached: 0,
                        reached_pct: 0,
                        in_progress: 0,
                        in_progress_pct: 0,
                        failed: 0,
                        failed_pct: 0,
                        compliance_rate: 0,
                        ola_breached: 0,
                    },
                    by_policy: [],
                    by_service_provider: [],
                    by_team: [],
                    pivot_totals: {},
                    recent_breached: [],
                    sla_status_ids: [],
                    domain: [["id", "=", 0]],
                },
                satisfaction: {
                    kpi: {
                        total_ratings: 0,
                        avg_rating: 0,
                        satisfied_count: 0,
                        satisfied_pct: 0,
                        neutral_count: 0,
                        neutral_pct: 0,
                        dissatisfied_count: 0,
                        dissatisfied_pct: 0,
                    },
                    distribution: [],
                    by_service_provider: [],
                    by_service: [],
                    by_channel: [],
                    by_agent: [],
                    pivot_totals: {},
                    recent_feedback: [],
                    rating_ids: [],
                    domain: [["id", "=", 0]],
                },
            },
        });

        onWillStart(async () => {
            await loadBundle("web.chartjs_lib");
        });

        onMounted(async () => {
            await this.loadReport();
        });

        useEffect(
            () => {
                this.renderAllCharts();
            },
            () => [
                this.state.loading,
                this.state.showCharts,
                this.state.showSummaryCards,
                this.state.activeSection,
                this.state.data,
            ]
        );

        onWillUnmount(() => {
            this.destroyCharts();
        });
    }

    get sectionHeaderMeta() {
        const map = {
            tickets: {
                title: "Tickets Analysis & Resolution Report",
                subtitle: "Resolution Ratio Overview, Top 4 Case Handling, and Ticket Breakdown Pivot",
            },
            sla: {
                title: "SLA & OLA Analysis Report",
                subtitle: "SLA Analysis Pivot Table, Policy Compliance, and Breached Alerts",
            },
            csat: {
                title: "Customer Satisfaction (CSAT) Report",
                subtitle: "Satisfaction Breakdown, Interactive Pivot, 5-Level Ratings, and Feedback",
            },
            all: {
                title: "Helpdesk Consolidated Reporting Suite",
                subtitle: "Native Pivot Tables, Resolution Ratio & Case Handling",
            },
        };
        return map[this.state.activeSection] || map.tickets;
    }

    showSection(sectionKey) {
        return this.state.activeSection === "all" || this.state.activeSection === sectionKey;
    }

    // ── Single Embedded Native Odoo Pivot per Section ────────────────────────
    get ticketPivotPresets() {
        const pvs = (this.state.data.pivot_views && this.state.data.pivot_views.tickets) || {};
        return TICKET_PIVOT_PRESETS.filter((p) => Boolean(pvs[p.key]));
    }

    get ticketsNativePivotViewId() {
        const pvs = (this.state.data.pivot_views && this.state.data.pivot_views.tickets) || {};
        return pvs[this.state.ticketsPivotPreset] || pvs.provider || false;
    }

    get ticketsNativePivotKey() {
        return `tk_pivot_${this.state.ticketsPivotPreset}_${this.ticketsNativePivotViewId || 0}`;
    }

    get ticketsNativePivotProps() {
        const searchViewId = (this.state.data.pivot_views && this.state.data.pivot_views.tickets_search) || false;
        const domain = (this.state.data.meta && this.state.data.meta.base_domain) || [];
        return {
            type: "pivot",
            resModel: "helpdesk.ticket",
            viewId: this.ticketsNativePivotViewId,
            searchViewId,
            domain,
            display: { controlPanel: false },
            useSampleModel: false,
            noContentHelp: false,
        };
    }

    get slaNativePivotViewId() {
        const pvs = (this.state.data.pivot_views && this.state.data.pivot_views.sla) || {};
        return pvs[this.state.slaPivotPreset] || pvs.overview || false;
    }

    get slaNativePivotKey() {
        return `sla_pivot_${this.slaNativePivotViewId || 0}`;
    }

    get slaNativePivotProps() {
        return {
            type: "pivot",
            resModel: "helpdesk.sla.status",
            viewId: this.slaNativePivotViewId,
            domain: (this.state.data.sla && this.state.data.sla.domain) || [["id", "=", 0]],
            display: { controlPanel: false },
            useSampleModel: false,
            noContentHelp: false,
        };
    }

    get csatPivotPresets() {
        const pvs = (this.state.data.pivot_views && this.state.data.pivot_views.csat) || {};
        return CSAT_PIVOT_PRESETS.filter((p) => Boolean(pvs[p.key]));
    }

    get csatNativePivotViewId() {
        const pvs = (this.state.data.pivot_views && this.state.data.pivot_views.csat) || {};
        return pvs[this.state.csatPivotPreset] || pvs.provider || pvs.overview || false;
    }

    get csatNativePivotKey() {
        return `csat_pivot_${this.state.csatPivotPreset}_${this.csatNativePivotViewId || 0}`;
    }

    get csatNativePivotProps() {
        const searchViewId = (this.state.data.pivot_views && this.state.data.pivot_views.csat_search) || false;
        const domain = (this.state.data.satisfaction && this.state.data.satisfaction.domain) || [["id", "=", 0]];
        return {
            type: "pivot",
            resModel: "rating.rating",
            viewId: this.csatNativePivotViewId,
            searchViewId,
            domain,
            display: { controlPanel: false },
            useSampleModel: false,
            noContentHelp: false,
        };
    }

    setTicketsPivotPreset(key) {
        this.state.ticketsPivotPreset = key;
    }

    setCsatPivotPreset(key) {
        this.state.csatPivotPreset = key;
    }

    toggleExpand(mapName, rowKey) {
        const map = this.state[mapName];
        if (map) {
            map[rowKey] = !map[rowKey];
        }
    }

    isExpanded(mapName, rowKey) {
        const map = this.state[mapName];
        return Boolean(map && map[rowKey]);
    }

    pivotTotal(sectionKey, metricKey) {
        const pt = (this.state.data.tickets && this.state.data.tickets.pivot_totals) || {};
        return (pt[sectionKey] && pt[sectionKey][metricKey]) || 0;
    }

    pivotTotalText(sectionKey, metricKey, fallback = "0h 00m") {
        const pt = (this.state.data.tickets && this.state.data.tickets.pivot_totals) || {};
        return (pt[sectionKey] && pt[sectionKey][metricKey]) || fallback;
    }

    slaTotal(sectionKey, metricKey) {
        const pt = (this.state.data.sla && this.state.data.sla.pivot_totals) || {};
        return (pt[sectionKey] && pt[sectionKey][metricKey]) || 0;
    }

    csatTotal(sectionKey, metricKey) {
        const pt = (this.state.data.satisfaction && this.state.data.satisfaction.pivot_totals) || {};
        return (pt[sectionKey] && pt[sectionKey][metricKey]) || 0;
    }

    get activeScopeOptions() {
        const opts = this.state.data.filter_options || {};
        switch (this.state.scopeBy) {
            case "service_provider":
                return opts.service_providers || [];
            case "sub_service_provider":
                return opts.sub_service_providers || [];
            case "team":
                return opts.teams || [];
            case "service":
                return opts.services || [];
            case "channel":
                return opts.channels || [];
            case "case_type":
                return opts.case_types || [];
            case "agent":
                return opts.agents || [];
            default:
                return [];
        }
    }

    get scopeLabelText() {
        const map = {
            all: "All (Full Authorized Scope)",
            service_provider: "Service Provider",
            sub_service_provider: "Sub-service Provider",
            team: "Team",
            service: "Service",
            channel: "Channel",
            case_type: "Case Category",
            agent: "Agent",
        };
        return map[this.state.scopeBy] || "All";
    }

    destroyCharts() {
        Object.keys(this._charts).forEach((k) => {
            if (this._charts[k]) {
                this._charts[k].destroy();
                this._charts[k] = null;
            }
        });
    }

    _mountChart(key, canvasRef, config) {
        if (this._charts[key]) {
            this._charts[key].destroy();
            this._charts[key] = null;
        }
        const el = canvasRef && canvasRef.el;
        if (!el || typeof window.Chart === "undefined") {
            return;
        }
        this._charts[key] = new window.Chart(el.getContext("2d"), config);
    }

    renderAllCharts() {
        if (typeof window.Chart === "undefined" || this.state.loading) {
            return;
        }
        const showTickets = this.showSection("tickets");
        const showSla = this.showSection("sla");
        const showCsat = this.showSection("csat");

        if (showTickets && this.state.showSummaryCards) {
            const rr = this.state.data.resolution_ratio || {};
            this._mountChart("ratio", this.ratioChartCanvas, {
                type: "doughnut",
                data: {
                    labels: ["1st Resolution", "2nd Resolution", "Pending"],
                    datasets: [{
                        data: [
                            (rr.first && rr.first.count) || 0,
                            (rr.second && rr.second.count) || 0,
                            (rr.pending && rr.pending.count) || 0,
                        ],
                        backgroundColor: ["#425727", "#2b6cb0", "#c17540"],
                        borderWidth: 2,
                        borderColor: "#ffffff",
                    }],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: {
                        legend: { position: "bottom", labels: { boxWidth: 12, font: { size: 11 } } },
                    },
                },
            });
        } else if (this._charts.ratio) {
            this._charts.ratio.destroy();
            this._charts.ratio = null;
        }

        if (showTickets && this.state.showCharts) {
            const t = this.state.data.tickets || {};
            const rows = (t.by_service_provider || []).slice(0, 10);
            this._mountChart("ticketsPivot", this.ticketsPivotChartCanvas, {
                type: "bar",
                data: {
                    labels: rows.map((r) => (r.name || "").slice(0, 28)),
                    datasets: [
                        { label: "Escalated", data: rows.map((r) => r.escalated || 0), backgroundColor: "#d97706" },
                        { label: "In Progress", data: rows.map((r) => r.in_progress || 0), backgroundColor: "#2563eb" },
                        { label: "Resolved", data: rows.map((r) => r.resolved || 0), backgroundColor: "#16a34a" },
                        { label: "Closed", data: rows.map((r) => r.closed || 0), backgroundColor: "#64748b" },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    indexAxis: "y",
                    scales: {
                        x: { stacked: true, beginAtZero: true, ticks: { precision: 0 } },
                        y: { stacked: true },
                    },
                    plugins: {
                        legend: { position: "bottom", labels: { boxWidth: 11, font: { size: 11 } } },
                    },
                },
            });
        } else if (this._charts.ticketsPivot) {
            this._charts.ticketsPivot.destroy();
            this._charts.ticketsPivot = null;
        }

        if (showSla && this.state.showCharts) {
            const slaRows = ((this.state.data.sla && this.state.data.sla.by_policy) || []).slice(0, 10);
            this._mountChart("sla", this.slaChartCanvas, {
                type: "bar",
                data: {
                    labels: slaRows.map((r) => (r.name || "").slice(0, 28)),
                    datasets: [
                        { label: "Reached", data: slaRows.map((r) => r.reached || 0), backgroundColor: "#2f855a" },
                        { label: "In Progress", data: slaRows.map((r) => r.in_progress || 0), backgroundColor: "#2b6cb0" },
                        { label: "Failed", data: slaRows.map((r) => r.failed || 0), backgroundColor: "#c53030" },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    scales: {
                        x: { stacked: true },
                        y: { stacked: true, beginAtZero: true, ticks: { precision: 0 } },
                    },
                    plugins: {
                        legend: { position: "bottom", labels: { boxWidth: 11, font: { size: 11 } } },
                    },
                },
            });
        } else if (this._charts.sla) {
            this._charts.sla.destroy();
            this._charts.sla = null;
        }

        if (showCsat && this.state.showCharts) {
            const csatRows = ((this.state.data.satisfaction && this.state.data.satisfaction.by_service_provider) || []).slice(0, 10);
            this._mountChart("csat", this.csatChartCanvas, {
                type: "bar",
                data: {
                    labels: csatRows.map((r) => (r.name || "").slice(0, 26)),
                    datasets: [
                        { label: "5/5 Excellent", data: csatRows.map((r) => r.excellent || 0), backgroundColor: "#15803d" },
                        { label: "4/5 Good", data: csatRows.map((r) => r.good || 0), backgroundColor: "#22c55e" },
                        { label: "3/5 Average", data: csatRows.map((r) => r.average || 0), backgroundColor: "#eab308" },
                        { label: "2/5 Poor", data: csatRows.map((r) => r.poor || 0), backgroundColor: "#f97316" },
                        { label: "1/5 Very Poor", data: csatRows.map((r) => r.very_poor || 0), backgroundColor: "#dc2626" },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    scales: {
                        x: { stacked: true },
                        y: { stacked: true, beginAtZero: true, ticks: { precision: 0 } },
                    },
                    plugins: {
                        legend: { position: "bottom", labels: { boxWidth: 11, font: { size: 11 } } },
                    },
                },
            });
        } else if (this._charts.csat) {
            this._charts.csat.destroy();
            this._charts.csat = null;
        }
    }

    async loadReport() {
        this.state.loading = true;
        try {
            const res = await this.orm.call(
                "helpdesk.ticket.team",
                "retrieve_unified_report",
                [],
                {
                    period: this.state.period,
                    date_from: this.state.period === "custom" ? (this.state.dateFrom || false) : false,
                    date_to: this.state.period === "custom" ? (this.state.dateTo || false) : false,
                    scope_by: this.state.scopeBy,
                    scope_value: this.state.scopeValue || false,
                }
            );
            if (res) {
                this.state.data = res;
                this.state.loadedOnce = true;
                if (this.state.period !== "custom" && res.meta) {
                    this.state.dateFrom = res.meta.date_from || "";
                    this.state.dateTo = res.meta.date_to || "";
                }
                const now = new Date();
                this.state.lastUpdated = now.toLocaleTimeString([], {
                    hour: "2-digit",
                    minute: "2-digit",
                    second: "2-digit",
                });
            }
        } catch (err) {
            console.error("Failed to load unified helpdesk report:", err);
            this.notification.add(
                "Unable to load Helpdesk Report: " + (err.message || err),
                { type: "danger" }
            );
        } finally {
            this.state.loading = false;
        }
    }

    onPeriodChange(ev) {
        const period = ev.target.value || "month";
        this.setPeriod(period);
    }

    setPeriod(period) {
        this.state.period = period;
        if (period === "all") {
            this.state.dateFrom = "";
            this.state.dateTo = "";
            this.loadReport();
        } else if (period === "custom") {
            if (!this.state.dateFrom && !this.state.dateTo) {
                const today = new Date();
                const yyyy = today.getFullYear();
                const mm = String(today.getMonth() + 1).padStart(2, "0");
                const dd = String(today.getDate()).padStart(2, "0");
                this.state.dateFrom = `${yyyy}-${mm}-01`;
                this.state.dateTo = `${yyyy}-${mm}-${dd}`;
            }
            this.loadReport();
        } else {
            this.loadReport();
        }
    }

    onDateInputChange(field, ev) {
        this.state[field] = ev.target.value || "";
        this.state.period = "custom";
        this.loadReport();
    }

    onScopeByChange(ev) {
        this.state.scopeBy = ev.target.value || "all";
        this.state.scopeValue = "";
        if (this.state.scopeBy === "all") {
            this.loadReport();
        }
    }

    onScopeValueChange(ev) {
        this.state.scopeValue = ev.target.value || "";
        this.loadReport();
    }

    resetFilters() {
        this.state.period = "month";
        this.state.dateFrom = "";
        this.state.dateTo = "";
        this.state.scopeBy = "all";
        this.state.scopeValue = "";
        this.loadReport();
    }

    openSectionListView() {
        const pv = this.state.data.pivot_views || {};
        const lvs = pv.list_views || {};
        const sec = this.state.activeSection === "all" ? "tickets" : this.state.activeSection;

        if (sec === "sla") {
            const domain = (this.state.data.sla && this.state.data.sla.domain) || [["id", "=", 0]];
            return this.action.doAction({
                type: "ir.actions.act_window",
                name: "SLA Analysis (List)",
                res_model: "helpdesk.sla.status",
                views: [[lvs.sla || false, "list"]],
                search_view_id: pv.sla_search ? [pv.sla_search, "search"] : false,
                domain,
                context: { bunna_report_section: "sla" },
                target: "current",
            });
        }

        if (sec === "csat") {
            const domain = (this.state.data.satisfaction && this.state.data.satisfaction.domain) || [["id", "=", 0]];
            return this.action.doAction({
                type: "ir.actions.act_window",
                name: "Satisfaction Analysis (List)",
                res_model: "rating.rating",
                views: [
                    [lvs.csat || false, "list"],
                    [false, "form"],
                ],
                search_view_id: pv.csat_search ? [pv.csat_search, "search"] : false,
                domain,
                context: { bunna_report_section: "csat" },
                target: "current",
            });
        }

        const domain = (this.state.data.meta && this.state.data.meta.base_domain) || [];
        return this.action.doAction({
            type: "ir.actions.act_window",
            name: "Tickets (List)",
            res_model: "helpdesk.ticket",
            views: [
                [lvs.tickets || false, "list"],
                [false, "form"],
            ],
            search_view_id: pv.tickets_main_search ? [pv.tickets_main_search, "search"] : false,
            domain,
            context: { bunna_report_section: "tickets" },
            target: "current",
        });
    }

    openTicketIds(ids, title) {
        const domain = ids && ids.length ? [["id", "in", ids]] : [["id", "=", 0]];
        this.action.doAction({
            type: "ir.actions.act_window",
            name: title || "Helpdesk Tickets",
            res_model: "helpdesk.ticket",
            views: [
                [false, "pivot"],
                [false, "list"],
                [false, "graph"],
                [false, "form"],
            ],
            domain,
            target: "current",
        });
    }

    openTicketForm(ticketId) {
        if (!ticketId) return;
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "helpdesk.ticket",
            res_id: ticketId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    async exportExcel() {
        try {
            const action = await this.orm.call(
                "helpdesk.ticket.team",
                "action_export_unified_report_excel",
                [],
                {
                    period: this.state.period,
                    date_from: this.state.period === "custom" ? (this.state.dateFrom || false) : false,
                    date_to: this.state.period === "custom" ? (this.state.dateTo || false) : false,
                    scope_by: this.state.scopeBy,
                    scope_value: this.state.scopeValue || false,
                }
            );
            if (action && action.url) {
                this.action.doAction(action);
            }
        } catch (err) {
            console.error("Failed to export report:", err);
            this.notification.add(
                "Could not export Excel report: " + (err.message || err),
                { type: "danger" }
            );
        }
    }

    printReport() {
        window.print();
    }
}

registry.category("actions").add("bunna_helpdesk.unified_report", HelpdeskUnifiedReport);
