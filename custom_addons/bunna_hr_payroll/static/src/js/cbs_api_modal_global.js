/** @odoo-module **/

import { Component, reactive, useState, onMounted, onWillUnmount } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { rpc } from "@web/core/network/rpc";
import { makeContext } from "@web/core/context";

const API_BUTTON_CONFIG = {
    action_fetch_cbs_od_asbeza: {
        title: "Synchronizing OD & ASBEZA from CBS",
        subtitle: "BUNNA BANK S.C. • FINACLE DEDUCTION GATEWAY",
        icon: "fa-cloud-download",
        steps: [
            "Authenticating with CBS Finacle Security Endpoint...",
            "Requesting Bearer Token & validating active Payroll Period...",
            "Calling /api/v2/payroll/load-deduction for OD & ASBEZA...",
            "Populating remote deduction table & verifying records..."
        ],
    },
    action_fetch_cash_indemnity: {
        title: "Fetching Cash Indemnity (CIAB) from CBS",
        subtitle: "BUNNA BANK S.C. • FINACLE ALLOWANCE GATEWAY",
        icon: "fa-shield",
        steps: [
            "Authenticating with CBS Finacle API Gateway...",
            "Submitting Cash Indemnity Allowance request...",
            "Querying CBS job status & streaming branch records...",
            "Updating Payroll Adjustments & CIAB Clearing Accounts..."
        ],
    },
    action_check_status: {
        title: "Querying CBS Cash Indemnity Job Status",
        subtitle: "BUNNA BANK S.C. • FINACLE STATUS MONITOR",
        icon: "fa-info-circle",
        steps: [
            "Authenticating with CBS Finacle Gateway...",
            "Querying remote CIAB background job status...",
            "Parsing execution summary & record counts...",
            "Formatting response..."
        ],
    },
    action_call_pre_validate_api: {
        title: "Validating Employee Accounts with CBS Finacle",
        subtitle: "BUNNA BANK S.C. • ACCOUNT PRE-VALIDATION API",
        icon: "fa-check-circle",
        steps: [
            "Connecting to CBS Finacle Account Verification API...",
            "Authenticating & preparing employee account batch...",
            "Checking account existence, freeze, close & status flags...",
            "Updating validation results in Employee Account Validation..."
        ],
    },
    action_validate_all_accounts: {
        title: "Running Full Account Validation via CBS",
        subtitle: "BUNNA BANK S.C. • JOURNAL ACCOUNT VALIDATION",
        icon: "fa-check-circle",
        steps: [
            "Connecting to CBS Finacle Account Gateway...",
            "Validating all debit/credit GL & employee accounts...",
            "Cross-checking SOL operating unit mappings...",
            "Updating validation status..."
        ],
    },
    action_transfer_data_to_cbs: {
        title: "Transferring Payroll Journal Data to CBS Finacle",
        subtitle: "BUNNA BANK S.C. • CBS CORE BANKING POSTING",
        icon: "fa-cloud-upload",
        steps: [
            "Verifying Debit/Credit equilibrium across all Groups...",
            "Authenticating with CBS Finacle Bulk Transfer API...",
            "Streaming payroll journal batches to Finacle Core Banking...",
            "Confirming transaction references & updating ledger status..."
        ],
    },
    action_bulk_generate: {
        title: "Executing CBS Bulk Generation & Posting",
        subtitle: "BUNNA BANK S.C. • CBS BULK DISBURSEMENT ENGINE",
        icon: "fa-cubes",
        steps: [
            "Authenticating with CBS Finacle Bulk Gateway...",
            "Preparing bulk transaction payload...",
            "Submitting bulk upload to Finacle Core Banking...",
            "Recording posted/failed row counts & batch status..."
        ],
    },
    action_validate_account: {
        title: "Validating Bulk Accounts via CBS Finacle",
        subtitle: "BUNNA BANK S.C. • BULK ACCOUNT VALIDATION",
        icon: "fa-check-circle",
        steps: [
            "Authenticating with CBS Finacle Gateway...",
            "Scanning accounts in selected Bulk Batch...",
            "Verifying account status, freeze & close flags...",
            "Updating validation status..."
        ],
    },
    action_confirm_replace: {
        title: "Replacing Suspense Accounts in CBS",
        subtitle: "BUNNA BANK S.C. • CBS SUSPENSE ACCOUNT REPLACE",
        icon: "fa-exchange",
        steps: [
            "Authenticating with CBS Finacle Gateway...",
            "Preparing suspense replacement payload...",
            "Calling CBS Finacle Suspense Replace API...",
            "Confirming replacement response..."
        ],
    },
    action_post_bulk: {
        title: "Posting CBS Bulk Batch to Finacle",
        subtitle: "BUNNA BANK S.C. • CBS BULK POSTING GATEWAY",
        icon: "fa-cloud-upload",
        steps: [
            "Verifying bulk batch Debit/Credit balance...",
            "Authenticating with CBS Finacle Posting API...",
            "Submitting bulk posting transaction to Finacle...",
            "Recording posting response & status..."
        ],
    },
    action_close_period: {
        title: "Finalizing & Closing Payroll Period",
        subtitle: "BUNNA BANK S.C. • PERIOD LOCKING ENGINE",
        icon: "fa-lock",
        steps: [
            "Validating payroll period & batch statuses...",
            "Verifying CBS Finacle ledger balances...",
            "Locking payroll period into Read-Only Audit Mode...",
            "Completing period closure..."
        ],
    },
    action_compute_sheet: {
        title: "Computing Payroll Sheet",
        subtitle: "BUNNA BANK S.C. • PAYROLL COMPUTATION ENGINE",
        icon: "fa-calculator",
        steps: [
            "Loading active payslip batch & employee contracts...",
            "Resolving salary rules, grades & allowances...",
            "Calculating gross, deductions & net salary per employee...",
            "Generating payslip lines & finalizing computation..."
        ],
    },
    action_generate_batches: {
        title: "Creating Batches & Generating Payslips",
        subtitle: "BUNNA BANK S.C. • AUTO-BATCH PAYROLL ENGINE",
        icon: "fa-layer-group",
        steps: [
            "Evaluating eligible employees & operating unit filters...",
            "Creating payroll batches by category & banking type...",
            "Generating employee payslips & linking contracts...",
            "Finalizing batch records & preparing summary..."
        ],
    },
    compute_sheet: {
        title: "Generating & Computing Payslips",
        subtitle: "BUNNA BANK S.C. • PAYSLIP GENERATION ENGINE",
        icon: "fa-cogs",
        steps: [
            "Validating selected employees & payroll period...",
            "Creating payslips & loading worked days / inputs...",
            "Evaluating salary rules, allowances & deductions...",
            "Saving computed payslip lines..."
        ],
    },
    action_generate_journal_entries: {
        title: "Generating CBS Payroll Journal Entries",
        subtitle: "BUNNA BANK S.C. • FINACLE GL ACCOUNTING ENGINE",
        icon: "fa-book",
        steps: [
            "Loading confirmed payslips & adjustment records...",
            "Resolving SOL IDs, IFB/Conventional GLs & transfers...",
            "Aggregating Group 10–90 Debit & Credit entries...",
            "Verifying group balance & saving journal entries..."
        ],
    },
};

