/** @odoo-module **/

import { Component, onWillStart, useState } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";

export class BunnaSurveyDashboard extends Component {
    static template = "custom_bunna_survey.BunnaSurveyDashboard";

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");

        this.state = useState({
            loading: true,
            activeTab: window.sessionStorage.getItem("bunna_dashboard_tab") || "overview",
            selectedSurveyId: window.sessionStorage.getItem("bunna_dashboard_survey_id") || "",
            period: window.sessionStorage.getItem("bunna_dashboard_period") || "all",
            data: {
                permissions: {},
                surveys_list: [],
                my_surveys: [],
                survey_kpis: {},
                survey_breakdown: [],
                public_breakdown: [],
                department_participation: [],
                feedback_kpis: {},
                feedback_by_category: [],
                feedback_by_priority: [],
                recent_feedback: [],
            },
        });

        onWillStart(async () => {
            await this.loadData();
        });
    }

    async loadData() {
        this.state.loading = true;
        try {
            const surveyId = this.state.selectedSurveyId ? parseInt(this.state.selectedSurveyId, 10) : null;
            const data = await this.orm.call(
                "bunna.survey.dashboard",
                "get_dashboard_data",
                [],
                { survey_id: surveyId, period: this.state.period }
            );
            this.state.data = data;
        } finally {
            this.state.loading = false;
        }
    }

    async onSurveyFilterChange(ev) {
        this.state.selectedSurveyId = ev.target.value;
        window.sessionStorage.setItem("bunna_dashboard_survey_id", this.state.selectedSurveyId);
        await this.loadData();
    }

    async onPeriodChange(ev) {
        this.state.period = ev.target.value;
        window.sessionStorage.setItem("bunna_dashboard_period", this.state.period);
        await this.loadData();
    }

    async onRefresh() {
        await this.loadData();
    }

    setActiveTab(tab) {
        this.state.activeTab = tab;
        window.sessionStorage.setItem("bunna_dashboard_tab", tab);
    }

    // ------------------------------------------------------------------
    // Navigation / Drill-down actions
    // ------------------------------------------------------------------
    openSurveys(stateFilter = null) {
        const domain = [];
        if (this.state.data.permissions.is_survey_creator_only) {
            domain.push(["create_uid", "=", user.userId]);
        }
        if (stateFilter) {
            domain.push(["bunna_state", "=", stateFilter]);
        }
        if (this.state.selectedSurveyId) {
            domain.push(["id", "=", parseInt(this.state.selectedSurveyId, 10)]);
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            name: stateFilter === "closed" ? "Closed Surveys" : (stateFilter === "open" ? "Open Surveys" : "All Surveys"),
            res_model: "survey.survey",
            view_mode: "kanban,list,form",
            views: [[false, "kanban"], [false, "list"], [false, "form"]],
            domain,
            context: { active_test: stateFilter === "open" },
        });
    }

    openSurveyForm(surveyId) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "survey.survey",
            res_id: surveyId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    openNewSurvey() {
        this.action.doAction({
            type: "ir.actions.act_window",
            name: "New Survey",
            res_model: "survey.survey",
            views: [[false, "form"]],
            target: "current",
        });
    }

    openAssignments(filterKind = "all") {
        const domain = [["bunna_assigned", "=", true], ["test_entry", "=", false]];
        if (this.state.data.permissions.is_survey_creator_only) {
            domain.push(["survey_id.create_uid", "=", user.userId]);
        }
        if (this.state.selectedSurveyId) {
            domain.push(["survey_id", "=", parseInt(this.state.selectedSurveyId, 10)]);
        }
        const today = new Date().toISOString().slice(0, 10);
        if (filterKind === "done") {
            domain.push(["state", "=", "done"]);
        } else if (filterKind === "in_progress") {
            domain.push(["state", "=", "in_progress"]);
        } else if (filterKind === "not_started") {
            domain.push(["state", "=", "new"]);
        } else if (filterKind === "overdue") {
            domain.push(["state", "!=", "done"], ["bunna_deadline", "<", today]);
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            name: "Survey Assignments",
            res_model: "survey.user_input",
            view_mode: "list,form",
            views: [[false, "list"], [false, "form"]],
            domain,
            context: { create: false },
        });
    }

    openPublicResponses(stateFilter = null, surveyId = null) {
        const domain = [["bunna_assigned", "=", false], ["test_entry", "=", false]];
        if (this.state.data.permissions.is_survey_creator_only) {
            domain.push(["survey_id.create_uid", "=", user.userId]);
        }
        if (surveyId) {
            domain.push(["survey_id", "=", surveyId]);
        } else if (this.state.selectedSurveyId) {
            domain.push(["survey_id", "=", parseInt(this.state.selectedSurveyId, 10)]);
        }
        if (stateFilter === "done" || stateFilter === "in_progress") {
            domain.push(["state", "=", stateFilter]);
        } else {
            domain.push(["state", "in", ["done", "in_progress"]]);
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            name: "Share Link Responses",
            res_model: "survey.user_input",
            view_mode: "list,form",
            views: [[false, "list"], [false, "form"]],
            domain,
            context: { create: false },
        });
    }

    openExportWizard() {
        this.action.doAction("custom_bunna_survey.action_bunna_survey_export_wizard");
    }

    openFeedbackList(filterKind = "all") {
        const domain = [];
        if (filterKind === "open") {
            domain.push(["state", "in", ["submitted", "review", "reviewed"]]);
        } else if (filterKind === "new") {
            domain.push(["state", "=", "submitted"]);
        } else if (filterKind === "overdue") {
            domain.push(["is_overdue", "=", true]);
        } else if (filterKind === "resolved") {
            domain.push(["state", "in", ["actioned", "closed"]]);
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            name: "Anonymous Feedback",
            res_model: "bunna.feedback",
            view_mode: "list,kanban,form,pivot,graph",
            views: [[false, "list"], [false, "kanban"], [false, "form"], [false, "pivot"], [false, "graph"]],
            domain,
        });
    }

    openFeedbackByCategory(categoryId, categoryName) {
        const domain = categoryId ? [["category_id", "=", categoryId]] : [];
        this.action.doAction({
            type: "ir.actions.act_window",
            name: categoryName ? `Anonymous Feedback — ${categoryName}` : "Anonymous Feedback",
            res_model: "bunna.feedback",
            view_mode: "list,kanban,form,pivot,graph",
            views: [[false, "list"], [false, "kanban"], [false, "form"], [false, "pivot"], [false, "graph"]],
            domain,
        });
    }

    openFeedbackRecord(feedbackId) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "bunna.feedback",
            res_id: feedbackId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    openPublicFeedbackPortal() {
        window.open("/bunna/feedback", "_blank", "noopener");
    }

    openStartUrl(url) {
        if (url) {
            window.open(url, "_blank", "noopener");
        }
    }

    openMySurveys(filterKind = "all") {
        const domain = [
            ["survey_id.bunna_state", "!=", "closed"],
            "|",
            ["user_id", "=", user.userId],
            ["employee_id.user_id", "=", user.userId],
        ];
        const today = new Date().toISOString().slice(0, 10);
        if (filterKind === "done") {
            domain.push(["state", "=", "completed"]);
        } else if (filterKind === "in_progress") {
            domain.push(["state", "=", "in_progress"]);
        } else if (filterKind === "not_started") {
            domain.push(["state", "=", "not_started"]);
        } else if (filterKind === "overdue") {
            domain.push(["state", "!=", "completed"], ["deadline", "<", today]);
        }
        this.action.doAction({
            type: "ir.actions.act_window",
            name: "My Surveys",
            res_model: "bunna.survey.participation",
            view_mode: "list",
            views: [[false, "list"]],
            domain,
            context: { create: false },
        });
    }
}

registry.category("actions").add("bunna_survey_dashboard", BunnaSurveyDashboard);
