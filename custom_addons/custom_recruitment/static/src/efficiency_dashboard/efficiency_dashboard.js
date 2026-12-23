/** @odoo-module **/

import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { Component, onWillStart, onMounted, useState, useRef } from "@odoo/owl";
import { loadBundle } from "@web/core/assets";
import { _t } from "@web/core/l10n/translation";

export class RecruitmentEfficiencyDashboard extends Component {
    static template = "custom_recruitment.RecruitmentEfficiencyDashboard";

    setup() {
        this.orm = useService("orm");
        this.actionService = useService("action");

        this.ttfChartRef = useRef("ttfChart");
        this.targetChartRef = useRef("targetChart");
        this.statusChartRef = useRef("statusChart");
        this.orgChartRef = useRef("orgChart");

        this.charts = {};

        this.state = useState({
            loading: true,
            showVacancyDetails: false,
            selectedYear: "",
            selectedQuarter: "",
            selectedVacancyType: "",
            selectedVacancyId: "",
            selectedDepartment: "",
            selectedOperatingUnit: "",
            selectedStatus: "",
            filters: {
                years: [],
                quarters: [],
                vacancy_types: [],
                vacancy_references: [],
                statuses: [],
                departments: [],
                operating_units: [],
            },
            summary: {
                total_opened: 0,
                total_filled: 0,
                total_in_progress: 0,
                total_cancelled_closed: 0,
                total_targeted: 0,
                target_source: "",
                efficiency_rate: 0,
                target_efficiency_rate: 0,
                vacancy_fill_rate: 0,
                promo_efficiency_rate: 0,
                external_efficiency_rate: 0,
                promo_opened: 0,
                promo_filled: 0,
                external_opened: 0,
                external_filled: 0,
                avg_time_to_fill: 0,
                min_time_to_fill: 0,
                max_time_to_fill: 0,
                promo_count: 0,
                external_count: 0,
                complete_lifecycle_count: 0,
                missing_milestone_vac_count: 0,
                delayed_vac_count: 0,
            },
            vacancyRows: [],
            userInfo: { name: "", department: "", role_label: "", avatar_url: "" },
        });

        onWillStart(async () => {
            await loadBundle("web.chartjs_lib");
            const [opts, info] = await Promise.all([
                this.orm.call(
                    "recruitment.efficiency.dashboard.service",
                    "get_filter_options",
                    []
                ),
                this.orm.call(
                    "recruitment.manpower.dashboard.service",
                    "get_logged_user_profile",
                    []
                ).catch(() => null),
            ]);
            this.state.filters = opts || this.state.filters;
            if (info) {
                this.state.userInfo = info;
            }
        });

        onMounted(async () => {
            await this._fetchData();
        });
    }

    _filterKwargs() {
        return {
            year: this.state.selectedYear ? parseInt(this.state.selectedYear) : null,
            quarter: this.state.selectedQuarter ? parseInt(this.state.selectedQuarter) : null,
            vacancy_type: this.state.selectedVacancyType || null,
            vacancy_id: this.state.selectedVacancyId ? parseInt(this.state.selectedVacancyId) : null,
            department_id: this.state.selectedDepartment ? parseInt(this.state.selectedDepartment) : null,
            operating_unit_id: this.state.selectedOperatingUnit ? parseInt(this.state.selectedOperatingUnit) : null,
            status: this.state.selectedStatus || null,
        };
    }

    get filteredVacancyReferences() {
        const refs = this.state.filters.vacancy_references || [];
        if (!this.state.selectedVacancyType) {
            return refs;
        }
        return refs.filter((r) => !r.scope_type || r.scope_type === this.state.selectedVacancyType);
    }

    async _fetchData() {
        this.state.loading = true;
        try {
            const res = await this.orm.call(
                "recruitment.efficiency.dashboard.service",
                "get_efficiency_metrics",
                [],
                this._filterKwargs()
            );
            this.state.summary = res.summary || this.state.summary;
            this.state.vacancyRows = res.vacancy_rows || [];
            this.state.loading = false;
            setTimeout(() => this._renderCharts(res.charts), 50);
        } catch (err) {
            console.error("Failed to fetch recruitment efficiency metrics:", err);
            this.state.loading = false;
        }
    }

    async onVacancyTypeChange() {
        if (this.state.selectedVacancyId) {
            const match = this.filteredVacancyReferences.some(
                (r) => String(r.id) === String(this.state.selectedVacancyId)
            );
            if (!match) {
                this.state.selectedVacancyId = "";
            }
        }
        await this._fetchData();
    }