const modalState = reactive({
    isOpen: false,
    status: "idle", // 'processing' | 'success' | 'warning' | 'error'
    title: "",
    subtitle: "",
    icon: "fa-cloud-download",
    progressPercent: 0,
    elapsedSeconds: "0.0",
    currentStepIndex: 0,
    steps: [],
    responseTitle: "",
    responseMessage: "",
    responseSummary: "",
    responseRows: [],
    responseIssues: [],
    responseBadge: "",
    metrics: [],
    timestamp: "",
});

let _timerInterval = null;
let _stepInterval = null;
let _pendingNextAction = null;
let _pendingOnClose = null;
let _retryCallback = null;

function clearTimers() {
    if (_timerInterval) {
        clearInterval(_timerInterval);
        _timerInterval = null;
    }
    if (_stepInterval) {
        clearInterval(_stepInterval);
        _stepInterval = null;
    }
}

function formatHumanLabel(rawKey) {
    if (!rawKey) return "";
    const overrides = {
        periodId: "Payroll Period ID",
        totalRows: "Total Rows",
        accountsChecked: "Accounts Checked",
        validRows: "Valid Accounts",
        invalidRows: "Invalid Accounts",
        rowsUpdated: "Rows Updated",
        rowsInserted: "Rows Inserted",
        transferredRows: "Transferred Rows",
        postedRows: "Posted Rows",
        failedRows: "Failed Rows",
        replacedRows: "Replaced Rows",
        totalBulks: "Total Bulks",
        requestsCreated: "Requests Created",
        reportCodeCleared: "Report Code Cleared",
        reportCodeSetTo070: "Report Code Set to 070",
        intersolRowsFixed: "Intersol Rows Fixed",
        intersolAccountsUpdatedInFinacle: "Intersol Updated in Finacle",
        totalMs: "Processing Time",
    };
    const key = String(rawKey).trim();
    if (overrides[key]) return overrides[key];
    return key
        .replace(/_/g, " ")
        .replace(/([a-z0-9])([A-Z])/g, "$1 $2")
        .replace(/\b\w/g, (c) => c.toUpperCase());
}

