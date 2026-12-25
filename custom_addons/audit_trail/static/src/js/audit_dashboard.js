/** @odoo-module **/
import { registry } from "@web/core/registry";
import { Component, onWillStart, useState } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";

class AuditDashboard extends Component {
    static template = "audit_trail.AuditDashboard";

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");

        this.state = useState({
            total: 0,
            creates: 0,
            writes: 0,
            unlinks: 0,
            createPct: 0,
            writePct: 0,
            unlinkPct: 0,
            archivedCount: 0,
            expectedEmployees: 0,
            privacyPolicyVersion: "1.0",
            privacyAcceptedEmployees: 0,
            privacyPendingEmployees: 0,
            privacyPct: 0,
            currentCycle: 1,
            profileConfirmedEmployees: 0,
            profilePendingEmployees: 0,
            profileDiscrepancyEmployees: 0,
            profileConfirmedPct: 0,
            recentCrons: [],
            cronWindowPreset: "15m",
            cronCustomValue: 2,
            cronCustomUnit: "hours",
            cronSummaryLoading: false,
            cronSummary: {
                upcoming_minutes: 15,
                upcoming_window_label: "15 Min",
                active_cron_count: 0,
                inactive_cron_count: 0,
                failed_cron_count: 0,
                failed_cron_ids: [],
                failed_history_count: 0,
                running_count: 0,
                running_crons: [],
                upcoming_count: 0,
                upcoming_cron_ids: [],
                upcoming_crons: [],
                is_audit_manager: false,
            },
            lockSummary: {
                enabled: true,
                reset_minutes: 60,
                rules_summary: [],
                locked_count: 0,
                permanent_count: 0,
                failures_user_count: 0,
                failed_events: 0,
                lockout_events: 0,
                locked_users: [],
                is_audit_manager: false,
            },
            byModule: [],
            byUser: [],
            loading: true,
            dateFilter: "today",
        });

