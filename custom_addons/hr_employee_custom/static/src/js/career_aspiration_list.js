/** @odoo-module **/

import { onWillStart, useState } from "@odoo/owl";
import { user } from "@web/core/user";
import { registry } from "@web/core/registry";
import { useBus, useService } from "@web/core/utils/hooks";
import { ListController } from "@web/views/list/list_controller";
import { listView } from "@web/views/list/list_view";

const STATUS_FILTERS = [
    {
        name: "aspiration_draft",
        label: "Draft",
        domain: [["state", "=", "draft"]],
    },
    {
        name: "aspiration_pending",
        label: "Pending Review",
        domain: [["state", "in", ["submitted", "manager_review"]]],
    },
    {
        name: "aspiration_approved",
        label: "Approved / Active",
        domain: [["state", "=", "approved"]],
    },
    {
        name: "aspiration_cancelled",
        label: "Cancelled",
        domain: [["state", "in", ["cancelled", "withdrawn"]]],
    },
];

function formatDate(d) {
    const year = d.getFullYear();
    const month = String(d.getMonth() + 1).padStart(2, "0");
    const day = String(d.getDate()).padStart(2, "0");
    return `${year}-${month}-${day}`;
}

function getDateRangeForPreset(preset) {
    const now = new Date();
    const y = now.getFullYear();
    const m = now.getMonth();
    const d = now.getDate();

    if (preset === "today") {
        const todayStr = formatDate(now);
        return { from: todayStr, to: todayStr };
    }
    if (preset === "this_week") {
        const dayOfWeek = (now.getDay() + 6) % 7;
        const monday = new Date(y, m, d - dayOfWeek);
        const sunday = new Date(y, m, d - dayOfWeek + 6);
        return { from: formatDate(monday), to: formatDate(sunday) };
    }
    if (preset === "this_month") {
        const firstDay = new Date(y, m, 1);
        const lastDay = new Date(y, m + 1, 0);
        return { from: formatDate(firstDay), to: formatDate(lastDay) };
    }
    if (preset === "this_quarter") {
        const qStartMonth = Math.floor(m / 3) * 3;
        const firstDay = new Date(y, qStartMonth, 1);
        const lastDay = new Date(y, qStartMonth + 3, 0);
        return { from: formatDate(firstDay), to: formatDate(lastDay) };
    }
    if (preset === "this_year") {
        const firstDay = new Date(y, 0, 1);
        const lastDay = new Date(y, 11, 31);
        return { from: formatDate(firstDay), to: formatDate(lastDay) };
    }
    return null;
}

function getPresetLabel(preset) {
    switch (preset) {
        case "today": return "Today";
        case "this_week": return "This Week";
        case "this_month": return "This Month";
        case "this_quarter": return "This Quarter";
        case "this_year": return "This Year";
        default: return "Custom Range";
    }
}

export class CareerAspirationListController extends ListController {
    static template = "hr_employee_custom.CareerAspirationListView";

    setup() {
        super.setup();
        this.orm = useService("orm");
        this.actionService = useService("action");

        this.permissions = useState({
            isPPDDorAdmin: false,
        });

        this.dateState = useState({
            dateField: "submission_date",
            preset: "all",
            isCustom: false,
            dateFrom: "",
            dateTo: "",
            hasActiveDate: false,
            activeFilterId: null,
        });

        onWillStart(async () => {
            try {
                const isPPDD = (
                    user.isAdmin ||
                    user.isSystem ||
                    (await user.hasGroup("hr_employee_custom.group_career_path_officer")) ||
                    (await user.hasGroup("hr_employee_custom.group_career_path_admin")) ||
                    (await user.hasGroup("base.group_system"))
                );
                this.permissions.isPPDDorAdmin = Boolean(isPPDD);
            } catch (e) {
                console.error("Error checking PPDD/Admin permissions in CareerAspirationList:", e);
                this.permissions.isPPDDorAdmin = Boolean(user.isAdmin);
            }
        });

        if (this.env.searchModel) {
            useBus(this.env.searchModel, "update", () => {
                this._syncDateFilterWithSearchModel();
                this.render();
            });
        }
    }