function formatDisplayValue(key, val) {
    if (val === null || val === undefined || val === "") return "-";
    if (String(key).toLowerCase().includes("periodid")) {
        return `#${val}`;
    }
    if (String(key) === "totalMs" && !isNaN(Number(val))) {
        return `${(Number(val) / 1000).toFixed(2)}s`;
    }
    if (typeof val === "number" && Number.isFinite(val)) {
        return val.toLocaleString("en-US");
    }
    const strVal = String(val).trim();
    if (/^-?\d+(\.\d+)?$/.test(strVal) && !strVal.startsWith("0") && strVal.length <= 12) {
        return Number(strVal).toLocaleString("en-US");
    }
    return strVal;
}

function inferRowTone(label, value) {
    const l = String(label || "").toLowerCase();
    const num = Number(String(value || "").replace(/,/g, ""));
    if (l.includes("invalid") || l.includes("failed") || l.includes("error")) {
        return !isNaN(num) && num > 0 ? "danger" : "success";
    }
    if (l.includes("valid") || l.includes("posted") || l.includes("inserted") || l.includes("transferred") || l.includes("replaced")) {
        return "success";
    }
    if (l.includes("status") || l.includes("state")) {
        const v = String(value || "").toUpperCase();
        if (["FAILED", "ERROR", "VALIDATION_FAILED", "INVALID"].includes(v)) return "danger";
        if (["PARTIAL", "WARNING", "RUNNING", "IN_PROGRESS"].includes(v)) return "warning";
        if (["COMPLETED", "SUCCESS", "DONE", "POSTED", "VALIDATED", "SYNCED"].includes(v)) return "success";
    }
    return "neutral";
}

function splitTopLevelCommas(str) {
    const parts = [];
    let current = "";
    let depth = 0;
    for (let i = 0; i < str.length; i++) {
        const ch = str[i];
        if (ch === "{" || ch === "[") depth++;
        else if (ch === "}" || ch === "]") depth = Math.max(0, depth - 1);
        if (ch === "," && depth === 0) {
            if (current.trim()) parts.push(current.trim());
            current = "";
        } else {
            current += ch;
        }
    }
    if (current.trim()) parts.push(current.trim());
    return parts;
}

