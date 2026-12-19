/** @odoo-module **/

import { Component, onWillStart, onMounted, onPatched, onWillUnmount, useState, useRef } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { loadBundle } from "@web/core/assets";

export class HrResignationDashboard extends Component {
    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.pieChart = null;
        this.barChart = null;
        this._pendingChartRender = false;
        this.state = useState({
            period: "all",
            dateFrom: "",
            dateTo: "",
            sepTypeId: "all",
            separationTypes: [],
            periodInfo: { key: "all", date_from: "", date_to: "", label: "All Time" },
            stats: {},
            charts: {},
            recent_resignations: [],
            clearance_bottlenecks: [],
        });
        
        this.pieChartCanvas = useRef("pieChartCanvas");
        this.barChartCanvas = useRef("barChartCanvas");

        onWillStart(async () => {
            await this.fetchDashboardData();

            try {
                await loadBundle("web.chartjs_lib");
            } catch (e) {
                console.error("Failed to load chart library bundle:", e);
            }
        });

        onMounted(() => {
            this._pendingChartRender = false;
            this.renderCharts();
        });

        onPatched(() => {
            if (this._pendingChartRender) {
                this._pendingChartRender = false;
                this.renderCharts();
            }
        });

        onWillUnmount(() => {
            this._destroyCharts();
        });
    }

    get hasPieData() {
        const data = this.state.charts && this.state.charts.pie && this.state.charts.pie.data;
        return Array.isArray(data) && data.some((val) => val > 0);
    }

    get hasBarData() {
        const data = this.state.charts && this.state.charts.bar && this.state.charts.bar.data;
        return Array.isArray(data) && data.some((val) => val > 0);
    }

    async fetchDashboardData() {
        try {
            const sepTypeId = (this.state.sepTypeId && this.state.sepTypeId !== "all")
                ? parseInt(this.state.sepTypeId, 10)
                : false;
            const data = await this.orm.call(
                "hr.resignation.dashboard",
                "get_dashboard_data",
                [],
                {
                    period: this.state.period,
                    date_from: this.state.dateFrom || false,
                    date_to: this.state.dateTo || false,
                    sep_type_id: sepTypeId,
                }
            );
            if (data) {
                this._pendingChartRender = true;
                this.state.periodInfo = data.period || { key: this.state.period, date_from: "", date_to: "", label: "" };
                if (Array.isArray(data.separation_types)) {
                    this.state.separationTypes = data.separation_types;
                }
                this.state.stats = data.stats || {};
                this.state.charts = data.charts || {};
                this.state.recent_resignations = data.recent_resignations || [];
                this.state.clearance_bottlenecks = data.clearance_bottlenecks || [];
            }
        } catch (e) {
            console.error("Failed to load resignation dashboard data:", e);
        }
    }

    _getLocalTodayIso() {
        const now = new Date();
        const year = now.getFullYear();
        const month = String(now.getMonth() + 1).padStart(2, "0");
        const day = String(now.getDate()).padStart(2, "0");
        return `${year}-${month}-${day}`;
    }

    async onPeriodChange(ev) {
        const val = ev.target.value;
        this.state.period = val;
        if (val !== "custom") {
            this.state.dateFrom = "";
            this.state.dateTo = "";
            await this.fetchDashboardData();
        } else {
            if (!this.state.dateFrom && !this.state.dateTo) {
                const today = this._getLocalTodayIso();
                this.state.dateFrom = today;
                this.state.dateTo = today;
            }
            await this.fetchDashboardData();
        }
    }

    async onCustomDateChange(field, ev) {
        if (field && ev && ev.target) {
            this.state[field] = ev.target.value || "";
        }
        if (this.state.period === "custom") {
            await this.fetchDashboardData();
        }
    }

    async onSepTypeChange(ev) {
        this.state.sepTypeId = (ev && ev.target && ev.target.value) ? ev.target.value : "all";
        await this.fetchDashboardData();
    }

    _destroyCharts() {
        if (this.pieChart) {
            this.pieChart.destroy();
            this.pieChart = null;
        }
        if (this.barChart) {
            this.barChart.destroy();
            this.barChart = null;
        }
    }

    renderCharts() {
        this._destroyCharts();
        if (typeof Chart === "undefined") {
            return;
        }
        if (this.pieChartCanvas.el && this.hasPieData) {
            this.pieChart = new Chart(this.pieChartCanvas.el, {
                type: 'doughnut',
                data: {
                    labels: this.state.charts.pie.labels,
                    datasets: [{
                        data: this.state.charts.pie.data,
                        backgroundColor: [
                            '#c17540', '#1d2b32', '#425727', '#726732', '#1e2917', '#541718'
                        ],
                        borderWidth: 1
                    }]
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    cutout: '60%',
                    plugins: {
                        legend: {
                            position: 'right',
                            labels: {
                                boxWidth: 12,
                                padding: 8,
                                font: {
                                    size: 12
                                }
                            }
                        }
                    }
                }
            });
        }

        if (this.barChartCanvas.el && this.hasBarData) {
            let barLabels = [...this.state.charts.bar.labels];
            let barData = [...this.state.charts.bar.data];
            
            // Pad the chart so few items don't spread across the entire screen
            while (barLabels.length < 20) {
                barLabels.push('');
                barData.push(null);
            }

            this.barChart = new Chart(this.barChartCanvas.el, {
                type: 'bar',
                data: {
                    labels: barLabels,
                    datasets: [{
                        label: 'Resignations',
                        data: barData,
                        backgroundColor: [
                            '#c17540', '#1d2b32', '#425727', '#726732', '#1e2917', '#541718',
                            '#c17540', '#1d2b32', '#425727', '#726732', '#1e2917', '#541718'
                        ],
                        borderRadius: 4,
                        maxBarThickness: 30,
                        barPercentage: 1.0,
                        categoryPercentage: 0.95
                    }]
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: {
                        legend: {
                            display: false
                        }
                    },
                    scales: {
                        x: {
                            grid: {
                                display: false
                            },
                            ticks: {
                                font: {
                                    size: 10
                                }
                            }
                        },
                        y: {
                            beginAtZero: true,
                            suggestedMax: 5,
                            ticks: {
                                stepSize: 1,
                                font: {
                                    size: 10
                                }
                            }
                        }
                    }
                }
            });
        }

    }

    openResignations(type) {
        let domain = [];
        let name = "Resignation Requests";
        let res_model = "hr.resignation";

        if (type === 'draft') {
            domain = [['state', 'in', ['draft', 'submitted']]];
            name = "Draft / Submitted Requests";
        } else if (type === 'manager_approved') {
            domain = [['state', '=', 'manager_approved']];
            name = "Manager Approved Requests";
        } else if (type === 'approved') {
            domain = [['state', 'in', ['approved', 'release_date_set', 'handover_completed']]];
            name = "HR Approved Requests";
        } else if (type === 'clearance_in_progress') {
            domain = [['state', '=', 'clearance_in_progress']];
            name = "Clearance In Progress";
        } else if (type === 'cleared_awaiting_settlement') {
            domain = [['state', '=', 'cleared'], ['settlement_id', '=', false]];
            name = "Clearance Completed";
        } else if (type === 'settlement_in_progress') {
            res_model = "hr.resignation.settlement";
            domain = [['state', 'in', ['draft', 'waiting_audit']]];
            name = "Settlement In Progress";
        } else if (type === 'liability_due') {
            domain = [['id', 'in', this.state.stats.liability_due_ids || []]];
            name = "Liability Due (Employee Owes Bank)";
        } else if (type === 'partial_od') {
            domain = [['id', 'in', this.state.stats.partial_od_ids || []]];
            name = "Partial Payment (Remaining OD Left)";
        } else if (type === 'payment_completed') {
            domain = [['id', 'in', this.state.stats.payment_completed_ids || []]];
            name = "Payment Completed";
        } else if (type === 'completed') {
            domain = [['id', 'in', this.state.stats.completed_ids || []]];
            name = "Completed Requests";
        } else if (type === 'waiting_payment') {
            res_model = "hr.resignation.settlement";
            domain = [['state', '=', 'waiting_payment']];
            name = "Waiting Payment";
        } else if (type === 'overdue') {
            res_model = "hr.resignation.clearance";
            domain = [['state', '=', 'pending'], ['is_overdue', '=', true]];
            name = "Overdue Clearances";
        } else {
            domain = [];
            name = "All Requests";
        }

        const pInfo = this.state.periodInfo || {};
        const dateField = res_model === "hr.resignation" ? "application_date" : "resignation_id.application_date";
        if (pInfo.date_from) {
            domain = [...domain, [dateField, ">=", pInfo.date_from]];
        }
        if (pInfo.date_to) {
            domain = [...domain, [dateField, "<=", pInfo.date_to]];
        }
        if (this.state.sepTypeId && this.state.sepTypeId !== "all") {
            const sepField = res_model === "hr.resignation" ? "resignation_type_id" : "resignation_id.resignation_type_id";
            domain = [...domain, [sepField, "=", parseInt(this.state.sepTypeId, 10)]];
        }

        this.action.doAction({
            type: "ir.actions.act_window",
            name: name,
            res_model: res_model,
            views: [[false, "list"], [false, "form"]],
            domain: domain,
            context: { create: false },
            target: "current",
        });
    }

    onKpiClick(ev) {
        const domain = ev.currentTarget.dataset.domain;
        this.openResignations(domain);
    }

    openResignationRecord(id) {
        if (!id) return;
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "hr.resignation",
            res_id: id,
            views: [[false, "form"]],
            context: { create: false },
            target: "current",
        });
    }
}
HrResignationDashboard.template = "hr_resignation.Dashboard";
registry.category("actions").add("hr_resignation_dashboard_action", HrResignationDashboard);