    _syncDateFilterWithSearchModel() {
        if (!this.env.searchModel) return;
        const query = this.env.searchModel.query || [];
        const searchItems = this.env.searchModel.searchItems || {};
        const hasDateInQuery = query.some((elem) => {
            const item = searchItems[elem.searchItemId];
            return item && (item.name === "custom_date_range_filter" || item.isDateRangeFilter);
        });
        if (!hasDateInQuery && this.dateState.hasActiveDate) {
            this.dateState.hasActiveDate = false;
            this.dateState.preset = "all";
            this.dateState.dateFrom = "";
            this.dateState.dateTo = "";
            this.dateState.isCustom = false;
            this.dateState.activeFilterId = null;
        }
    }

    get statusFilterConfigs() {
        return STATUS_FILTERS;
    }

    _getStatusSearchItems() {
        const searchItems = Object.values(this.env.searchModel?.searchItems || {});
        const byName = new Map();
        for (const cfg of STATUS_FILTERS) {
            const match = searchItems.find(
                (item) => item.type === "filter" && item.name === cfg.name
            );
            if (match) {
                byName.set(cfg.name, match);
            }
        }
        return byName;
    }

    _getActiveStatusNames() {
        const query = this.env.searchModel?.query || [];
        const byName = this._getStatusSearchItems();
        const active = [];
        for (const [name, item] of byName.entries()) {
            if (query.some((elem) => elem.searchItemId === item.id)) {
                active.push(name);
            }
        }
        return active;
    }

    isAspirationFilterActive(filterName) {
        if (filterName === "all") {
            return this._getActiveStatusNames().length === 0;
        }
        return this._getActiveStatusNames().includes(filterName);
    }

    selectAspirationFilter(filterName) {
        const searchModel = this.env.searchModel;
        if (!searchModel) {
            return;
        }
        const byName = this._getStatusSearchItems();
        const activeNames = this._getActiveStatusNames();

        if (filterName === "all") {
            if (!activeNames.length) {
                return;
            }
            const lastItem = byName.get(activeNames.pop());
            for (const extraName of activeNames) {
                const extraItem = byName.get(extraName);
                searchModel.query = searchModel.query.filter(
                    (elem) => elem.searchItemId !== extraItem.id
                );
            }
            searchModel.toggleSearchItem(lastItem.id);
            return;
        }

        const targetItem = byName.get(filterName);
        if (!targetItem) {
            const cfg = STATUS_FILTERS.find((item) => item.name === filterName);
            if (cfg) {
                searchModel.createNewFilters([
                    { description: cfg.label, domain: cfg.domain, name: cfg.name },
                ]);
            }
            return;
        }

        // Clicking an already-selected single filter toggles back to All
        if (activeNames.length === 1 && activeNames[0] === filterName) {
            searchModel.toggleSearchItem(targetItem.id);
            return;
        }

        // Clear any active status filter so one toggleSearchItem notifies cleanly
        const clearIds = new Set(activeNames.map((n) => byName.get(n).id));
        if (clearIds.size) {
            searchModel.query = searchModel.query.filter(
                (elem) => !clearIds.has(elem.searchItemId)
            );
        }
        searchModel.toggleSearchItem(targetItem.id);
    }

    _getDateFieldLabel() {
        if (this.dateState.dateField === "create_date") {
            return "Created Date";
        }
        return "Submission Date";
    }

    onDateFieldChange(ev) {
        this.dateState.dateField = ev.target.value;
        if (this.dateState.hasActiveDate && (this.dateState.dateFrom || this.dateState.dateTo)) {
            const label = `${this._getDateFieldLabel()}: ${this.dateState.dateFrom || "..."} to ${this.dateState.dateTo || "..."}`;
            this.applyDateFilter(this.dateState.dateField, this.dateState.dateFrom, this.dateState.dateTo, label);
        }
    }