export function parseFormattedResponse(rawInput) {
    if (rawInput === null || rawInput === undefined) {
        return { summaryText: "Operation completed.", detailRows: [], issueTags: [] };
    }

    let text = typeof rawInput === "string" ? rawInput.trim() : JSON.stringify(rawInput, null, 2);
    if (!text) {
        return { summaryText: "Operation completed.", detailRows: [], issueTags: [] };
    }

    const detailRows = [];
    const issueTags = [];
    const summaryLines = [];

    // 1. Handle raw Java Map output e.g. "Batch validation done: {periodId=4, ... byRemark={...}}, total 12055 ms"
    const javaMapMatch = text.match(/^([^:{]+?):\s*\{([\s\S]*)\}(?:,\s*total\s+(\d+)\s*ms)?$/i);
    if (javaMapMatch && text.includes("=")) {
        const headline = javaMapMatch[1].trim().replace(/\bdone\b/i, "completed");
        const body = javaMapMatch[2];
        const totalMs = javaMapMatch[3];
        const parts = splitTopLevelCommas(body);
        const hiddenZeroKeys = new Set([
            "reportCodeCleared",
            "reportCodeSetTo070",
            "intersolRowsFixed",
            "intersolAccountsUpdatedInFinacle",
        ]);

        for (const part of parts) {
            const eqIdx = part.indexOf("=");
            if (eqIdx === -1) continue;
            const k = part.slice(0, eqIdx).trim();
            const v = part.slice(eqIdx + 1).trim();

            if (v.startsWith("{") && v.endsWith("}")) {
                const innerParts = splitTopLevelCommas(v.slice(1, -1));
                let nonZeroCount = 0;
                for (const ip of innerParts) {
                    const ieq = ip.indexOf("=");
                    if (ieq === -1) continue;
                    const ik = ip.slice(0, ieq).trim();
                    const iv = ip.slice(ieq + 1).trim();
                    const num = Number(iv);
                    if (!isNaN(num) && num > 0) {
                        nonZeroCount++;
                        issueTags.push({ label: ik, count: num.toLocaleString("en-US"), tone: "warning" });
                    }
                }
                if (innerParts.length > 0 && nonZeroCount === 0) {
                    issueTags.push({ label: "No account issues detected", count: "0", tone: "success" });
                }
                continue;
            }

            if (hiddenZeroKeys.has(k) && Number(v) === 0) {
                continue;
            }
            const label = formatHumanLabel(k);
            const displayVal = formatDisplayValue(k, v);
            detailRows.push({ label, value: displayVal, tone: inferRowTone(label, displayVal) });
        }

        if (totalMs) {
            detailRows.push({ label: "Processing Time", value: formatDisplayValue("totalMs", totalMs), tone: "neutral" });
        }

        return {
            summaryText: `${headline}.`,
            detailRows,
            issueTags,
        };
    }

    // 2. Handle pure JSON string response
    if ((text.startsWith("{") && text.endsWith("}")) || (text.startsWith("[") && text.endsWith("]"))) {
        try {
            const parsed = JSON.parse(text);
            if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
                const msg = parsed.message || parsed.msg || parsed.description || parsed.error || "";
                const ignoreKeys = new Set(["message", "msg", "description", "error", "timestamp", "path", "trace"]);
                for (const [k, v] of Object.entries(parsed)) {
                    if (ignoreKeys.has(k) || v === null || v === undefined || typeof v === "object") continue;
                    const label = formatHumanLabel(k);
                    const val = formatDisplayValue(k, v);
                    detailRows.push({ label, value: val, tone: inferRowTone(label, val) });
                }
                return {
                    summaryText: msg ? String(msg).trim() : "Gateway response received.",
                    detailRows,
                    issueTags,
                };
            }
        } catch {
            // fall through to line-by-line parser
        }
    }

    // 3. Handle multi-line / Label: Value messages
    const rawLines = text.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
    for (const line of rawLines) {
        // Unwrap trailing inline JSON in lines like "CBS failed (HTTP 400): { ... }"
        const jsonIdx = line.indexOf("{");
        if (jsonIdx > 0 && line.endsWith("}")) {
            try {
                const parsedTail = JSON.parse(line.slice(jsonIdx));
                const prefix = line.slice(0, jsonIdx).replace(/:\s*$/, "").trim();
                const innerMsg = parsedTail.message || parsedTail.error || parsedTail.description || "";
                if (innerMsg) {
                    summaryLines.push(prefix ? `${prefix}: ${innerMsg}` : String(innerMsg));
                    continue;
                }
            } catch {
                // keep original line
            }
        }

        const kvMatch = line.match(/^([A-Za-z0-9 /&()._-]{2,42}):\s+(.+)$/);
        if (kvMatch && !/^https?$/i.test(kvMatch[1])) {
            const label = kvMatch[1].trim();
            const value = kvMatch[2].trim();
            detailRows.push({ label, value, tone: inferRowTone(label, value) });
        } else {
            summaryLines.push(line);
        }
    }

    return {
        summaryText: summaryLines.join("\n") || (detailRows.length ? "" : text),
        detailRows,
        issueTags,
    };
}