        onWillStart(() => this.loadData());
    }

    _getDateFilter() {
        const now = new Date();
        if (this.state.dateFilter === "today") {
            const start = new Date(now); start.setHours(0, 0, 0, 0);
            return [["create_date", ">=", this._fmt(start)]];
        }
        if (this.state.dateFilter === "yesterday") {
            const start = new Date(now); start.setDate(start.getDate() - 1); start.setHours(0, 0, 0, 0);
            const end   = new Date(now); end.setHours(0, 0, 0, 0);
            return [["create_date", ">=", this._fmt(start)], ["create_date", "<", this._fmt(end)]];
        }
        if (this.state.dateFilter === "week") {
            const start = new Date(now); start.setDate(start.getDate() - 6); start.setHours(0, 0, 0, 0);
            return [["create_date", ">=", this._fmt(start)]];
        }
        if (this.state.dateFilter === "month") {
            const start = new Date(now.getFullYear(), now.getMonth(), 1);
            return [["create_date", ">=", this._fmt(start)]];
        }
        return [];
    }

    _fmt(date) {
        return date.toISOString().replace("T", " ").slice(0, 19);
    }

    setFilter(filter) {
        this.state.dateFilter = filter;
        this.loadData();
    }

    async loadData() {
        this.state.loading = true;
        const dateDomain = this._getDateFilter();

        try {
            const [
                total,
                creates,
                writes,
                unlinks,
                archivedCount,
                complianceKpis,
                recentCrons,
                cronSummary,
                lockSummary,
            ] = await Promise.all([
                this.orm.searchCount("audit.log", dateDomain),
                this.orm.searchCount("audit.log", [...dateDomain, ["operation", "=", "create"]]),
                this.orm.searchCount("audit.log", [...dateDomain, ["operation", "=", "write"]]),
                this.orm.searchCount("audit.log", [...dateDomain, ["operation", "=", "unlink"]]),
                this.orm.searchCount("audit.log.archive", []),
                this.orm.call("audit.profile.confirmation", "get_dashboard_compliance_kpis", []),
                this.orm.searchRead(
                    "audit.cron.history",
                    [],
                    ["name", "trigger_type", "status", "records_processed", "start_time", "duration_seconds"],
                    { limit: 5, order: "start_time desc, id desc" }
                ),
                this.orm.call("audit.cron.history", "get_dashboard_cron_summary", [this._getCronWindowMinutes()]),
                this.orm.call("audit.login.lock", "get_dashboard_lock_summary", [dateDomain]),
            ]);

            this.state.total     = total;
            this.state.creates   = creates;
            this.state.writes    = writes;
            this.state.unlinks   = unlinks;
            this.state.createPct = total ? Math.round(creates / total * 100) : 0;
            this.state.writePct  = total ? Math.round(writes  / total * 100) : 0;
            this.state.unlinkPct = total ? Math.round(unlinks / total * 100) : 0;

            this.state.archivedCount = archivedCount;
            if (complianceKpis) {
                this.state.expectedEmployees = complianceKpis.expected_employees || 0;
                this.state.privacyPolicyVersion = complianceKpis.privacy_policy_version || "1.0";
                this.state.privacyAcceptedEmployees = complianceKpis.privacy_accepted_employees || 0;
                this.state.privacyPendingEmployees = complianceKpis.privacy_pending_employees || 0;
                this.state.privacyPct = complianceKpis.privacy_pct || 0;
                this.state.currentCycle = complianceKpis.current_cycle || 1;
                this.state.profileConfirmedEmployees = complianceKpis.profile_confirmed_employees || 0;
                this.state.profilePendingEmployees = complianceKpis.profile_pending_employees || 0;
                this.state.profileDiscrepancyEmployees = complianceKpis.profile_discrepancy_employees || 0;
                this.state.profileConfirmedPct = complianceKpis.profile_confirmed_pct || 0;
            }
            this.state.recentCrons = recentCrons || [];
            if (cronSummary) {
                this.state.cronSummary = cronSummary;
            }
            if (lockSummary) {
                this.state.lockSummary = lockSummary;
            }

            const modRaw = await this.orm.webReadGroup(
                "audit.log", dateDomain, ["module"], ["module:count"], { limit: 10 }
            );
            const byModule = (Array.isArray(modRaw) ? modRaw : (modRaw.groups || []))
                .sort((a, b) => b["module:count"] - a["module:count"])
                .slice(0, 6);

            const maxMod = byModule.length ? Math.max(...byModule.map(m => m["module:count"])) : 1;
            byModule.forEach(m => {
                m.module_count = m["module:count"];
                m._pct = Math.round(m["module:count"] / maxMod * 100);
            });
            this.state.byModule = byModule;

            const userRaw = await this.orm.webReadGroup(
                "audit.log", dateDomain, ["user_id"], ["user_id:count"], { limit: 20 }
            );
            const byUser = (Array.isArray(userRaw) ? userRaw : (userRaw.groups || []))
                .filter(u => u.user_id)
                .sort((a, b) => b["user_id:count"] - a["user_id:count"])
                .slice(0, 5);

            const maxUser = byUser.length ? Math.max(...byUser.map(u => u["user_id:count"])) : 1;
            byUser.forEach(u => {
                u.user_id_count = u["user_id:count"];
                u._pct = Math.round(u["user_id:count"] / maxUser * 100);
                u._initials = (u.user_id[1] || "NA")
                    .split(" ").map(w => w[0]).join("").slice(0, 2).toUpperCase();
            });
            this.state.byUser = byUser;

        } catch (e) {
            console.error("[AuditDashboard] ERROR:", e);
        } finally {
            this.state.loading = false;
        }
    }

    _getCronWindowMinutes() {
        const presetMap = {
            "15m": 15,
            "30m": 30,
            "60m": 60,
            "24h": 1440,
            "7d": 10080,
        };
        if (this.state.cronWindowPreset !== "custom") {
            return presetMap[this.state.cronWindowPreset] || 15;
        }
        const val = Math.max(parseInt(this.state.cronCustomValue, 10) || 1, 1);
        const unit = this.state.cronCustomUnit;
        const mult = unit === "days" ? 1440 : (unit === "hours" ? 60 : 1);
        return Math.min(val * mult, 525600);
    }

    async setCronWindowPreset(preset) {
        this.state.cronWindowPreset = preset;
        if (preset !== "custom") {
            await this.refreshCronSummary();
        }
    }

    async applyCustomCronWindow() {
        this.state.cronWindowPreset = "custom";
        const parsed = parseInt(this.state.cronCustomValue, 10);
        if (!parsed || parsed < 1) {
            this.state.cronCustomValue = 1;
        }
        await this.refreshCronSummary();
    }

    onCustomCronKeydown(ev) {
        if (ev.key === "Enter") {
            ev.preventDefault();
            this.applyCustomCronWindow();
        }
    }

    async refreshCronSummary() {
        this.state.cronSummaryLoading = true;
        try {
            const mins = this._getCronWindowMinutes();
            const cronSummary = await this.orm.call(
                "audit.cron.history",
                "get_dashboard_cron_summary",
                [mins]
            );
            if (cronSummary) {
                this.state.cronSummary = cronSummary;
            }
        } catch (e) {
            console.error("[AuditDashboard] Cron summary refresh error:", e);
        } finally {
            this.state.cronSummaryLoading = false;
        }
    }

    openLogs(domain, name) {
        this.action.doAction({
            type: "ir.actions.act_window",
            name: name || "Active Audit Logs",
            res_model: "audit.log",
            view_mode: "list,pivot,graph,form",
            views: [[false, "list"], [false, "pivot"], [false, "graph"], [false, "form"]],
            domain: domain || [],
            target: "current",
        });
    }

    openModelAction(resModel, name, domain, target = "current") {
        this.action.doAction({
            type: "ir.actions.act_window",
            name: name,
            res_model: resModel,
            view_mode: target === "new" ? "form" : "list,form",
            views: target === "new" ? [[false, "form"]] : [[false, "list"], [false, "form"]],
            domain: domain || [],
            target: target,
        });
    }

    openReportWizard() {
        this.action.doAction("audit_trail.action_open_audit_report_wizard");
    }

    async openScheduledCrons(domain = null, name = null, resId = false) {
        if (this.state.cronSummary?.is_audit_manager) {
            if (domain === null && !name && !resId) {
                return this.action.doAction("audit_trail.action_audit_cron_jobs");
            }
            const action = await this.orm.call("audit.cron.history", "action_open_cron_jobs", [
                domain,
                name,
                resId || false,
            ]);
            return this.action.doAction(action);
        }
        return this.openModelAction("audit.cron.history", name || "Cron Execution History", []);
    }

    openActiveCrons() {
        return this.openScheduledCrons([["active", "=", true]], "Active Scheduled Crons");
    }

    openDisabledCrons() {
        return this.openScheduledCrons([["active", "=", false]], "Disabled Scheduled Crons");
    }

    openUpcomingCrons() {
        const ids = this.state.cronSummary?.upcoming_cron_ids || [];
        const label =
            this.state.cronSummary?.upcoming_window_label ||
            `${this.state.cronSummary?.upcoming_minutes || 15} Min`;
        if (this.state.cronSummary?.is_audit_manager) {
            return this.openScheduledCrons([["id", "in", ids]], `Due Within Next ${label}`);
        }
        return this.openModelAction("audit.cron.history", "Cron Execution History", []);
    }

    openFailedCrons() {
        const ids = this.state.cronSummary?.failed_cron_ids || [];
        if (this.state.cronSummary?.is_audit_manager && ids.length) {
            return this.openScheduledCrons([["id", "in", ids]], "Failed Scheduled Crons");
        }
        return this.openFailedCronRuns();
    }

    openFailedCronRuns() {
        return this.openModelAction("audit.cron.history", "Failed Cron Runs", [["status", "=", "failed"]]);
    }

    openCronRecord(cronId, name) {
        if (!cronId || !this.state.cronSummary?.is_audit_manager) {
            return;
        }
        return this.openScheduledCrons(null, name || "Scheduled Job", cronId);
    }

    openCronHistoryRecord(historyId, name) {
        if (!historyId) {
            return;
        }
        return this.action.doAction({
            type: "ir.actions.act_window",
            name: name || "Cron Execution Entry",
            res_model: "audit.cron.history",
            res_id: historyId,
            view_mode: "form",
            views: [[false, "form"]],
            target: "current",
        });
    }

    openLockedUsersAction(extraContext = {}) {
        return this.action.doAction("audit_trail.action_audit_locked_users", {
            additionalContext: extraContext,
        });
    }

    openPermanentLockedUsers() {
        return this.openLockedUsersAction({
            search_default_filter_currently_locked: 0,
            search_default_filter_permanent_locked: 1,
        });
    }

    openFailureUsers() {
        return this.openLockedUsersAction({
            search_default_filter_currently_locked: 0,
            search_default_filter_has_failures: 1,
        });
    }

    openLoginSecurityLogs() {
        const dateDomain = this._getDateFilter();
        return this.openLogs([...dateDomain, ["event_type", "=", "login_security"]], "Login Security & Lockout Logs");
    }

    openLockRecord(lockId, name) {
        if (!lockId) {
            return;
        }
        return this.action.doAction({
            type: "ir.actions.act_window",
            name: name || "Locked User Account",
            res_model: "audit.login.lock",
            res_id: lockId,
            view_mode: "form",
            views: [[false, "form"]],
            target: "current",
        });
    }

    async unlockUserFromDashboard(lockId) {
        if (!lockId || !this.state.lockSummary?.is_audit_manager) {
            return;
        }
        await this.orm.call("audit.login.lock", "unlock_by_id", [lockId]);
        const dateDomain = this._getDateFilter();
        const lockSummary = await this.orm.call("audit.login.lock", "get_dashboard_lock_summary", [dateDomain]);
        if (lockSummary) {
            this.state.lockSummary = lockSummary;
        }
    }
}

registry.category("actions").add("audit_trail.audit_dashboard", AuditDashboard);