    onPresetDateChange(ev) {
        const val = ev.target.value;
        this.dateState.preset = val;
        if (val === "all") {
            this.removeActiveDateFilter(true);
        } else if (val === "custom") {
            this.dateState.isCustom = true;
        } else {
            this.dateState.isCustom = false;
            const range = getDateRangeForPreset(val);
            if (range) {
                this.dateState.dateFrom = range.from;
                this.dateState.dateTo = range.to;
                this.applyDateFilter(
                    this.dateState.dateField,
                    range.from,
                    range.to,
                    `${this._getDateFieldLabel()}: ${getPresetLabel(val)}`
                );
            }
        }
    }

    applyCustomDateFilter() {
        if (!this.dateState.dateFrom && !this.dateState.dateTo) {
            return;
        }
        const label = `${this._getDateFieldLabel()}: ${this.dateState.dateFrom || "..."} to ${this.dateState.dateTo || "..."}`;
        this.applyDateFilter(this.dateState.dateField, this.dateState.dateFrom, this.dateState.dateTo, label);
    }

    clearDateFilter() {
        this.removeActiveDateFilter(true);
    }

    applyDateFilter(fieldName, dateFrom, dateTo, label) {
        const searchModel = this.env.searchModel;
        if (!searchModel) return;

        this.removeActiveDateFilter(false);

        if (!dateFrom && !dateTo) {
            searchModel._notify();
            return;
        }

        const domain = [];
        const isDatetime = fieldName.includes("create_date") || fieldName.includes("write_date");
        if (dateFrom) {
            const valFrom = isDatetime ? `${dateFrom} 00:00:00` : dateFrom;
            domain.push([fieldName, ">=", valFrom]);
        }
        if (dateTo) {
            const valTo = isDatetime ? `${dateTo} 23:59:59` : dateTo;
            domain.push([fieldName, "<=", valTo]);
        }

        const desc = label || `${this._getDateFieldLabel()}: ${dateFrom || "..."} to ${dateTo || "..."}`;
        const preFilter = {
            description: desc,
            domain: domain,
            name: "custom_date_range_filter",
            isDateRangeFilter: true,
        };
        searchModel.createNewFilters([preFilter]);
        this.dateState.activeFilterId = preFilter.id;
        this.dateState.hasActiveDate = true;
    }

    removeActiveDateFilter(notify = true) {
        const searchModel = this.env.searchModel;
        if (!searchModel) return;

        const toRemoveIds = new Set();
        for (const [id, item] of Object.entries(searchModel.searchItems)) {
            if (item.name === "custom_date_range_filter" || item.isDateRangeFilter) {
                toRemoveIds.add(Number(id));
                delete searchModel.searchItems[id];
            }
        }
        if (toRemoveIds.size > 0) {
            searchModel.query = searchModel.query.filter(
                (elem) => !toRemoveIds.has(elem.searchItemId)
            );
        }
        this.dateState.preset = "all";
        this.dateState.dateFrom = "";
        this.dateState.dateTo = "";
        this.dateState.isCustom = false;
        this.dateState.activeFilterId = null;
        this.dateState.hasActiveDate = false;

        if (notify) {
            searchModel._notify();
        }
    }

    async onExportExcel() {
        try {
            const domain = this.model.root.domain || [];
            const includeSummary = this.isAspirationFilterActive("all");
            const action = await this.orm.call("hr.career.aspiration", "action_export_excel", [], {
                domain: domain,
                include_summary: includeSummary,
            });
            if (action) {
                await this.actionService.doAction(action);
            }
        } catch (err) {
            console.error("Failed to export Career Aspirations to Excel:", err);
        }
    }
}

export const careerAspirationListView = {
    ...listView,
    Controller: CareerAspirationListController,
};

registry.category("views").add("career_aspiration_list", careerAspirationListView);