export function extractFriendlyErrorInfo(error) {
    let rawMessage = "An unexpected error occurred during the operation.";
    if (error) {
        if (error.data && error.data.message) {
            rawMessage = error.data.message;
        } else if (Array.isArray(error.data?.arguments) && error.data.arguments[0]) {
            rawMessage = String(error.data.arguments[0]);
        } else if (error.message && error.message !== "Odoo Server Error") {
            rawMessage = error.message;
        } else if (error.data && error.data.debug) {
            const lines = error.data.debug.split("\n").filter((l) => l.trim());
            rawMessage = lines[lines.length - 1] || error.message || rawMessage;
        } else {
            rawMessage = String(error);
        }
    }

    const exceptionName = error?.data?.name || "";
    const isOdooUserValidation =
        exceptionName.includes("UserError") ||
        exceptionName.includes("ValidationError") ||
        exceptionName.includes("RedirectWarning");

    const lower = String(rawMessage || "").toLowerCase();
    const isNetworkOrServerFault =
        lower.includes("failed to connect") ||
        lower.includes("failed to call") ||
        lower.includes("connection") ||
        lower.includes("timed out") ||
        lower.includes("timeout") ||
        lower.includes("http 5") ||
        lower.includes("http 401") ||
        lower.includes("http 403") ||
        lower.includes("http 404") ||
        lower.includes("traceback") ||
        (!isOdooUserValidation && error?.type === "server");

    const isNotice = isOdooUserValidation && !isNetworkOrServerFault;

    return {
        message: rawMessage,
        isNotice,
    };
}

export class CbsApiModalOverlay extends Component {
    static template = "bunna_hr_payroll.CbsApiModalOverlay";
    static props = {};

    setup() {
        this.state = useState(modalState);
        this.action = useService("action");

        this._onKeyDown = (ev) => {
            if (!this.state.isOpen) return;
            if (this.state.status === "processing") {
                if (ev.key === "Escape" || ev.key === "F5") {
                    ev.preventDefault();
                    ev.stopPropagation();
                }
            } else if (ev.key === "Escape") {
                this.closeModal();
            }
        };

        onMounted(() => {
            window.addEventListener("keydown", this._onKeyDown, true);
        });

        onWillUnmount(() => {
            window.removeEventListener("keydown", this._onKeyDown, true);
            clearTimers();
        });
    }

    async closeModal() {
        if (this.state.status === "processing") return;
        clearTimers();
        const nextAct = _pendingNextAction;
        const onCloseCb = _pendingOnClose;
        _pendingNextAction = null;
        _pendingOnClose = null;
        this.state.isOpen = false;
        this.state.status = "idle";

        if (nextAct && nextAct.type !== "ir.actions.act_window_close") {
            try {
                await this.action.doAction(nextAct);
            } catch {
                // Ignore navigation interruption if view was already closed/reloaded
            }
        }
        if (onCloseCb) {
            try {
                await onCloseCb();
            } catch {
                // Ignore reload callback error after dialog unmount
            }
        }
    }

    async retryOperation() {
        if (_retryCallback) {
            await _retryCallback();
        }
    }
}

registry.category("main_components").add("BunnaCbsApiModalOverlay", {
    Component: CbsApiModalOverlay,
});

