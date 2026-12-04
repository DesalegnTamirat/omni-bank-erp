/** @odoo-module **/

import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { Component, useState, onMounted, onWillUnmount } from "@odoo/owl";
import { parseFormattedResponse, extractFriendlyErrorInfo } from "./cbs_api_modal_global";

class BunnaPayrollDashboard extends Component {
    static template = "bunna_hr_payroll.PayrollDashboard";

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");

        this.state = useState({
            isLoading: true,
            isSyncing: false,
            hasData: false,
            allPeriods: [],
            selectedPeriodId: false,
            selectedPeriod: {},
            overallProgress: 0,
            stepper: [],
            kpis: {
                gross_salary: 0,
                net_salary: 0,
                total_deductions: 0,
                basic_salary: 0,
                total_allowances: 0,
                total_employer_cost: 0,
                tax_amount: 0,
                pension_emp: 0,
                pension_comp: 0,
                pf_emp: 0,
                pf_comp: 0,
                od_asbeza_amount: 0,
                cash_indemnity_amount: 0,
                cost_sharing_amount: 0,
                labour_union_amount: 0,
                loans_amount: 0,
                total_employees: 0,
                total_slips: 0,
                done_slips: 0,
                waiting_slips: 0,
                draft_slips: 0,
                cancelled_slips: 0,
                total_batches: 0,
                done_batches: 0,
                draft_batches: 0,
            },
            cbsJournal: {
                total_entries: 0,
                total_debit: 0,
                total_credit: 0,
                difference: 0,
                is_balanced: false,
                groups: [],
            },
            cbsIntegration: {
                active: false,
                od_asbeza_synced: false,
                cash_indemnity_synced: false,
            },
            activeAuditTab: 'sol',
            solMatrix: [],
            bankingSplit: {
                conventional_debit: 0,
                conventional_entries: 0,
                ifb_debit: 0,
                ifb_entries: 0,
                total_outlay: 0,
                conventional_pct: 0,
                ifb_pct: 0,
            },
            transfers: {
                count: 0,
                total_intersol: 0,
                is_balanced: true,
                difference: 0,
                transferred_employees: [],
            },
            cashIndemnityIntel: {
                total_adj: 0,
                total_cia: 0,
                total_tax: 0,
                total_sal: 0,
                clearing_account: '0127020305',
                clearing_debit: 0,
                clearing_credit: 0,
                clearing_diff: 0,
                is_cleared: true,
                records: [],
            },
            activeCoverageTab: 'summary',
            coverageFilter: 'all',
            coverage: {
                total_workforce: 0,
                archived_count: 0,
                with_slip_count: 0,
                with_slip_percentage: 0,
                without_slip_count: 0,
                without_slip_percentage: 0,
                full_payment_count: 0,
                full_payment_percentage: 0,
                proportional_count: 0,
                proportional_percentage: 0,
                partial_payment_count: 0,
                partial_payment_percentage: 0,
                missing_breakdown: {},
                missing_employees: [],
                processed_slips: [],
                proportional_slips: [],
                partial_slips: [],
                full_slips: [],
            },
            departments: [],
            recentBatches: [],
            apiModal: {
                isOpen: false,
                status: 'idle', // 'input' | 'confirm' | 'processing' | 'success' | 'error'
                actionType: '',
                title: '',
                subtitle: '',
                icon: 'fa-cloud-download',
                accentColor: 'emerald',
                inputs: {
                    fromDate: '',
                    toDate: '',
                    workingDays: 22,
                },
                progressPercent: 0,
                elapsedSeconds: '0.0',
                currentStepIndex: 0,
                steps: [],
                responseTitle: '',
                responseMessage: '',
                responseSummary: '',
                responseRows: [],
                responseIssues: [],
                responseBadge: '',
                metrics: [],
                secondaryActionLabel: '',
                secondaryActionType: '',
                timestamp: '',
            },
        });

        this._refreshInterval = null;
        this._apiTimerInterval = null;
        this._apiStepInterval = null;
        this._lastApiConfig = null;

        this._onKeyDown = (ev) => {
            if (this.state.apiModal.isOpen) {
                if (this.state.apiModal.status === 'processing') {
                    // Block Escape and Tab/navigation while API is in-flight
                    if (ev.key === 'Escape' || ev.key === 'F5') {
                        ev.preventDefault();
                        ev.stopPropagation();
                    }
                } else if (ev.key === 'Escape') {
                    this.closeApiModal();
                }
            }
        };