    async onFilterChange() {
        await this._fetchData();
    }

    toggleVacancyDetails() {
        this.state.showVacancyDetails = !this.state.showVacancyDetails;
    }

    async onResetFilters() {
        this.state.selectedYear = "";
        this.state.selectedQuarter = "";
        this.state.selectedVacancyType = "";
        this.state.selectedVacancyId = "";
        this.state.selectedDepartment = "";
        this.state.selectedOperatingUnit = "";
        this.state.selectedStatus = "";
        await this._fetchData();
    }

    async onExportExcel() {
        const action = await this.orm.call(
            "recruitment.efficiency.dashboard.service",
            "export_efficiency_excel",
            [],
            this._filterKwargs()
        );
        if (action) {
            await this.actionService.doAction(action);
        }
    }

    openVacancy(vacancyId) {
        if (!vacancyId) return;
        this.actionService.doAction({
            type: "ir.actions.act_window",
            res_model: "job.vacancy",
            res_id: vacancyId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    _destroyChart(key) {
        if (this.charts[key]) {
            this.charts[key].destroy();
            this.charts[key] = null;
        }
    }

    _renderCharts(chartsData) {
        if (!chartsData || !window.Chart) return;

        if (this.ttfChartRef.el) {
            this._destroyChart("ttf");
            this.charts.ttf = new window.Chart(this.ttfChartRef.el.getContext("2d"), {
                type: "line",
                data: {
                    labels: chartsData.ttf_trend.labels,
                    datasets: [
                        {
                            label: _t("Avg Time-to-Fill (Days)"),
                            data: chartsData.ttf_trend.avg_days,
                            borderColor: "#425727",
                            backgroundColor: "rgba(66, 87, 39, 0.14)",
                            tension: 0.3,
                            fill: true,
                        },
                        {
                            label: _t("Vacancies Filled"),
                            data: chartsData.ttf_trend.filled_counts,
                            borderColor: "#c17540",
                            backgroundColor: "rgba(193, 117, 64, 0.12)",
                            tension: 0.3,
                            yAxisID: "y1",
                        },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    scales: {
                        y: { beginAtZero: true, title: { display: true, text: _t("Days") } },
                        y1: { beginAtZero: true, position: "right", grid: { drawOnChartArea: false }, ticks: { precision: 0 } },
                    },
                },
            });
        }

        if (this.targetChartRef.el) {
            this._destroyChart("target");
            this.charts.target = new window.Chart(this.targetChartRef.el.getContext("2d"), {
                type: "bar",
                data: {
                    labels: chartsData.target_vs_actual.labels,
                    datasets: [
                        { label: _t("Targeted"), data: chartsData.target_vs_actual.targeted, backgroundColor: "#1d2b32", borderRadius: 4 },
                        { label: _t("Filled"), data: chartsData.target_vs_actual.filled, backgroundColor: "#425727", borderRadius: 4 },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    scales: { y: { beginAtZero: true, ticks: { precision: 0 } } },
                },
            });
        }

        if (this.statusChartRef.el) {
            this._destroyChart("status");
            this.charts.status = new window.Chart(this.statusChartRef.el.getContext("2d"), {
                type: "doughnut",
                data: {
                    labels: chartsData.status_distribution.labels,
                    datasets: [{
                        data: chartsData.status_distribution.data,
                        backgroundColor: chartsData.status_distribution.colors,
                        borderColor: "#ffffff",
                        borderWidth: 2,
                    }],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    cutout: "65%",
                    plugins: { legend: { position: "bottom" } },
                },
            });
        }

        if (this.orgChartRef.el) {
            this._destroyChart("org");
            this.charts.org = new window.Chart(this.orgChartRef.el.getContext("2d"), {
                type: "bar",
                data: {
                    labels: chartsData.org_comparison.labels,
                    datasets: [
                        { label: _t("Opened"), data: chartsData.org_comparison.opened, backgroundColor: "#726732", borderRadius: 4 },
                        { label: _t("Filled"), data: chartsData.org_comparison.filled, backgroundColor: "#425727", borderRadius: 4 },
                    ],
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    scales: { y: { beginAtZero: true, ticks: { precision: 0 } } },
                },
            });
        }
    }
}

registry.category("actions").add("custom_recruitment.RecruitmentEfficiencyDashboard", RecruitmentEfficiencyDashboard);