export const bunnaCbsApiInterceptorService = {
    dependencies: ["action"],
    start(env, { action }) {
        const origDoActionButton = action.doActionButton;

        action.doActionButton = async function (params, options = {}) {
            const btnName = params && params.name;
            if (params && params.type === "object" && btnName && API_BUTTON_CONFIG[btnName]) {
                const cfg = API_BUTTON_CONFIG[btnName];
                const runCall = async () => {
                    clearTimers();
                    _pendingNextAction = null;
                    _pendingOnClose = params.onClose || null;
                    _retryCallback = runCall;

                    const startTime = Date.now();
                    const steps = cfg.steps || [
                        "Connecting to CBS Finacle Gateway...",
                        "Authenticating & executing request...",
                        "Validating response...",
                        "Completing operation..."
                    ];

                    Object.assign(modalState, {
                        isOpen: true,
                        status: "processing",
                        title: cfg.title,
                        subtitle: cfg.subtitle,
                        icon: cfg.icon,
                        progressPercent: 12,
                        elapsedSeconds: "0.0",
                        currentStepIndex: 0,
                        steps,
                        responseTitle: "",
                        responseMessage: "",
                        responseSummary: "",
                        responseRows: [],
                        responseIssues: [],
                        responseBadge: "",
                        metrics: [],
                        timestamp: "",
                    });

                    _timerInterval = setInterval(() => {
                        modalState.elapsedSeconds = ((Date.now() - startTime) / 1000).toFixed(1);
                    }, 100);

                    _stepInterval = setInterval(() => {
                        if (modalState.currentStepIndex < steps.length - 1) {
                            modalState.currentStepIndex += 1;
                            modalState.progressPercent = Math.min(90, 20 + modalState.currentStepIndex * 24);
                        }
                    }, 850);

                    try {
                        let context = {};
                        try {
                            context = makeContext([params.context, params.buttonContext]);
                        } catch {
                            context = Object.assign(
                                {},
                                typeof params.context === "object" && params.context ? params.context : {},
                                typeof params.buttonContext === "object" && params.buttonContext ? params.buttonContext : {}
                            );
                        }

                        let args = params.resId ? [[params.resId]] : [params.resIds || []];
                        if (params.args) {
                            if (Array.isArray(params.args)) {
                                args = args.concat(params.args);
                            } else if (typeof params.args === "string") {
                                try {
                                    const additionalArgs = JSON.parse(params.args.replace(/'/g, '"'));
                                    if (Array.isArray(additionalArgs)) {
                                        args = args.concat(additionalArgs);
                                    }
                                } catch {
                                    // ignore unparseable args
                                }
                            }
                        }

                        let result = await rpc(`/web/dataset/call_button/${params.resModel}/${params.name}`, {
                            args,
                            kwargs: { context },
                            method: params.name,
                            model: params.resModel,
                        });

                        const isJobRunning = (res) => {
                            if (!res || !res.params) return false;
                            const msg = (res.params.message || "").toUpperCase();
                            const ttl = (res.params.title || "").toUpperCase();
                            return msg.includes("RUNNING") || ttl.includes("PROCESSING");
                        };

                        // If Finacle reports the background job is still RUNNING, keep modal locked and poll until COMPLETED
                        if (params.resModel === "cbs.cash.indemnity.wizard" && isJobRunning(result)) {
                            modalState.currentStepIndex = steps.length - 1;
                            modalState.progressPercent = 78;
                            const maxPolls = 120; // up to 5 minutes (120 * 2.5s)
                            for (let pollCount = 1; pollCount <= maxPolls; pollCount++) {
                                modalState.steps = [
                                    ...steps.slice(0, steps.length - 1),
                                    `CBS Background Job RUNNING — Polling for COMPLETED status (Check #${pollCount})...`,
                                ];
                                modalState.progressPercent = Math.min(96, 78 + Math.floor(pollCount * 1.5));
                                await new Promise((resolve) => setTimeout(resolve, 2500));

                                try {
                                    const pollResult = await rpc(`/web/dataset/call_button/cbs.cash.indemnity.wizard/action_check_status`, {
                                        args,
                                        kwargs: { context },
                                        method: "action_check_status",
                                        model: "cbs.cash.indemnity.wizard",
                                    });
                                    result = pollResult;
                                    if (!isJobRunning(result)) {
                                        break;
                                    }
                                } catch {
                                    // Keep last known status if a transient poll check fails
                                    break;
                                }
                            }
                        }

                        clearTimers();
                        const duration = ((Date.now() - startTime) / 1000).toFixed(2);
                        const nowStr = new Date().toLocaleTimeString();

                        modalState.progressPercent = 100;
                        modalState.currentStepIndex = steps.length;
                        modalState.elapsedSeconds = duration;
                        modalState.timestamp = nowStr;

                        let rawResponseText = "";
                        if (result && result.tag === "display_notification" && result.params) {
                            const notifType = String(result.params.type || "success").toLowerCase();
                            const isDanger = notifType === "danger";
                            const isWarning = notifType === "warning";
                            const isInfo = notifType === "info";

                            modalState.status = isDanger ? "error" : (isWarning ? "warning" : "success");
                            modalState.responseTitle = result.params.title || cfg.title;
                            rawResponseText = result.params.message || "Operation completed.";
                            modalState.responseBadge = isDanger
                                ? "FAILED • ALERT"
                                : (isWarning ? "COMPLETED • ATTENTION" : (isInfo ? "IN PROGRESS • INFO" : "200 OK • VERIFIED"));
                            _pendingNextAction = result.params.next || { type: "ir.actions.client", tag: "reload" };
                        } else if (result && typeof result === "object" && result.type === "ir.actions.act_window_close") {
                            modalState.status = "success";
                            modalState.responseTitle = `${cfg.title} — Completed`;
                            rawResponseText = "The operation completed successfully. Click 'Done & Continue' to return.";
                            modalState.responseBadge = "200 OK • COMPLETED";
                            _pendingNextAction = result;
                        } else if (result && typeof result === "object" && result.type) {
                            modalState.status = "success";
                            modalState.responseTitle = `${cfg.title} — Completed`;
                            rawResponseText = "The operation finished cleanly. Click 'Done & Continue' to view the updated records.";
                            modalState.responseBadge = "200 OK • COMPLETED";
                            _pendingNextAction = result;
                        } else {
                            modalState.status = "success";
                            modalState.responseTitle = `${cfg.title} — Completed`;
                            rawResponseText = "The operation completed successfully.";
                            modalState.responseBadge = "200 OK • COMPLETED";
                            _pendingNextAction = { type: "ir.actions.client", tag: "reload" };
                        }

                        const formatted = parseFormattedResponse(rawResponseText);
                        modalState.responseMessage = rawResponseText;
                        modalState.responseSummary = formatted.summaryText;
                        modalState.responseRows = formatted.detailRows;
                        modalState.responseIssues = formatted.issueTags;

                        const statusVal = modalState.status === "error"
                            ? "FAILED"
                            : (modalState.status === "warning" ? "ATTENTION" : "SUCCESS");
                        const statusColor = modalState.status === "error"
                            ? "amber"
                            : (modalState.status === "warning" ? "amber" : "emerald");
                        const statusIcon = modalState.status === "error"
                            ? "fa-times-circle"
                            : (modalState.status === "warning" ? "fa-exclamation-circle" : "fa-check-circle");

                        modalState.metrics = [
                            { label: "Status", value: statusVal, icon: statusIcon, color: statusColor },
                            { label: "Gateway", value: "FINACLE CBS", icon: "fa-server", color: "sky" },
                            { label: "Duration", value: `${duration}s`, icon: "fa-clock-o", color: "amber" },
                            { label: "Timestamp", value: nowStr, icon: "fa-history", color: "navy" },
                        ];
                    } catch (error) {
                        clearTimers();
                        const duration = ((Date.now() - startTime) / 1000).toFixed(2);
                        const nowStr = new Date().toLocaleTimeString();
                        const errInfo = extractFriendlyErrorInfo(error);
                        const formatted = parseFormattedResponse(errInfo.message);

                        modalState.status = errInfo.isNotice ? "warning" : "error";
                        modalState.elapsedSeconds = duration;
                        modalState.timestamp = nowStr;
                        modalState.responseTitle = errInfo.isNotice
                            ? `${cfg.title} — Action Required`
                            : `${cfg.title} — Failed`;
                        modalState.responseMessage = errInfo.message;
                        modalState.responseSummary = formatted.summaryText;
                        modalState.responseRows = formatted.detailRows;
                        modalState.responseIssues = formatted.issueTags;
                        modalState.responseBadge = errInfo.isNotice
                            ? "NOTICE • ACTION REQUIRED"
                            : "FAILED • INTERRUPTED";
                        modalState.metrics = [
                            { label: "Status", value: errInfo.isNotice ? "NOTICE" : "FAILED", icon: errInfo.isNotice ? "fa-info-circle" : "fa-times-circle", color: "amber" },
                            { label: "Gateway", value: "FINACLE CBS", icon: "fa-server", color: "sky" },
                            { label: "Duration", value: `${duration}s`, icon: "fa-clock-o", color: "amber" },
                            { label: "Timestamp", value: nowStr, icon: "fa-history", color: "navy" },
                        ];
                    }
                };

                await runCall();
                return;
            }
            return origDoActionButton.call(this, params, options);
        };
    },
};

registry.category("services").add("bunna_cbs_api_interceptor", bunnaCbsApiInterceptorService);