        onMounted(async () => {
            window.addEventListener('keydown', this._onKeyDown, true);
            await this._loadDashboardData();
            // Periodic background sync every 3 minutes
            this._refreshInterval = setInterval(async () => {
                await this._loadDashboardData(this.state.selectedPeriodId, true);
            }, 3 * 60 * 1000);
        });

        onWillUnmount(() => {
            window.removeEventListener('keydown', this._onKeyDown, true);
            if (this._refreshInterval) {
                clearInterval(this._refreshInterval);
            }
            this._clearApiTimers();
        });
    }

    _clearApiTimers() {
        if (this._apiTimerInterval) {
            clearInterval(this._apiTimerInterval);
            this._apiTimerInterval = null;
        }
        if (this._apiStepInterval) {
            clearInterval(this._apiStepInterval);
            this._apiStepInterval = null;
        }
    }

    _extractErrorMessage(error) {
        if (!error) return "An unexpected error occurred during the CBS API request.";
        if (error.data && error.data.message) return error.data.message;
        if (error.message && error.message !== "Odoo Server Error") return error.message;
        if (error.data && error.data.debug) {
            const lines = error.data.debug.split('\n').filter(l => l.trim());
            return lines[lines.length - 1] || error.message;
        }
        return error.message || String(error);
    }

    closeApiModal() {
        if (this.state.apiModal.status === 'processing') return;
        this._clearApiTimers();
        this.state.apiModal.isOpen = false;
        this.state.apiModal.status = 'idle';
    }

    async executeApiWithModal(config) {
        this._lastApiConfig = config;
        this._clearApiTimers();
        const startTime = Date.now();
        const steps = config.steps || [
            "Establishing secure connection to Finacle CBS Gateway...",
            "Authenticating & signing payroll payload...",
            "Executing remote API request & streaming records...",
            "Finalizing ledger updates & verifying data integrity..."
        ];

        this.state.apiModal = Object.assign({}, this.state.apiModal, {
            isOpen: true,
            status: 'processing',
            actionType: config.actionType || 'api',
            title: config.title || 'Executing CBS API Operation',
            subtitle: config.subtitle || 'BUNNA BANK S.C. • SECURE INTEGRATION BUS',
            icon: config.icon || 'fa-cloud-download',
            accentColor: config.accentColor || 'emerald',
            progressPercent: 12,
            elapsedSeconds: '0.0',
            currentStepIndex: 0,
            steps: steps,
            responseTitle: '',
            responseMessage: '',
            responseSummary: '',
            responseRows: [],
            responseIssues: [],
            responseBadge: '',
            metrics: [],
            secondaryActionLabel: config.secondaryActionLabel || '',
            secondaryActionType: config.secondaryActionType || '',
            timestamp: '',
        });

        this._apiTimerInterval = setInterval(() => {
            const elapsed = ((Date.now() - startTime) / 1000).toFixed(1);
            this.state.apiModal.elapsedSeconds = elapsed;
        }, 100);

        this._apiStepInterval = setInterval(() => {
            if (this.state.apiModal.currentStepIndex < steps.length - 1) {
                this.state.apiModal.currentStepIndex += 1;
                this.state.apiModal.progressPercent = Math.min(90, 20 + this.state.apiModal.currentStepIndex * 24);
            }
        }, 850);

        try {
            const result = await config.apiCall();
            this._clearApiTimers();
            const duration = ((Date.now() - startTime) / 1000).toFixed(2);
            const nowStr = new Date().toLocaleTimeString();

            this.state.apiModal.progressPercent = 100;
            this.state.apiModal.currentStepIndex = steps.length;
            this.state.apiModal.elapsedSeconds = duration;
            this.state.apiModal.timestamp = nowStr;

            const parsed = config.parseSuccess ? config.parseSuccess(result, duration) : {
                title: config.successTitle || "Operation Completed Successfully",
                message: (result && result.params && result.params.message) || "The backend API call completed cleanly.",
                badge: "200 OK • VERIFIED",
                metrics: [
                    { label: "Status", value: "SUCCESS", icon: "fa-check-circle", color: "emerald" },
                    { label: "Duration", value: `${duration}s`, icon: "fa-clock-o", color: "sky" },
                    { label: "Period", value: (this.state.selectedPeriod && this.state.selectedPeriod.name) || "Current", icon: "fa-calendar", color: "amber" },
                    { label: "Timestamp", value: nowStr, icon: "fa-history", color: "navy" },
                ],
            };

            const notifType = (result && result.params && String(result.params.type || '').toLowerCase()) || 'success';
            const formatted = parseFormattedResponse(parsed.message);
            this.state.apiModal.status = notifType === 'danger' ? 'error' : (notifType === 'warning' ? 'warning' : 'success');
            this.state.apiModal.responseTitle = parsed.title;
            this.state.apiModal.responseMessage = parsed.message;
            this.state.apiModal.responseSummary = formatted.summaryText;
            this.state.apiModal.responseRows = formatted.detailRows;
            this.state.apiModal.responseIssues = formatted.issueTags;
            this.state.apiModal.responseBadge = notifType === 'warning'
                ? "COMPLETED • ATTENTION"
                : (parsed.badge || "200 OK • COMPLETED");
            this.state.apiModal.metrics = parsed.metrics || [];

            if (!config.skipAutoRefresh) {
                await this._loadDashboardData(this.state.selectedPeriodId, true);
            }
        } catch (error) {
            this._clearApiTimers();
            const duration = ((Date.now() - startTime) / 1000).toFixed(2);
            const errInfo = extractFriendlyErrorInfo(error);
            const formatted = parseFormattedResponse(errInfo.message);
            this.state.apiModal.status = errInfo.isNotice ? 'warning' : 'error';
            this.state.apiModal.elapsedSeconds = duration;
            this.state.apiModal.timestamp = new Date().toLocaleTimeString();
            this.state.apiModal.responseTitle = errInfo.isNotice
                ? (config.title ? `${config.title} — Action Required` : "Action Required")
                : (config.errorTitle || "API Transaction Failed");
            this.state.apiModal.responseMessage = errInfo.message;
            this.state.apiModal.responseSummary = formatted.summaryText;
            this.state.apiModal.responseRows = formatted.detailRows;
            this.state.apiModal.responseIssues = formatted.issueTags;
            this.state.apiModal.responseBadge = errInfo.isNotice ? "NOTICE • ACTION REQUIRED" : "FAILED • INTERRUPTED";
        }
    }

    async retryApiModal() {
        if (this._lastApiConfig) {
            await this.executeApiWithModal(this._lastApiConfig);
        }
    }

    onApiModalSecondaryAction() {
        const type = this.state.apiModal.secondaryActionType;
        this.closeApiModal();
        if (type === 'view_cash_indemnity') {
            this.openCashIndemnityAdjustments();
        } else if (type === 'view_adjustments') {
            this.action.doAction("bunna_hr_payroll.action_hr_payroll_adjustment");
        } else if (type === 'view_batches') {
            this.openBatchesList();
        }
    }

    async _loadDashboardData(periodId = null, silent = false) {
        if (!silent) {
            this.state.isLoading = true;
        }
        try {
            const result = await this.orm.call(
                "hr.payroll.period",
                "get_payroll_dashboard_data",
                [],
                { period_id: periodId || this.state.selectedPeriodId || false }
            );

            if (result) {
                this.state.hasData = true;
                this.state.no_periods_configured = result.no_periods_configured || false;
                this.state.allPeriods = result.all_periods || [];
                this.state.selectedPeriod = result.selected_period || {};
                this.state.selectedPeriodId = result.selected_period ? result.selected_period.id : false;
                this.state.overallProgress = result.overall_progress || 0;
                this.state.stepper = result.stepper || [];
                this.state.kpis = Object.assign({}, this.state.kpis, result.kpis || {});
                this.state.cbsJournal = Object.assign({}, this.state.cbsJournal, result.cbs_journal || {});
                this.state.solMatrix = result.sol_matrix || [];
                this.state.bankingSplit = result.banking_split || {};
                this.state.transfers = result.transfers || {};
                this.state.cashIndemnityIntel = result.cash_indemnity_intel || {};
                this.state.cbsIntegration = Object.assign({}, this.state.cbsIntegration, result.cbs_integration || {});
                this.state.coverage = Object.assign({}, this.state.coverage, result.coverage || {});
                this.state.departments = result.departments || [];
                this.state.recentBatches = result.recent_batches || [];
            }
        } catch (error) {
            console.error("Failed to load Bunna Payroll Dashboard data:", error);
            if (!silent) {
                this.notification.add("Could not load dashboard data. Please try again.", {
                    type: "danger",
                });
            }
        } finally {
            this.state.isLoading = false;
        }
    }

    formatCurrency(amount) {
        const num = Number(amount || 0);
        return num.toLocaleString("en-US", {
            minimumFractionDigits: 2,
            maximumFractionDigits: 2,
        }) + " ETB";
    }

    formatCompact(amount) {
        const num = Number(amount || 0);
        if (num >= 1000000) {
            return (num / 1000000).toFixed(2) + "M ETB";
        } else if (num >= 1000) {
            return (num / 1000).toFixed(1) + "K ETB";
        }
        return this.formatCurrency(num);
    }

    formatNumber(num) {
        return Number(num || 0).toLocaleString("en-US");
    }

    async onPeriodChange(ev) {
        const periodId = parseInt(ev.target.value, 10);
        if (periodId) {
            this.state.selectedPeriodId = periodId;
            await this._loadDashboardData(periodId);
        }
    }

    async refreshDashboard() {
        await this.executeApiWithModal({
            actionType: 'refresh',
            title: 'Synchronizing Payroll Dashboard',
            subtitle: 'BUNNA BANK S.C. • REAL-TIME METRICS AGGREGATION',
            icon: 'fa-refresh',
            accentColor: 'navy',
            steps: [
                "Querying Payroll Period & Batch Ledger...",
                "Aggregating CBS Finacle Journal Entries & SOL Matrix...",
                "Computing Workforce Coverage & Proration Metrics...",
                "Rendering Executive KPIs..."
            ],
            skipAutoRefresh: true,
            apiCall: async () => {
                await this._loadDashboardData(this.state.selectedPeriodId, true);
                return true;
            },
            parseSuccess: (res, duration) => ({
                title: "Dashboard Synchronized",
                message: `All payroll KPIs, CBS Finacle ledger balances, and workforce coverage metrics for ${this.state.selectedPeriod.name || 'the current period'} are now up to date.`,
                badge: "SYNCED • UP TO DATE",
                metrics: [
                    { label: "Total Workforce", value: String(this.state.coverage.total_workforce || 0), icon: "fa-users", color: "navy" },
                    { label: "Processed Slips", value: String(this.state.kpis.total_slips || 0), icon: "fa-file-text-o", color: "emerald" },
                    { label: "CBS Entries", value: String(this.state.cbsJournal.total_entries || 0), icon: "fa-book", color: "sky" },
                    { label: "Sync Time", value: `${duration}s`, icon: "fa-clock-o", color: "amber" },
                ],
            }),
        });
    }

    get isPeriodClosed() {
        return this.state.selectedPeriod && this.state.selectedPeriod.state === 'closed';
    }

    // =========================================================
    // Quick Workflow Actions & Drilldowns
    // =========================================================

    openPeriodForm() {
        if (!this.state.selectedPeriodId) return;
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "hr.payroll.period",
            res_id: this.state.selectedPeriodId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    openAllPeriods() {
        this.action.doAction("bunna_hr_payroll.action_hr_payroll_period");
    }

    openCreatePeriod() {
        this.action.doAction({
            type: "ir.actions.act_window",
            name: "New Payroll Period",
            res_model: "hr.payroll.period",
            views: [[false, "form"]],
            target: "current",
        });
    }

    openFetchIndemnity() {
        if (this.isPeriodClosed) {
            this.notification.add("This payroll period is CLOSED. Cash indemnity fetching is disabled (Viewing Mode Only).", { type: "warning" });
            return;
        }
        const pFrom = (this.state.selectedPeriod && this.state.selectedPeriod.date_from) || '';
        const pTo = (this.state.selectedPeriod && this.state.selectedPeriod.date_to) || '';
        this.state.apiModal = Object.assign({}, this.state.apiModal, {
            isOpen: true,
            status: 'input',
            actionType: 'cash_indemnity',
            title: 'Fetch Cash Indemnity (CIAB) from CBS',
            subtitle: 'BUNNA BANK S.C. • FINACLE ALLOWANCE GATEWAY',
            icon: 'fa-shield',
            accentColor: 'emerald',
            inputs: {
                fromDate: pFrom,
                toDate: pTo,
                workingDays: 22,
            },
            responseTitle: '',
            responseMessage: '',
            responseBadge: '',
            metrics: [],
            secondaryActionLabel: 'View Cash Indemnity Adjustments',
            secondaryActionType: 'view_cash_indemnity',
        });
    }

    async confirmFetchCashIndemnity() {
        const { fromDate, toDate, workingDays } = this.state.apiModal.inputs;
        if (!fromDate || !toDate) {
            this.notification.add("Please enter both From Date and To Date.", { type: "warning" });
            return;
        }
        if (!workingDays || workingDays <= 0) {
            this.notification.add("Working Days must be greater than 0.", { type: "warning" });
            return;
        }
        await this.executeApiWithModal({
            actionType: 'cash_indemnity',
            title: 'Fetching Cash Indemnity (CIAB) from CBS',
            subtitle: 'BUNNA BANK S.C. • FINACLE ALLOWANCE GATEWAY',
            icon: 'fa-shield',
            accentColor: 'emerald',
            secondaryActionLabel: 'View Cash Indemnity Adjustments',
            secondaryActionType: 'view_cash_indemnity',
            steps: [
                "Authenticating with CBS Finacle API Gateway...",
                `Submitting CIAB request (${fromDate} to ${toDate}, ${workingDays} days)...`,
                "Querying CBS job status & streaming branch allowances...",
                "Updating Payroll Adjustment & CIAB Clearing Accounts..."
            ],
            apiCall: async () => {
                const wizardId = await this.orm.create("cbs.cash.indemnity.wizard", [{
                    from_date: fromDate,
                    to_date: toDate,
                    working_days: parseInt(workingDays, 10),
                }]);
                let res = await this.orm.call("cbs.cash.indemnity.wizard", "action_fetch_cash_indemnity", [[wizardId]]);
                const isJobRunning = (r) => {
                    if (!r || !r.params) return false;
                    const msg = (r.params.message || "").toUpperCase();
                    const ttl = (r.params.title || "").toUpperCase();
                    return msg.includes("RUNNING") || ttl.includes("PROCESSING");
                };
                if (isJobRunning(res)) {
                    this.state.apiModal.currentStepIndex = 3;
                    this.state.apiModal.progressPercent = 78;
                    for (let pollCount = 1; pollCount <= 120; pollCount++) {
                        this.state.apiModal.steps = [
                            "Authenticating with CBS Finacle API Gateway...",
                            `Submitting CIAB request (${fromDate} to ${toDate}, ${workingDays} days)...`,
                            "Querying CBS job status & streaming branch allowances...",
                            `CBS Background Job RUNNING — Polling for COMPLETED status (Check #${pollCount})...`
                        ];
                        this.state.apiModal.progressPercent = Math.min(96, 78 + Math.floor(pollCount * 1.5));
                        await new Promise((resolve) => setTimeout(resolve, 2500));
                        res = await this.orm.call("cbs.cash.indemnity.wizard", "action_check_status", [[wizardId]]);
                        if (!isJobRunning(res)) {
                            break;
                        }
                    }
                }
                return res;
            },
            parseSuccess: (action, duration) => {
                const msg = (action && action.params && action.params.message) || "Cash Indemnity Allowance fetched from CBS Finacle successfully.";
                const title = (action && action.params && action.params.title) || "Cash Indemnity Sync Completed";
                return {
                    title: title,
                    message: msg,
                    badge: "200 OK • CBS SYNCED",
                    metrics: [
                        { label: "Status", value: "COMPLETED", icon: "fa-check-circle", color: "emerald" },
                        { label: "Working Days", value: `${workingDays} Days`, icon: "fa-calendar-check-o", color: "sky" },
                        { label: "Duration", value: `${duration}s`, icon: "fa-clock-o", color: "amber" },
                        { label: "Period", value: (this.state.selectedPeriod && this.state.selectedPeriod.name) || "Active", icon: "fa-calendar", color: "navy" },
                    ],
                };
            },
        });
    }

    async triggerSyncOdAsbeza() {
        if (this.isPeriodClosed) {
            this.notification.add("This payroll period is CLOSED. Adjustment synchronization is disabled (Viewing Mode Only).", { type: "warning" });
            return;
        }
        this.state.isSyncing = true;
        try {
            await this.executeApiWithModal({
                actionType: 'od_asbeza',
                title: 'Synchronizing OD & ASBEZA from CBS',
                subtitle: 'BUNNA BANK S.C. • FINACLE DEDUCTION GATEWAY',
                icon: 'fa-cloud-download',
                accentColor: 'sky',
                secondaryActionLabel: 'View Payroll Adjustments',
                secondaryActionType: 'view_adjustments',
                steps: [
                    "Authenticating with CBS Finacle Security Endpoint...",
                    "Requesting Bearer Token & validating active Payroll Period...",
                    "Calling /api/v2/payroll/load-deduction for OD & ASBEZA...",
                    "Populating remote deduction table & refreshing KPIs..."
                ],
                apiCall: async () => {
                    return await this.orm.call(
                        "hr.payroll.adjustment",
                        "action_fetch_cbs_od_asbeza",
                        [[]],
                        {}
                    );
                },
                parseSuccess: (action, duration) => {
                    const msg = (action && action.params && action.params.message) || "OD & ASBEZA deductions synchronized from CBS Finacle.";
                    const title = (action && action.params && action.params.title) || "CBS OD & ASBEZA Synchronized";
                    return {
                        title: title,
                        message: msg,
                        badge: "200 OK • DEDUCTIONS LOADED",
                        metrics: [
                            { label: "Gateway", value: "FINACLE CBS", icon: "fa-server", color: "sky" },
                            { label: "Status", value: "SYNCED", icon: "fa-check-circle", color: "emerald" },
                            { label: "Duration", value: `${duration}s`, icon: "fa-clock-o", color: "amber" },
                            { label: "Period", value: (this.state.selectedPeriod && this.state.selectedPeriod.name) || "Active", icon: "fa-calendar", color: "navy" },
                        ],
                    };
                },
            });
        } finally {
            this.state.isSyncing = false;
        }
    }

    openAutoBatchWizard() {
        if (this.isPeriodClosed) {
            this.notification.add("This payroll period is CLOSED. Batch generation is locked; opening existing batches list.", { type: "info" });
            this.openBatchesList();
            return;
        }
        this.action.doAction({
            name: "Auto-Generate Payroll Batches",
            type: "ir.actions.act_window",
            res_model: "hr.payroll.auto.batch.wizard",
            views: [[false, "form"]],
            target: "new",
            context: {
                default_period_id: this.state.selectedPeriodId,
            },
        });
    }

    openBatchesList() {
        this.action.doAction({
            name: "Payroll Batches",
            type: "ir.actions.act_window",
            res_model: "hr.payslip.run",
            views: [[false, "list"], [false, "form"]],
            domain: this.state.selectedPeriodId ? [["period_id", "=", this.state.selectedPeriodId]] : [],
            context: {
                default_period_id: this.state.selectedPeriodId,
            },
        });
    }

    openBatchRecord(batchId) {
        if (!batchId) return;
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "hr.payslip.run",
            res_id: batchId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    openPayslipsList(stateFilter = null) {
        const domain = this.state.selectedPeriodId ? [["period_id", "=", this.state.selectedPeriodId]] : [];
        if (stateFilter) {
            domain.push(["state", "=", stateFilter]);
        }
        this.action.doAction({
            name: stateFilter ? `Payslips (${stateFilter.toUpperCase()})` : "All Payslips",
            type: "ir.actions.act_window",
            res_model: "hr.payslip",
            views: [[false, "list"], [false, "form"]],
            domain: domain,
            context: {
                default_period_id: this.state.selectedPeriodId,
            },
        });
    }

    openJournalWizard() {
        if (this.isPeriodClosed) {
            this.notification.add("This payroll period is CLOSED. Journal generation is locked; opening existing journal entries list.", { type: "info" });
            this.openJournalEntriesList();
            return;
        }
        this.action.doAction({
            name: "Generate CBS Journal Entries",
            type: "ir.actions.act_window",
            res_model: "bunna.payroll.journal.wizard",
            views: [[false, "form"]],
            target: "new",
            context: {
                default_period_id: this.state.selectedPeriodId,
            },
        });
    }

    openJournalEntriesList(groupCode = null) {
        const domain = this.state.selectedPeriodId ? [["period_id", "=", this.state.selectedPeriodId]] : [];
        if (groupCode) {
            domain.push(["group_code", "=", groupCode]);
        }
        this.action.doAction({
            name: groupCode ? `CBS Journal Entries (Group ${groupCode})` : "CBS Journal Entries",
            type: "ir.actions.act_window",
            res_model: "bunna.payroll.journal.entry",
            views: [[false, "list"], [false, "form"]],
            domain: domain,
            context: {
                default_period_id: this.state.selectedPeriodId,
                search_default_group_by_group: 1,
            },
        });
    }

    openJournalEntriesForSol(solId) {
        const domain = this.state.selectedPeriodId ? [["period_id", "=", this.state.selectedPeriodId]] : [];
        if (solId) {
            domain.push(["sol_id", "=", String(solId)]);
        }
        this.action.doAction({
            name: `CBS Journal Entries (SOL ${solId})`,
            type: "ir.actions.act_window",
            res_model: "bunna.payroll.journal.entry",
            views: [[false, "list"], [false, "form"]],
            domain: domain,
            context: {
                default_period_id: this.state.selectedPeriodId,
            },
        });
    }

    openTransferredPayslips() {
        const domain = this.state.selectedPeriodId ? [["period_id", "=", this.state.selectedPeriodId]] : [];
        domain.push(["has_ou_transfer", "=", true]);
        this.action.doAction({
            name: "Mid-Period Branch Transfers & Intersol",
            type: "ir.actions.act_window",
            res_model: "hr.payslip",
            views: [[false, "list"], [false, "form"]],
            domain: domain,
            context: {
                default_period_id: this.state.selectedPeriodId,
            },
        });
    }

    openCashIndemnityAdjustments() {
        this.action.doAction({
            name: "Cash Indemnity Adjustments",
            type: "ir.actions.act_window",
            res_model: "hr.payroll.adjustment",
            views: [[false, "list"], [false, "form"]],
            domain: [["code", "in", ["CIAB", "CIA", "CIA-ALL", "CASH_INDEMNITY"]]],
        });
    }

    setAuditTab(tab) {
        this.state.activeAuditTab = tab;
    }

    closePeriodAction() {
        if (!this.state.selectedPeriodId) return;
        if (this.isPeriodClosed) {
            this.notification.add("This payroll period is already finalized and CLOSED.", { type: "info" });
            return;
        }
        const pName = (this.state.selectedPeriod && this.state.selectedPeriod.name) || 'Current Period';
        this.state.apiModal = Object.assign({}, this.state.apiModal, {
            isOpen: true,
            status: 'confirm',
            actionType: 'close_period',
            title: `Close & Lock Payroll Period (${pName})`,
            subtitle: 'BUNNA BANK S.C. • FINAL PERIOD CLOSURE',
            icon: 'fa-lock',
            accentColor: 'amber',
            responseTitle: 'Confirm Final Period Closure',
            responseMessage: `Are you sure you want to close "${pName}"? Once closed, batch generation, CBS API syncing, and salary recalculations will be locked into Read-Only Audit Mode.`,
            responseBadge: 'IRREVERSIBLE ACTION',
            metrics: [],
            secondaryActionLabel: '',
            secondaryActionType: '',
        });
    }

    async confirmClosePeriod() {
        const pName = (this.state.selectedPeriod && this.state.selectedPeriod.name) || 'Current Period';
        await this.executeApiWithModal({
            actionType: 'close_period',
            title: `Finalizing & Closing ${pName}`,
            subtitle: 'BUNNA BANK S.C. • PERIOD LOCKING ENGINE',
            icon: 'fa-lock',
            accentColor: 'amber',
            steps: [
                "Validating payroll period & batch statuses...",
                "Verifying CBS Finacle Debit/Credit ledger equilibrium...",
                "Locking payroll period into Read-Only Audit Mode...",
                "Refreshing executive dashboard snapshot..."
            ],
            apiCall: async () => {
                await this.orm.call(
                    "hr.payroll.period",
                    "action_close_period",
                    [[this.state.selectedPeriodId]]
                );
                return true;
            },
            parseSuccess: (res, duration) => ({
                title: `Payroll Period "${pName}" Closed`,
                message: `The payroll period "${pName}" has been successfully finalized and locked. All historical payslips and CBS Finacle journal entries remain available in Read-Only Audit Mode.`,
                badge: "LOCKED • CLOSED",
                metrics: [
                    { label: "Period", value: pName, icon: "fa-calendar", color: "navy" },
                    { label: "State", value: "CLOSED", icon: "fa-lock", color: "amber" },
                    { label: "Slips", value: String(this.state.kpis.total_slips || 0), icon: "fa-file-text-o", color: "emerald" },
                    { label: "Duration", value: `${duration}s`, icon: "fa-clock-o", color: "sky" },
                ],
            }),
        });
    }

    setCoverageTab(tab, filter = null) {
        // Support legacy tab names
        if (tab === 'missing') tab = 'unprocessed';
        if (tab === 'proportional') {
            tab = 'processed';
            filter = 'proportional';
        }
        this.state.activeCoverageTab = tab;
        if (filter !== null) {
            this.state.coverageFilter = filter;
        }
    }

    setCoverageFilter(filter) {
        this.state.coverageFilter = filter;
    }

    get filteredProcessedSlips() {
        const filter = this.state.coverageFilter || 'all';
        const slips = this.state.coverage.processed_slips || [];
        if (filter === 'full') return slips.filter(s => s.category_key === 'full');
        if (filter === 'proportional') return slips.filter(s => s.category_key === 'proportional');
        if (filter === 'partial') return slips.filter(s => s.category_key === 'partial');
        return slips;
    }

    openEmployeeForm(empId) {
        if (!empId) return;
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "hr.employee",
            res_id: empId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    openContractForm(empId) {
        if (!empId) return;
        this.action.doAction({
            type: "ir.actions.act_window",
            name: "Employment Contract / Version",
            res_model: "hr.version",
            views: [[false, "form"]],
            target: "current",
            context: {
                default_employee_id: empId,
            },
        });
    }

    openPayslipForm(slipId) {
        if (!slipId) return;
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "hr.payslip",
            res_id: slipId,
            views: [[false, "form"]],
            target: "current",
        });
    }

    openSummaryReportWizard() {
        this.action.doAction({
            name: "Payroll Summary Report",
            type: "ir.actions.act_window",
            res_model: "bunna.payroll.summary.report.wizard",
            views: [[false, "form"]],
            target: "new",
            context: {
                default_period_id: this.state.selectedPeriodId,
            },
        });
    }

    openCbsBulkList() {
        const domain = this.state.selectedPeriodId ? [["period_id", "=", this.state.selectedPeriodId]] : [];
        this.action.doAction({
            name: "CBS Bulk & Posting",
            type: "ir.actions.act_window",
            res_model: "payroll.cbs.bulk",
            views: [[false, "list"], [false, "form"]],
            domain: domain,
            context: {
                default_period_id: this.state.selectedPeriodId,
            },
        });
    }

    onStepClick(step) {
        if (!step || !step.action_name) return;
        if (this.isPeriodClosed) {
            // Closed period: Only viewing actions are permitted
            switch (step.action_name) {
                case "open_period_form":
                    this.openPeriodForm();
                    break;
                case "open_batches_list":
                case "open_auto_batch_wizard":
                    this.openBatchesList();
                    break;
                case "open_payslips_list":
                    this.openPayslipsList();
                    break;
                case "open_summary_report_wizard":
                    this.openSummaryReportWizard();
                    break;
                case "open_journal_entries_list":
                case "open_journal_wizard":
                    this.openJournalEntriesList();
                    break;
                case "open_cbs_bulk_list":
                    this.openCbsBulkList();
                    break;
                default:
                    this.openPeriodForm();
                    break;
            }
            return;
        }
        switch (step.action_name) {
            case "open_period_form":
                this.openPeriodForm();
                break;
            case "open_fetch_indemnity_wizard":
                this.openFetchIndemnity();
                break;
            case "open_auto_batch_wizard":
                this.openAutoBatchWizard();
                break;
            case "open_batches_list":
                this.openBatchesList();
                break;
            case "open_payslips_list":
                this.openPayslipsList();
                break;
            case "open_summary_report_wizard":
                this.openSummaryReportWizard();
                break;
            case "open_journal_wizard":
                this.openJournalWizard();
                break;
            case "open_journal_entries_list":
                this.openJournalEntriesList();
                break;
            case "open_cbs_bulk_list":
                this.openCbsBulkList();
                break;
            default:
                break;
        }
    }
}

registry.category("actions").add("bunna_hr_payroll.payroll_dashboard", BunnaPayrollDashboard);

export { BunnaPayrollDashboard };
