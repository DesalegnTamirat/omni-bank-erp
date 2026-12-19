/** @odoo-module **/

import { TimeOffDashboard } from "@hr_holidays/dashboard/time_off_dashboard";
import { patch } from "@web/core/utils/patch";
import { user } from "@web/core/user";

patch(TimeOffDashboard.prototype, {
    setup() {
        super.setup();
        // Accrual & Balance State
        this.state.accruedLeaveBalance = 0.0;
        this.state.scheduledLeaveBalance = 0.0;
        this.state.dailyAccrualRate = 0.0;
        this.state.annualEntitlement = 0.0;
        this.state.maxCarryoverCap = 0.0;
        this.state.remainingToCap = 0.0;
        this.state.capPercentage = 0.0;
        this.state.accrualStatus = "active";
        this.state.accrualStatusLabel = "Actively Accruing";
        this.state.capStoppedDays = 0;
        this.state.capStoppedSince = false;
        this.state.daysToResume = 0.0;
        this.state.capYears = 2;
        this.state.employeeCategory = "";
        this.state.isRefreshing = false;

        // Roles & Multi-role Metrics State
        this.state.isAdmin = false;
        this.state.isHr = false;
        this.state.isManager = false;
        this.state.activeRoleLabel = "Employee";

        // Employee Counts
        this.state.myPendingCount = 0;
        this.state.myApprovedCount = 0;
        this.state.myDraftCount = 0;
        this.state.myRefusedCount = 0;

        // Manager Counts
        this.state.teamPendingCount = 0;
        this.state.teamOnLeaveCount = 0;
        this.state.teamMembersCount = 0;
        this.state.delegatedSubordinateIds = [];

        // Admin / HR Counts
        this.state.companyPendingCount = 0;
        this.state.companyOnLeaveCount = 0;
        this.state.companyApprovedMonthCount = 0;
    },

    get capColor() {
        if (this.state.accrualStatus === "capped") {
            return "#dc3545";
        } else if (this.state.accrualStatus === "near_cap") {
            return "#c17540";
        }
        return "#28a745";
    },

    get capPercentageStyle() {
        return `color: ${this.capColor};`;
    },

    get capProgressStyle() {
        const pct = Math.min(100.0, Math.max(0.0, this.state.capPercentage || 0));
        return `width: ${pct}%; background-color: ${this.capColor};`;
    },

    get accruedLeaveBalanceFormatted() {
        const val = Number(this.state.accruedLeaveBalance) || 0.0;
        return val.toFixed(2);
    },

    get scheduledLeaveBalanceFormatted() {
        const val = Number(this.state.scheduledLeaveBalance) || 0.0;
        return val.toFixed(2);
    },

    get totalEarnedBalanceFormatted() {
        const acc = Number(this.state.accruedLeaveBalance) || 0.0;
        const sched = Number(this.state.scheduledLeaveBalance) || 0.0;
        return (acc + sched).toFixed(2);
    },

    get dailyAccrualRateFormatted() {
        const val = Number(this.state.dailyAccrualRate) || 0.0;
        return val.toFixed(4);
    },

    get maxCarryoverCapFormatted() {
        const val = Number(this.state.maxCarryoverCap) || 0.0;
        return val.toFixed(2);
    },

    get remainingToCapFormatted() {
        const val = Number(this.state.remainingToCap) || 0.0;
        return val.toFixed(2);
    },

    get capPercentageFormatted() {
        const val = Number(this.state.capPercentage) || 0.0;
        return val.toFixed(1);
    },

    get daysToResumeFormatted() {
        const val = Number(this.state.daysToResume) || 0.0;
        return val.toFixed(2);
    },

    getContext() {
        const context = { from_dashboard: true };
        if (this.props && this.props.employeeId) {
            context["employee_id"] = this.props.employeeId;
        }
        return context;
    },

    async loadDashboardData(date = false) {
        if (date) {
            this.state.date = date;
        }
        const context = this.getContext();

        // 1. Clear standard allocation cards so only our custom banner shows
        this.state.holidays = [];
        this.state.allocationRequests = 0;
        this.hasAccrualAllocation = false;

        // 2. Fetch live custom leave balances and role-based metrics directly from hr.leave
        try {
            const balances = await this.orm.call(
                "hr.leave",
                "get_dashboard_balances",
                [this.props.employeeId || false],
                { context }
            );
            if (balances) {
                // Balances & Accrual
                this.state.accruedLeaveBalance = parseFloat(balances.accrued) || 0.0;
                this.state.scheduledLeaveBalance = parseFloat(balances.scheduled) || 0.0;
                this.state.dailyAccrualRate = parseFloat(balances.daily_rate) || 0.0;
                this.state.annualEntitlement = parseFloat(balances.annual_entitlement) || 0.0;
                this.state.maxCarryoverCap = parseFloat(balances.max_cap) || 0.0;
                this.state.remainingToCap = parseFloat(balances.remaining_to_cap) || 0.0;
                this.state.capPercentage = parseFloat(balances.cap_percentage) || 0.0;
                this.state.accrualStatus = balances.accrual_status || "active";
                this.state.accrualStatusLabel = balances.accrual_status_label || "Actively Accruing";
                this.state.capStoppedDays = parseInt(balances.cap_stopped_days) || 0;
                this.state.capStoppedSince = balances.cap_stopped_since || false;
                this.state.daysToResume = parseFloat(balances.days_to_resume) || 0.0;
                this.state.capYears = parseInt(balances.cap_years) || 2;
                this.state.employeeCategory = balances.employee_category || "";

                // Roles
                this.state.isAdmin = Boolean(balances.is_admin);
                this.state.isHr = Boolean(balances.is_hr);
                this.state.isManager = Boolean(balances.is_manager);
                this.state.activeRoleLabel = balances.active_role_label || "Employee";

                // Employee Counts
                this.state.myPendingCount = parseInt(balances.my_pending_count) || 0;
                this.state.myApprovedCount = parseInt(balances.my_approved_count) || 0;
                this.state.myDraftCount = parseInt(balances.my_draft_count) || 0;
                this.state.myRefusedCount = parseInt(balances.my_refused_count) || 0;

                // Manager Counts
                this.state.teamPendingCount = parseInt(balances.team_pending_count) || 0;
                this.state.teamOnLeaveCount = parseInt(balances.team_on_leave_today_count) || 0;
                this.state.teamMembersCount = parseInt(balances.team_members_count) || 0;
                this.state.delegatedSubordinateIds = Array.isArray(balances.delegated_subordinate_ids)
                    ? balances.delegated_subordinate_ids
                    : [];

                // Admin / HR Counts
                this.state.companyPendingCount = parseInt(balances.company_pending_count) || 0;
                this.state.companyOnLeaveCount = parseInt(balances.company_on_leave_today_count) || 0;
                this.state.companyApprovedMonthCount = parseInt(balances.company_approved_month_count) || 0;
            }
        } catch (err) {
            console.error("Error fetching hr.leave get_dashboard_balances:", err);
        }
    },

    async actionNewRequest() {
        this.actionService.doAction({
            type: "ir.actions.act_window",
            name: "New Leave Request",
            res_model: "hr.leave",
            views: [[false, "form"]],
            target: "current",
        });
    },

    async actionOpenMyRequests(filterState = null) {
        let domain = [["user_id", "=", user.userId], ["custom_saved", "=", true]];
        if (filterState === 'draft') {
            domain.push(["leave_request_status", "=", "draft"]);
        } else if (filterState === 'pending') {
            domain.push(["leave_request_status", "=", "notify"]);
        } else if (filterState === 'approved') {
            domain.push(["leave_request_status", "=", "approved"]);
        } else if (filterState === 'refused') {
            domain.push(["leave_request_status", "=", "refused"]);
        }

        const title = filterState ? `My ${filterState.charAt(0).toUpperCase() + filterState.slice(1)} Requests` : "My Requests";
        this.actionService.doAction({
            type: "ir.actions.act_window",
            name: title,
            res_model: "hr.leave",
            views: [
                [false, "list"],
                [false, "form"],
                [false, "kanban"],
            ],
            domain: domain,
            target: "current",
        });
    },

    async actionOpenScheduledRequests() {
        this.actionService.doAction({
            type: "ir.actions.act_window",
            name: "My Scheduled Requests",
            res_model: "hr.leave",
            views: [
                [false, "list"],
                [false, "form"],
                [false, "kanban"],
            ],
            domain: [
                ["user_id", "=", user.userId],
                ["custom_saved", "=", true],
                ["holiday_status_id.is_scheduled_leave", "=", true]
            ],
            target: "current",
        });
    },

    async actionOpenTeamRequests(type = 'pending') {
        const todayStr = new Date().toISOString().slice(0, 10);
        const delSubIds = this.state.delegatedSubordinateIds || [];
        let domain = [["custom_saved", "=", true]];
        if (delSubIds.length > 0) {
            domain.push(
                "|", "|", "|",
                ["employee_id.coach_id.user_id", "=", user.userId],
                ["employee_id.parent_id.user_id", "=", user.userId],
                ["delegated_employee_id.user_id", "=", user.userId],
                ["employee_id", "in", delSubIds]
            );
        } else {
            domain.push(
                "|", "|",
                ["employee_id.coach_id.user_id", "=", user.userId],
                ["employee_id.parent_id.user_id", "=", user.userId],
                ["delegated_employee_id.user_id", "=", user.userId]
            );
        }
        let title = "Team Requests";

        if (type === 'pending') {
            title = "Team Pending Approval";
            domain.push(["leave_request_status", "=", "notify"]);
        } else if (type === 'on_leave') {
            title = "Team On Leave Today";
            domain.push(["state", "=", "validate"]);
            domain.push(["request_date_from", "<=", todayStr]);
            domain.push(["request_date_to", ">=", todayStr]);
        }

        this.actionService.doAction({
            type: "ir.actions.act_window",
            name: title,
            res_model: "hr.leave",
            views: [
                [false, "list"],
                [false, "form"],
                [false, "kanban"],
            ],
            domain: domain,
            target: "current",
        });
    },

    async actionOpenCompanyRequests(type = 'pending') {
        const todayStr = new Date().toISOString().slice(0, 10);
        let domain = [["custom_saved", "=", true]];
        let title = "All Leave Requests";

        if (type === 'pending') {
            title = "All Pending Approvals";
            domain.push(["leave_request_status", "=", "notify"]);
        } else if (type === 'on_leave') {
            title = "Employees On Leave Today";
            domain.push(["state", "=", "validate"]);
            domain.push(["request_date_from", "<=", todayStr]);
            domain.push(["request_date_to", ">=", todayStr]);
        } else if (type === 'approved_month') {
            title = "Approved Leaves (This Month)";
            domain.push(["state", "=", "validate"]);
        }

        this.actionService.doAction({
            type: "ir.actions.act_window",
            name: title,
            res_model: "hr.leave",
            views: [
                [false, "list"],
                [false, "form"],
                [false, "kanban"],
            ],
            domain: domain,
            target: "current",
        });
    },

    async actionRefreshDashboard() {
        this.state.isRefreshing = true;
        await this.loadDashboardData();
        if (this.env.timeOffBus) {
            this.env.timeOffBus.trigger("update_dashboard");
        }
        setTimeout(() => {
            this.state.isRefreshing = false;
        }, 500);
    },
});
