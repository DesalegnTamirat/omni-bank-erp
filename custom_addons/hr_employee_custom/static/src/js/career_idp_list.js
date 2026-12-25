/** @odoo-module **/

import { Component, onWillStart, useState } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { user } from "@web/core/user";
import { registry } from "@web/core/registry";
import { useBus, useService } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";
import { ListController } from "@web/views/list/list_controller";
import { Many2XAutocomplete } from "@web/views/fields/relational_utils";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
import { X2ManyField } from "@web/views/fields/x2many/x2many_field";
import { listView } from "@web/views/list/list_view";

const STATUS_FILTERS = [
    {
        name: "idp_draft",
        label: "Draft",
        domain: [["state", "=", "draft"]],
    },
    {
        name: "idp_submitted",
        label: "Submitted",
        domain: [["state", "=", "submitted"]],
    },
    {
        name: "idp_ppdd_review",
        label: "Pending Approval",
        domain: [["state", "=", "ppdd_review"]],
    },
    {
        name: "idp_active",
        label: "Active / In Progress",
        domain: [["state", "=", "active"]],
    },
    {
        name: "idp_extension",
        label: "Extension Requested",
        domain: [["state", "in", ["extension_requested", "extension_ppdd_review"]]],
    },
    {
        name: "idp_completed",
        label: "Completed",
        domain: [["state", "=", "completed"]],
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

export class CareerIdpListController extends ListController {
    static template = "hr_employee_custom.CareerIdpListView";

    setup() {
        super.setup();
        this.orm = useService("orm");
        this.actionService = useService("action");

        this.permissions = useState({
            isPPDDorAdmin: false,
        });

        this.dateState = useState({
            dateField: "target_completion_date",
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
                console.error("Error checking PPDD/Admin permissions in CareerIdpList:", e);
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

    isIdpFilterActive(filterName) {
        if (filterName === "all") {
            return this._getActiveStatusNames().length === 0;
        }
        return this._getActiveStatusNames().includes(filterName);
    }

    selectIdpFilter(filterName) {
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
        if (this.dateState.dateField === "target_completion_date") {
            return "Target Date";
        }
        if (this.dateState.dateField === "create_date") {
            return "Created Date";
        }
        return "Start Date";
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

    getVisibleFields() {
        const rootEl = this.rootRef?.el || document;
        const thElements = Array.from(rootEl.querySelectorAll(".o_list_table th[data-name]"));
        if (thElements.length > 0) {
            return thElements.map((th) => th.getAttribute("data-name")).filter(Boolean);
        }
        return null;
    }

    async onExportExcel() {
        try {
            const domain = this.model.root.domain || [];
            const visibleFields = this.getVisibleFields();
            const includeSummary = this.isIdpFilterActive("all");
            const action = await this.orm.call("hr.career.idp", "action_export_excel", [], {
                domain: domain,
                visible_fields: visibleFields,
                include_summary: includeSummary,
            });
            if (action) {
                await this.actionService.doAction(action);
            }
        } catch (err) {
            console.error("Failed to export IDPs to Excel:", err);
        }
    }

    async onViewEmployeesWithoutIdp() {
        try {
            const action = await this.orm.call("hr.career.idp", "action_open_employees_without_idp", []);
            if (action) {
                await this.actionService.doAction(action);
            }
        } catch (err) {
            console.error("Failed to open Employees Without IDP:", err);
        }
    }
}

export const careerIdpListView = {
    ...listView,
    Controller: CareerIdpListController,
};

registry.category("views").add("career_idp_list", careerIdpListView);

export class EmployeesWithoutIdpListController extends ListController {
    static template = "hr_employee_custom.EmployeesWithoutIdpListView";

    getVisibleFields() {
        const rootEl = this.rootRef?.el || document;
        const thElements = Array.from(rootEl.querySelectorAll(".o_list_table th[data-name]"));
        if (thElements.length > 0) {
            return thElements.map((th) => th.getAttribute("data-name")).filter(Boolean);
        }
        return null;
    }

    async onExportExcel() {
        try {
            const domain = this.model.root.domain || [];
            const visibleFields = this.getVisibleFields();
            const action = await this.orm.call("hr.employee", "action_export_employees_without_idp_excel", [], {
                domain: domain,
                visible_fields: visibleFields,
            });
            if (action) {
                await this.actionService.doAction(action);
            }
        } catch (err) {
            console.error("Failed to export Employees Without IDP to Excel:", err);
        }
    }

    async onBackToAllIdps() {
        return this.openIdpFilter("all");
    }

    async openIdpFilter(filterName) {
        try {
            const action = await this.orm.call("hr.career.idp", "action_open_all_idps_with_filter", [], {
                filter_name: filterName || "all",
            });
            if (action) {
                await this.actionService.doAction(action);
            }
        } catch (err) {
            console.error("Failed to navigate to IDP filter:", err);
            window.history.back();
        }
    }
}

export const employeesWithoutIdpListView = {
    ...listView,
    Controller: EmployeesWithoutIdpListController,
};

registry.category("views").add("career_employees_without_idp_list", employeesWithoutIdpListView);

// Inject "Other" inside the Resource / Support LMS dropdown right before "Search more..."
const _idpFieldsRegistry = registry.category("fields");
const _OTHER_PATCHED = Symbol("hrEmployeeCustomOtherDropdownPatched");
const _M2X_PATCHED = Symbol("hrEmployeeCustomM2XOtherBeforeSearchMore");

if (!Many2XAutocomplete[_M2X_PATCHED]) {
    Many2XAutocomplete[_M2X_PATCHED] = true;
    patch(Many2XAutocomplete.prototype, {
        get sources() {
            const regularOther = (this.props.otherSources || []).filter(
                (s) => !s._insertBeforeSearchMore
            );
            return [this.optionsSource, ...regularOther];
        },

        async suggest(request, lock) {
            const suggestions = await super.suggest(request, lock);
            const inlineOther = (this.props.otherSources || []).filter(
                (s) => s._insertBeforeSearchMore
            );
            if (inlineOther.length) {
                const extraOpts = inlineOther.flatMap((s) =>
                    typeof s.options === "function" ? s.options(request) : s.options || []
                );
                const searchMoreIdx = suggestions.findIndex(
                    (opt) => opt?.data?.slotName === "searchMoreItem"
                );
                if (searchMoreIdx !== -1) {
                    suggestions.splice(searchMoreIdx, 0, ...extraOpts);
                } else {
                    suggestions.push(...extraOpts);
                }
            }
            return suggestions;
        },
    });
}

const OTHER_SUPPORTED_TYPES = new Set([
    "training_program",
    "mentoring",
    "document_sop",
    "digital_library",
]);

function _applyOtherDropdownPatch() {
    const entry = _idpFieldsRegistry.get("idp_resource_selector", null);
    const Comp = entry?.component;
    if (!Comp || Comp[_OTHER_PATCHED]) {
        return Boolean(Comp && Comp[_OTHER_PATCHED]);
    }
    Comp[_OTHER_PATCHED] = true;

    patch(Comp.prototype, {
        get _isOtherSupported() {
            const record = this.props.record;
            return Boolean(
                OTHER_SUPPORTED_TYPES.has(record?.data?.activity_type) &&
                record?.fields &&
                "is_other_resource" in record.fields
            );
        },

        get activeRelationalConfig() {
            if (this._isOtherSupported && this.props.record?.data?.is_other_resource) {
                return null;
            }
            return super.activeRelationalConfig;
        },

        get many2OneProps() {
            const props = super.many2OneProps;
            const record = this.props.record;
            if (!this._isOtherSupported || this.props.readonly) {
                return props;
            }
            return {
                ...props,
                otherSources: [
                    {
                        _insertBeforeSearchMore: true,
                        options: (request) => [
                            {
                                cssClass: "o_m2o_dropdown_option",
                                data: { slotName: "otherResourceItem" },
                                label: _t("Other"),
                                onSelect: async () => {
                                    const updates = {
                                        is_other_resource: true,
                                        [this.props.name]: request || "",
                                    };
                                    for (const relField of [
                                        "lms_course_id",
                                        "mentoring_id",
                                        "kms_document_id",
                                        "digital_library_id",
                                    ]) {
                                        if (relField in (record.fields || {})) {
                                            updates[relField] = false;
                                        }
                                    }
                                    await record.update(updates);
                                },
                            },
                        ],
                    },
                ],
            };
        },

        get charFieldProps() {
            const base = super.charFieldProps;
            if (this._isOtherSupported) {
                return {
                    ...base,
                    placeholder: _t("Other..."),
                };
            }
            return base;
        },
    });
    return true;
}

if (!_applyOtherDropdownPatch()) {
    _idpFieldsRegistry.addEventListener("UPDATE", (ev) => {
        if (ev?.detail?.key === "idp_resource_selector") {
            _applyOtherDropdownPatch();
        }
    });
}

registry.category("services").add("hr_employee_custom.idp_other_dropdown_patch", {
    start() {
        _applyOtherDropdownPatch();
    },
});

// Hide "Add a line" and row delete (trash) icon on IDP Development Activities once past Draft,
// while keeping existing rows editable (for Award / Certificate selection and Supervisor Feedback).
const _IDP_LINES_LOCK_PATCHED = Symbol("hr_employee_custom_idp_lines_lock_patched");

function _isIdpLinesLocked(comp) {
    const rec = comp.props?.record;
    if (rec?.resModel !== "hr.career.idp" || comp.props?.name !== "line_ids") {
        return false;
    }
    const state = rec.data?.state;
    return Boolean(state && state !== "draft");
}

if (!X2ManyField.prototype[_IDP_LINES_LOCK_PATCHED]) {
    X2ManyField.prototype[_IDP_LINES_LOCK_PATCHED] = true;
    patch(X2ManyField.prototype, {
        get canCreate() {
            if (_isIdpLinesLocked(this)) {
                return false;
            }
            return super.canCreate;
        },

        get rendererProps() {
            const props = super.rendererProps;
            if (_isIdpLinesLocked(this) && props.activeActions) {
                const lockedActions = {
                    ...props.activeActions,
                    create: false,
                    delete: false,
                    onDelete: undefined,
                };
                if ("link" in lockedActions) {
                    lockedActions.link = false;
                }
                if ("unlink" in lockedActions) {
                    lockedActions.unlink = false;
                }
                props.activeActions = lockedActions;
                props.onAdd = () => {};
            }
            return props;
        },

        async onAdd(params) {
            if (_isIdpLinesLocked(this)) {
                return;
            }
            return super.onAdd(params);
        },
    });
}

// Inline view-only link widget for Certificate File column (preserves column header)
export class IdpCertificatePreviewField extends Component {
    static template = "hr_employee_custom.IdpCertificatePreviewField";
    static props = {
        ...standardFieldProps,
    };

    get awardId() {
        const val = this.props.record?.data?.award_id;
        if (!val) {
            return false;
        }
        if (typeof val === "number") {
            return val;
        }
        if (Array.isArray(val)) {
            return val[0] || false;
        }
        return val.id || false;
    }

    get filename() {
        return this.props.record?.data?.[this.props.name] || "Certificate.pdf";
    }

    get previewUrl() {
        const id = this.awardId;
        if (!id) {
            return "#";
        }
        return `/web/content/hr.awards/${id}/certificate_document?filename=${encodeURIComponent(this.filename)}&download=false#toolbar=0`;
    }
}

registry.category("fields").add("idp_certificate_preview", {
    component: IdpCertificatePreviewField,
    displayName: _t("IDP Certificate Preview"),
    supportedTypes: ["char"],
});
