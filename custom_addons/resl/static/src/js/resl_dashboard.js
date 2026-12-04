/** @odoo-module **/

import { registry } from "@web/core/registry";
import { Component, useState, onWillStart } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";

export class ReslDashboard extends Component {
    static template = "resl.Dashboard";
    static props = ["*"];

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({
            loading: true,
            level: "all",
            period: "month",
            date_from: "",
            date_to: "",
            district_id: 0,
            branch_id: 0,
            group: "level",
            bucket: "month",
            data: null,
        });
        onWillStart(() => this.load());
    }

    get filters() {
        const s = this.state;
        return {
            level: s.level,
            period: s.period,
            date_from: s.date_from,
            date_to: s.date_to,
            district_id: s.district_id,
            branch_id: s.branch_id,
            group: s.group,
            bucket: s.bucket,
        };
    }

    async load() {
        this.state.loading = true;
        const data = await this.orm.call("resl.dashboard", "get_dashboard_data", [], {
            filters: this.filters,
        });
        this.state.data = data;
        this.state.loading = false;
    }

    async setLevel(level) {
        this.state.level = level;
        this.state.district_id = 0;
        this.state.branch_id = 0;
        await this.load();
    }

    async setPeriod(period) {
        this.state.period = period;
        if (period === "today" || period === "week") {
            this.state.bucket = "day";
        } else if (period === "month") {
            this.state.bucket = "week";
        } else if (period === "year") {
            this.state.bucket = "month";
        } else if (period === "all") {
            this.state.bucket = "year";
        }
        if (period !== "range" || (this.state.date_from || this.state.date_to)) {
            await this.load();
        }
    }

    async onDate(ev, which) {
        this.state[which] = ev.target.value;
        await this.load();
    }

    async onDistrict(ev) {
        this.state.district_id = parseInt(ev.target.value) || 0;
        this.state.branch_id = 0;
        await this.load();
    }

    async onBranch(ev) {
        this.state.branch_id = parseInt(ev.target.value) || 0;
        await this.load();
    }

    async onGroup(ev) {
        this.state.group = ev.target.value;
        await this.load();
    }

    async onBucket(ev) {
        this.state.bucket = ev.target.value;
        await this.load();
    }

    fmt(n) {
        return (n || 0).toLocaleString(undefined, { maximumFractionDigits: 2 });
    }

    // each bar series has its own scale (requests are counts, the other is money)
    barWidth(value, key) {
        const max = Math.max(1, ...this.state.data.trend.map((t) => t[key] || 0));
        return Math.max(value > 0 ? 2 : 0, Math.round((value / max) * 100));
    }

    // the stages an ongoing request goes through, in order
    get stages() {
        return [
            { key: "requested", count: "requested_count", label: "Not accepted yet",
              note: "Waiting for the guarantors to accept", icon: "fa-user-times", color: "rd_slate" },
            { key: "accepted", count: "accepted_count", label: "Accepted",
              note: "Guarantors accepted, not yet submitted", icon: "fa-handshake-o", color: "rd_amber" },
            { key: "submitted", count: "submitted_count", label: "Submitted",
              note: "Waiting for approval", icon: "fa-paper-plane", color: "rd_blue" },
            { key: "approved", count: "approved_count", label: "Approved",
              note: "Approved, waiting for disbursement", icon: "fa-thumbs-up", color: "rd_green" },
            { key: "disbursed", count: "disbursed_count", label: "Disbursed",
              note: "Paid out in the period", icon: "fa-check-square-o", color: "rd_dark" },
            { key: "resigning", count: "resigning_count", label: "Guarantor leaving",
              note: "A guarantor has a release date - replace the guarantor",
              icon: "fa-exclamation-triangle", color: "rd_red", alert: true },
        ];
    }

    // Opens the real loan requests behind a number (list / kanban / form ...,
    // like All Loans), so any of them can be opened and acted on from here.
    async openList(name, extra, resigning = false) {
        const domain = [...this.state.data.domain, ...(extra || [])];
        const action = await this.orm.call("resl.dashboard", "open_loans", [domain, name, resigning]);
        await this.action.doAction(action);
    }

    // a number of the Breakdown table: its row + the status of its column
    openBreakdown(row, label, extra) {
        this.openList(`${row.label} - ${label}`, [...(row.domain || []), ...(extra || [])]);
    }

    // same as the New button of the Loans list: a new loan request form
    newRequest() {
        this.action.doAction({
            type: "ir.actions.act_window",
            name: "Staff Loan",
            res_model: "resl.loan",
            views: [[false, "form"]],
            target: "current",
            context: { resl_check_on_new: true },
        });
    }

    openOngoing() {
        this.openList("Ongoing requests", [["stage", "=", "ongoing"]]);
    }
    openStage(stage) {
        if (stage.key === "resigning") {
            return this.openList(`${stage.label} requests`, [], true);
        }
        this.openList(`${stage.label} requests`, [["progress_status", "=", stage.key]]);
    }
    openDisbursed() {
        this.openList("Disbursed requests", [["stage", "=", "disbursed"]]);
    }
    openRejected() {
        this.openList("Rejected requests", [["stage", "=", "rejected"]]);
    }
    openAll() {
        this.openList("All requests", []);
    }
}

registry.category("actions").add("resl_dashboard", ReslDashboard);
