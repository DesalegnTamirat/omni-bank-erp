/** @odoo-module **/

import { Component, onWillStart, useState, useRef, useEffect } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { loadJS } from "@web/core/assets";

export class PerformanceDashboard extends Component {
    static template = "performance_management.PerformanceDashboard";

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({
            loading: true,
            filters: {
                fiscal_year_id: null,
                appraisal_period_id: null,
                tier: 'all',
                operating_unit_id: null,
                department_id: null,
            },
            data: null,
            error: null,
            watchlist_tab: 'pending',
            coverageModal: {
                isOpen: false,
                tier: 't2',
                filter: 'all',
                search: '',
            },
        });

        this.bellCurveCanvas = useRef("bellCurveChart");
        this.perspectiveCanvas = useRef("perspectiveChart");
        this.deptScoresCanvas = useRef("deptScoresChart");
        this.ouScoresCanvas = useRef("ouScoresChart");

        this.charts = {};

        onWillStart(async () => {
            await this.ensureChartJs();
            await this.loadData();
        });

        useEffect(
            () => {
                if (!this.state.loading && this.state.data) {
                    // Give DOM a frame to ensure canvases are mounted and sized
                    const timer = setTimeout(() => {
                        this.renderCharts();
                    }, 50);
                    return () => clearTimeout(timer);
                }
            },
            () => [this.state.loading, this.state.data]
        );
    }

    async ensureChartJs() {
        if (typeof Chart !== "undefined") return;
        try {
            await loadJS("/web/static/lib/Chart/Chart.js");
        } catch (e) {
            console.warn("Chart.js loading fallback", e);
        }
    }

    async loadData() {
        this.state.loading = true;
        this.state.error = null;
        try {
            const data = await this.orm.call(
                "performance.dashboard",
                "get_dashboard_data",
                [],
                { filters: this.state.filters }
            );
            this.state.data = data;
            if (data && data.filters) {
                if (!this.state.filters.fiscal_year_id && data.filters.selected_fiscal_year_id) {
                    this.state.filters.fiscal_year_id = data.filters.selected_fiscal_year_id;
                }
                if (data.filters.tier_readonly && data.filters.selected_tier) {
                    this.state.filters.tier = data.filters.selected_tier;
                }
                if (data.filters.operating_unit_readonly && data.filters.selected_operating_unit_id) {
                    this.state.filters.operating_unit_id = data.filters.selected_operating_unit_id;
                }
                if (!data.filters.show_department_filter) {
                    this.state.filters.department_id = null;
                }
            }
        } catch (error) {
            console.error("Failed to load dashboard data", error);
            this.state.error = (error && (error.data?.message || error.message)) || "Unable to load performance dashboard data.";
        } finally {
            this.state.loading = false;
        }
    }

    async onRefreshClick() {
        await this.ensureChartJs();
        await this.loadData();
    }

    async onFilterChange(filterKey, ev) {
        if (this.state.data && this.state.data.filters) {
            if (filterKey === 'tier' && this.state.data.filters.tier_readonly) {
                return;
            }
            if (filterKey === 'operating_unit_id' && this.state.data.filters.operating_unit_readonly) {
                return;
            }
        }
        const value = ev.target.value;
        this.state.filters[filterKey] = (value === "" || value === "all") ? (filterKey === "tier" ? "all" : null) : (filterKey === "tier" ? value : parseInt(value));
        if (filterKey === 'operating_unit_id') {
            this.state.filters.department_id = null;
        }
        await this.loadData();
    }

    async renderCharts() {
        if (!this.state.data) return;
        await this.ensureChartJs();
        if (typeof Chart === "undefined") {
            console.warn("Chart.js is still not loaded");
            return;
        }

        // Destroy old chart instances
        Object.values(this.charts).forEach(chart => {
            if (chart && typeof chart.destroy === "function") {
                chart.destroy();
            }
        });
        this.charts = {};
        const gridColor = '#f1f3f6';
        const tickColor = '#64748b';

        // 1. Bell Curve Chart (Doughnut)
        if (this.bellCurveCanvas.el) {
            const ctx = this.bellCurveCanvas.el.getContext("2d");
            const bc = this.state.data.charts.bell_curve;
            const totalRankings = (bc.data || []).reduce((a, b) => a + (Number(b) || 0), 0);

            const labels = totalRankings === 0 ? ['No Evaluated Records Yet'] : bc.labels;
            const data = totalRankings === 0 ? [1] : bc.data;
            const bgColors = totalRankings === 0 ? ['#e6e8ec'] : ['#425727', '#c8922d', '#b85d32', '#7f1d1d'];

            this.charts.bellCurve = new Chart(ctx, {
                type: 'doughnut',
                data: {
                    labels: labels,
                    datasets: [{
                        data: data,
                        backgroundColor: bgColors,
                        borderColor: '#ffffff',
                        borderWidth: 3,
                        hoverOffset: 6,
                    }]
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    cutout: '66%',
                    plugins: {
                        legend: {
                            position: 'bottom',
                            labels: {
                                usePointStyle: true,
                                pointStyle: 'circle',
                                padding: 16,
                                color: '#334155',
                                font: { size: 11.5, weight: '600' },
                            }
                        }
                    }
                }
            });
        }

        // 2. Perspective Chart (Bar)
        if (this.perspectiveCanvas.el) {
            const ctx = this.perspectiveCanvas.el.getContext("2d");
            const p = this.state.data.charts.perspective;
            const labels = (p.labels && p.labels.length) ? p.labels : ['Financial', 'Stakeholder', 'Internal Process', 'Learning & Growth'];
            const target = (p.target && p.target.length) ? p.target : [0, 0, 0, 0];
            const accomplished = (p.accomplished && p.accomplished.length) ? p.accomplished : [0, 0, 0, 0];

            this.charts.perspective = new Chart(ctx, {
                type: 'bar',
                data: {
                    labels: labels,
                    datasets: [
                        {
                            label: 'Target Value',
                            data: target,
                            backgroundColor: 'rgba(200, 146, 45, 0.35)',
                            borderColor: '#c8922d',
                            borderWidth: 1.5,
                            borderRadius: 6,
                        },
                        {
                            label: 'Accomplished Value',
                            data: accomplished,
                            backgroundColor: 'rgba(66, 87, 39, 0.88)',
                            borderColor: '#425727',
                            borderWidth: 1,
                            borderRadius: 6,
                        }
                    ]
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: {
                        legend: {
                            position: 'top',
                            align: 'end',
                            labels: {
                                usePointStyle: true,
                                pointStyle: 'circle',
                                color: '#334155',
                                font: { size: 11.5, weight: '600' },
                            }
                        }
                    },
                    scales: {
                        x: {
                            grid: { display: false },
                            ticks: { color: tickColor, font: { size: 11, weight: '600' } },
                        },
                        y: {
                            beginAtZero: true,
                            suggestedMax: 100,
                            grid: { color: gridColor },
                            ticks: { color: tickColor, font: { size: 11 } },
                        }
                    }
                }
            });
        }

        // 3. Department Scores Chart
        if (this.deptScoresCanvas.el) {
            const ctx = this.deptScoresCanvas.el.getContext("2d");
            const ds = this.state.data.charts.department_scores;
            const labels = (ds.labels && ds.labels.length) ? ds.labels : ['No Evaluated Departments'];
            const data = (ds.data && ds.data.length) ? ds.data : [0];

            this.charts.deptScores = new Chart(ctx, {
                type: 'bar',
                data: {
                    labels: labels,
                    datasets: [{
                        label: 'Avg Score (%)',
                        data: data,
                        backgroundColor: '#425727',
                        borderRadius: 5,
                        maxBarThickness: 22,
                    }]
                },
                options: {
                    indexAxis: 'y',
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: {
                        legend: { display: false },
                    },
                    scales: {
                        x: {
                            beginAtZero: true,
                            max: 100,
                            grid: { color: gridColor },
                            ticks: { color: tickColor, font: { size: 11 } },
                        },
                        y: {
                            grid: { display: false },
                            ticks: { color: '#334155', font: { size: 11, weight: '600' } },
                        }
                    }
                }
            });
        }

        // 4. Operating Unit Scores Chart
        if (this.ouScoresCanvas.el) {
            const ctx = this.ouScoresCanvas.el.getContext("2d");
            const os = this.state.data.charts.ou_scores;
            const labels = (os.labels && os.labels.length) ? os.labels : ['No Evaluated Units'];
            const data = (os.data && os.data.length) ? os.data : [0];

            this.charts.ouScores = new Chart(ctx, {
                type: 'bar',
                data: {
                    labels: labels,
                    datasets: [{
                        label: 'Avg Score (%)',
                        data: data,
                        backgroundColor: '#7c321a',
                        borderRadius: 5,
                        maxBarThickness: 22,
                    }]
                },
                options: {
                    indexAxis: 'y',
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: {
                        legend: { display: false },
                    },
                    scales: {
                        x: {
                            beginAtZero: true,
                            max: 100,
                            grid: { color: gridColor },
                            ticks: { color: tickColor, font: { size: 11 } },
                        },
                        y: {
                            grid: { display: false },
                            ticks: { color: '#334155', font: { size: 11, weight: '600' } },
                        }
                    }
                }
            });
        }
    }

    openRecord(model, resId) {
        this.action.doAction({
            type: 'ir.actions.act_window',
            res_model: model,
            res_id: resId,
            views: [[false, 'form']],
            target: 'current',
        });
    }

    openFilteredList(model, domain, name) {
        this.action.doAction({
            name: name,
            type: 'ir.actions.act_window',
            res_model: model,
            domain: domain,
            views: [[false, 'list'], [false, 'kanban'], [false, 'form']],
            target: 'current',
        });
    }

    openMyScorecard() {
        const sc = this.state.data && this.state.data.employee_data && this.state.data.employee_data.scorecard;
        if (sc && sc.id) {
            this.openRecord('t3.scorecard', sc.id);
        } else {
            this.openFilteredList('t3.scorecard', [], 'My Tier 3 Scorecards');
        }
    }

    openMyAppraisal() {
        const app = this.state.data && this.state.data.employee_data && this.state.data.employee_data.appraisal;
        if (app && app.id) {
            this.openRecord('t3.appraisal', app.id);
        } else {
            this.openFilteredList('t3.appraisal', [], 'My Tier 3 Appraisals');
        }
    }

    openMyFeedbacks() {
        const fb = this.state.data && this.state.data.employee_data && this.state.data.employee_data.feedback;
        if (fb && fb.id && fb.state === 'submitted') {
            this.openRecord('supervisor.feedback', fb.id);
        } else {
            this.openFilteredList('supervisor.feedback', [], 'My Supervisor Feedback');
        }
    }

    openMyStatusList(model, stateKey, title) {
        const domain = [];
        if (this.state.filters.fiscal_year_id) {
            domain.push(['fiscal_year_id', '=', this.state.filters.fiscal_year_id]);
        }
        if (this.state.filters.appraisal_period_id) {
            domain.push(['appraisal_period_id', '=', this.state.filters.appraisal_period_id]);
        }
        if (stateKey === 'accepted') {
            domain.push(['state', 'in', ['accepted', 'auto_accepted']]);
        } else if (stateKey === 'confirmed' && model === 't3.scorecard') {
            domain.push(['state', 'in', ['confirmed', 'appraisal_started', 'completed']]);
        } else if (stateKey) {
            domain.push(['state', '=', stateKey]);
        }
        this.openFilteredList(model, domain, title);
    }

    openScorecardsCard() {
        const tier = this.state.filters.tier;
        let model = 't3.scorecard';
        let name = 'Tier 3 Employee Scorecards';
        if (tier === 't1') {
            model = 'corporate.scorecard';
            name = 'Tier 1 Corporate Scorecards';
        } else if (tier === 't2') {
            model = 't2.scorecard';
            name = 'Tier 2 Division Scorecards';
        } else {
            if (this.state.data && this.state.data.tier_governance) {
                const tg = this.state.data.tier_governance;
                if (tg.planning.tier1.scorecards.total > 0 && tg.planning.tier2.scorecards.total === 0 && tg.hr.tier3.scorecards.total === 0) {
                    model = 'corporate.scorecard';
                    name = 'Tier 1 Corporate Scorecards';
                } else if (tg.planning.tier2.scorecards.total > 0 && tg.hr.tier3.scorecards.total === 0) {
                    model = 't2.scorecard';
                    name = 'Tier 2 Division Scorecards';
                }
            }
        }

        const domain = [];
        if (this.state.filters.fiscal_year_id) {
            domain.push(['fiscal_year_id', '=', this.state.filters.fiscal_year_id]);
        }
        if (this.state.filters.appraisal_period_id) {
            domain.push(['appraisal_period_id', '=', this.state.filters.appraisal_period_id]);
        }
        if (this.state.filters.operating_unit_id) {
            domain.push(['operating_unit_id', '=', this.state.filters.operating_unit_id]);
        }
        if (this.state.filters.department_id) {
            domain.push(['department_id', '=', this.state.filters.department_id]);
        }
        this.openFilteredList(model, domain, name);
    }

    openAppraisalsCard() {
        const tier = this.state.filters.tier;
        let model = 't3.appraisal';
        let name = 'Tier 3 Employee Appraisals';
        if (tier === 't1') {
            model = 'corporate.appraisal';
            name = 'Tier 1 Corporate Appraisals';
        } else if (tier === 't2') {
            model = 't2.appraisal';
            name = 'Tier 2 Division Appraisals';
        } else {
            if (this.state.data && this.state.data.tier_governance) {
                const tg = this.state.data.tier_governance;
                if (tg.planning.tier1.appraisals.total > 0 && tg.planning.tier2.appraisals.total === 0 && tg.hr.tier3.appraisals.total === 0) {
                    model = 'corporate.appraisal';
                    name = 'Tier 1 Corporate Appraisals';
                } else if (tg.planning.tier2.appraisals.total > 0 && tg.hr.tier3.appraisals.total === 0) {
                    model = 't2.appraisal';
                    name = 'Tier 2 Division Appraisals';
                }
            }
        }

        const domain = [];
        if (this.state.filters.fiscal_year_id) {
            domain.push(['fiscal_year_id', '=', this.state.filters.fiscal_year_id]);
        }
        if (this.state.filters.appraisal_period_id) {
            domain.push(['appraisal_period_id', '=', this.state.filters.appraisal_period_id]);
        }
        if (this.state.filters.operating_unit_id) {
            domain.push(['operating_unit_id', '=', this.state.filters.operating_unit_id]);
        }
        if (this.state.filters.department_id) {
            domain.push(['department_id', '=', this.state.filters.department_id]);
        }
        this.openFilteredList(model, domain, name);
    }

    openRejectionsOrPending(target) {
        const state = target || (this.state.data && this.state.data.kpis && this.state.data.kpis.pending_count > 0 ? 'notified' : 'rejected');
        const isPending = state === 'notified';
        const list = isPending ? (this.state.data && this.state.data.tables ? this.state.data.tables.pending : []) : (this.state.data && this.state.data.tables ? this.state.data.tables.rejections : []);

        if (list && list.length > 0) {
            // Count records per model in the list
            const modelCounts = {};
            for (const item of list) {
                modelCounts[item.model] = (modelCounts[item.model] || 0) + 1;
            }

            // Prioritize matching selected tier filter
            let bestModel = null;
            const tier = this.state.filters.tier;
            if (tier === 't1') {
                bestModel = Object.keys(modelCounts).find(m => m.includes('corporate'));
            } else if (tier === 't2') {
                bestModel = Object.keys(modelCounts).find(m => m.includes('t2'));
            } else if (tier === 't3') {
                bestModel = Object.keys(modelCounts).find(m => m.includes('t3'));
            }

            if (!bestModel) {
                bestModel = Object.entries(modelCounts).sort((a, b) => b[1] - a[1])[0][0];
            }

            const modelTitles = {
                'corporate.scorecard': isPending ? 'T1 Corporate Scorecards - Pending Acceptance' : 'T1 Corporate Scorecards - Rejected',
                'corporate.appraisal': isPending ? 'T1 Corporate Appraisals - Pending Acceptance' : 'T1 Corporate Appraisals - Rejected',
                't2.scorecard': isPending ? 'Tier 2 Scorecards - Pending Acceptance' : 'Tier 2 Scorecards - Rejected',
                't2.appraisal': isPending ? 'Tier 2 Appraisals - Pending Acceptance' : 'Tier 2 Appraisals - Rejected',
                't3.scorecard': isPending ? 'Tier 3 Scorecards - Pending Acceptance' : 'Tier 3 Scorecards - Rejected',
                't3.appraisal': isPending ? 'Tier 3 Appraisals - Pending Acceptance' : 'Tier 3 Appraisals - Rejected',
            };

            const matchingIds = list.filter(i => i.model === bestModel).map(i => i.id);
            const domain = [['id', 'in', matchingIds]];
            this.openFilteredList(bestModel, domain, modelTitles[bestModel] || (isPending ? 'Pending Acceptance' : 'Rejected Records'));
            return;
        }

        // If list is empty, open based on tier filter or first available model
        const tier = this.state.filters.tier;
        let model = 't3.scorecard';
        let name = isPending ? 'Tier 3 Pending Scorecards' : 'Tier 3 Rejected Scorecards';
        if (tier === 't1') {
            model = 'corporate.scorecard';
            name = isPending ? 'T1 Corporate Pending Scorecards' : 'T1 Corporate Rejections';
        } else if (tier === 't2') {
            model = 't2.scorecard';
            name = isPending ? 'Tier 2 Pending Scorecards' : 'Tier 2 Rejections';
        }
        const domain = [['state', '=', state]];
        if (this.state.filters.fiscal_year_id) {
            domain.push(['fiscal_year_id', '=', this.state.filters.fiscal_year_id]);
        }
        if (this.state.filters.appraisal_period_id) {
            domain.push(['appraisal_period_id', '=', this.state.filters.appraisal_period_id]);
        }
        this.openFilteredList(model, domain, name);
    }

    setWatchlistTab(tab) {
        this.state.watchlist_tab = tab;
    }

    openTierStatusList(model, state, title) {
        const domain = [];
        if (state && state !== 'all') {
            if (state === 'confirmed' && model.includes('scorecard')) {
                domain.push(['state', 'in', ['confirmed', 'appraisal_started']]);
            } else {
                domain.push(['state', '=', state]);
            }
        }
        if (this.state.filters.fiscal_year_id) {
            domain.push(['fiscal_year_id', '=', this.state.filters.fiscal_year_id]);
        }
        if (this.state.filters.appraisal_period_id) {
            domain.push(['appraisal_period_id', '=', this.state.filters.appraisal_period_id]);
        }
        if (this.state.filters.operating_unit_id) {
            domain.push(['operating_unit_id', '=', this.state.filters.operating_unit_id]);
        }
        if (this.state.filters.department_id) {
            domain.push(['department_id', '=', this.state.filters.department_id]);
        }
        this.openFilteredList(model, domain, title);
    }

    /**
     * Opens interactive modal drilldown for Coverage Tracker.
     * @param {string} tier  - 't1' | 't2' | 't3'
     * @param {string} filter - 'all' | 'covered' | 'missing'
     */
    openCoverageModal(tier, filter = 'all') {
        this.state.coverageModal.isOpen = true;
        this.state.coverageModal.tier = tier;
        this.state.coverageModal.filter = filter;
        this.state.coverageModal.search = '';
    }

    openCoverageList(tier, filter) {
        this.openCoverageModal(tier, filter);
    }

    closeCoverageModal() {
        this.state.coverageModal.isOpen = false;
        this.state.coverageModal.search = '';
    }

    setCoverageModalFilter(filter) {
        this.state.coverageModal.filter = filter;
    }

    onCoverageModalSearch(ev) {
        this.state.coverageModal.search = (ev.target.value || '').toLowerCase().trim();
    }

    getFilteredCoverageItems() {
        const pc = this.state.data && this.state.data.position_coverage;
        if (!pc) return [];
        const tierKey = this.state.coverageModal.tier === 't1' ? 'tier1' : (this.state.coverageModal.tier === 't2' ? 'tier2' : 'tier3');
        const tierData = pc[tierKey];
        if (!tierData) return [];

        let items = [];
        if (this.state.coverageModal.filter === 'covered') {
            items = tierData.covered || [];
        } else if (this.state.coverageModal.filter === 'missing') {
            items = tierData.uncovered || [];
        } else {
            items = tierData.all || [];
        }

        const q = (this.state.coverageModal.search || '').toLowerCase();
        if (!q) return items;

        return items.filter(item => {
            const title = (item.title || '').toLowerCase();
            const dept = (item.department || '').toLowerCase();
            const mgr = (item.manager_name || '').toLowerCase();
            const wut = (item.work_unit_type || '').toLowerCase();
            return title.includes(q) || dept.includes(q) || mgr.includes(q) || wut.includes(q);
        });
    }

    openScorecardsForJob(jobId, jobTitle) {
        this.closeCoverageModal();
        const domain = [['job_id', '=', jobId]];
        if (this.state.filters.fiscal_year_id) {
            domain.push(['fiscal_year_id', '=', this.state.filters.fiscal_year_id]);
        }
        if (this.state.filters.appraisal_period_id) {
            domain.push(['appraisal_period_id', '=', this.state.filters.appraisal_period_id]);
        }
        this.openFilteredList('t3.scorecard', domain, `Tier 3 – Scorecards for ${jobTitle}`);
    }

    openScorecardDirect(model, scId) {
        this.closeCoverageModal();
        if (!scId) return;
        this.openRecord(model, scId);
    }

    createNewScorecardFor(tier, item) {
        this.closeCoverageModal();
        let model = 't3.scorecard';
        const context = {};
        if (this.state.filters.fiscal_year_id) {
            context.default_fiscal_year_id = this.state.filters.fiscal_year_id;
        }
        if (this.state.filters.appraisal_period_id) {
            context.default_appraisal_period_id = this.state.filters.appraisal_period_id;
        }

        if (tier === 't1') {
            model = 'corporate.scorecard';
        } else if (tier === 't2') {
            model = 't2.scorecard';
            if (item && item.id) {
                context.default_operating_unit_id = item.id;
            }
        } else if (tier === 't3') {
            model = 't3.scorecard';
            if (item && item.id) {
                context.default_job_id = item.id;
            }
        }

        this.action.doAction({
            name: 'Create Scorecard',
            type: 'ir.actions.act_window',
            res_model: model,
            views: [[false, 'form']],
            context: context,
            target: 'current',
        });
    }
}

registry.category("actions").add("performance_dashboard_client_action", PerformanceDashboard);
