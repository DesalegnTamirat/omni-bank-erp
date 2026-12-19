/** @odoo-module **/

import { _t } from "@web/core/l10n/translation";
import { useService } from "@web/core/utils/hooks";
import { onPatched, useExternalListener } from "@odoo/owl";
import { patch } from "@web/core/utils/patch";
import { ListRenderer } from "@web/views/list/list_renderer";

const MONTH_FIELD_RE = /^(hc_)?m(0[1-9]|1[0-2])$/;
const MONTH_NUMS = Array.from({ length: 12 }, (_, idx) => String(idx + 1).padStart(2, "0"));

function parseMonthField(name) {
    const match = MONTH_FIELD_RE.exec(name || "");
    return match
        ? { family: match[1] ? "hc_m" : "m", month: Number(match[2]) }
        : null;
}

function getMonthFieldsForRecord(record, family = null) {
    const data = record?.data || {};
    const resolvedFamily = family || (
        MONTH_NUMS.some((n) => `hc_m${n}` in data) && data.line_type === "manpower" ? "hc_m" : "m"
    );
    const prefix = resolvedFamily === "hc_m" ? "hc_m" : "m";
    return {
        family: resolvedFamily,
        fields: MONTH_NUMS.map((n) => `${prefix}${n}`).filter((f) => f in data),
    };
}

function parseTabularNumbers(text) {
    if (!text || (!text.includes("\t") && !text.includes("\n") && !text.includes("\r"))) {
        return null;
    }
    const line = text.trim().split(/\r?\n/)[0] || "";
    const parts = line.split("\t").map((p) => p.trim()).filter((p) => p !== "");
    if (parts.length < 2) {
        return null;
    }
    const nums = [];
    for (const part of parts) {
        const cleaned = part.replace(/,/g, "").replace(/\s+/g, "");
        if (!/^[-+]?\d*\.?\d+$/.test(cleaned)) {
            return null;
        }
        nums.push(Number(cleaned));
    }
    // Strip interleaved QI/QII/QIII/QIV columns if user copied 16-column row [3m + Q] x 4
    if (nums.length === 16) {
        const isInterleavedQuarterly = [0, 4, 8, 12].every((idx) => {
            const sum = nums[idx] + nums[idx + 1] + nums[idx + 2];
            return Math.abs(sum - nums[idx + 3]) < 0.05;
        });
        if (isInterleavedQuarterly) {
            return [
                ...nums.slice(0, 3),
                ...nums.slice(4, 7),
                ...nums.slice(8, 11),
                ...nums.slice(12, 15),
            ];
        }
    }
    return nums;
}

function isCopyShortcut(ev, key) {
    return (ev.ctrlKey || ev.metaKey) && ev.key.toLowerCase() === key;
}

patch(ListRenderer.prototype, {
    setup() {
        super.setup(...arguments);
        this.pbmsMonthCopyNotification = useService("notification");
        this.pbmsMonthCopySource = null;
        this.pbmsMonthCopyRange = null;
        this.pbmsMonthRowClipboard = null;

        useExternalListener(document, "click", (ev) => this._pbmsTrackMonthRange(ev), { capture: true });
        useExternalListener(document, "paste", (ev) => this._pbmsHandleTabularPaste(ev), { capture: true });
        onPatched(() => this._pbmsPaintMonthRange());
    },

    onCellKeydown(ev, group = null, record = null) {
        if (this._pbmsHandleMonthCopyKey(ev, record)) {
            return;
        }
        return super.onCellKeydown(...arguments);
    },

    onClickCapture(record, ev) {
        if (ev.target.closest?.(".o_pbms_month_action_button")) {
            return;
        }
        return super.onClickCapture(...arguments);
    },

    _pbmsIsSupportedList() {
        return (this.props.list?.resModel || "").startsWith("pbms.");
    },

    _pbmsGetMonthCell(target) {
        if (!this._pbmsIsSupportedList()) {
            return null;
        }
        const cell = target?.closest?.("td[name]");
        const row = cell?.closest("tr.o_data_row");
        const field = cell?.getAttribute("name");
        const month = parseMonthField(field);
        return cell && row && month
            ? { cell, row, id: row.dataset.id, field, ...month }
            : null;
    },

    _pbmsIsRowMonthEditable(record) {
        if (!record) {
            return false;
        }
        const data = record.data || {};
        if ("plan_can_edit_content" in data && !data.plan_can_edit_content) {
            return false;
        }
        if ("can_edit_content" in data && !data.can_edit_content) {
            return false;
        }
        const activeActions = this.props.list?.model?.config?.activeActions || this.props.activeActions;
        if (activeActions && activeActions.edit === false) {
            return false;
        }
        return true;
    },

    _pbmsHandleTabularPaste(ev) {
        if (!this._pbmsIsSupportedList() || !this.rootRef.el?.contains(ev.target)) {
            return;
        }
        const cell = this._pbmsGetMonthCell(ev.target);
        if (!cell) {
            return;
        }
        const record = (this.props.list?.records || []).find((r) => String(r.id) === String(cell.id));
        if (!record || !this._pbmsIsRowMonthEditable(record)) {
            return;
        }
        const text = (ev.clipboardData || window.clipboardData)?.getData("text");
        const nums = parseTabularNumbers(text);
        if (!nums) {
            return;
        }
        const prefix = cell.family === "hc_m" ? "hc_m" : "m";
        const values = {};
        for (let idx = 0; idx < nums.length; idx++) {
            const mNum = cell.month + idx;
            if (mNum > 12) {
                break;
            }
            const field = `${prefix}${String(mNum).padStart(2, "0")}`;
            if (!(field in (record.data || {}))) {
                continue;
            }
            const targetCell = cell.row.querySelector(`td[name="${field}"]`);
            const input = targetCell?.querySelector("input, textarea");
            if (input && (input.disabled || input.readOnly)) {
                continue;
            }
            values[field] = nums[idx];
        }
        if (!Object.keys(values).length) {
            return;
        }
        ev.preventDefault();
        ev.stopPropagation();
        this._pbmsUpdateMonthValues(record, values);
    },

    _pbmsHandleMonthCopyKey(ev, record) {
        if (!this._pbmsIsSupportedList()) {
            return false;
        }
        const cell = this._pbmsGetMonthCell(ev.target);
        if (!cell || !record || String(record.id) !== String(cell.id)) {
            return false;
        }

        if (isCopyShortcut(ev, "c")) {
            this._pbmsSetMonthClipboard(cell, record);
            return false; // Preserve normal clipboard copy behavior.
        }

        if (!isCopyShortcut(ev, "v")) {
            return false;
        }

        // If row clipboard was copied via row Copy button, Ctrl+V on any month cell pastes all 12 months
        if (this.pbmsMonthRowClipboard && !this.pbmsMonthCopySource) {
            if (!this._pbmsIsRowMonthEditable(record)) {
                return false;
            }
            const values = this._pbmsBuildRowPasteValues(record, cell.row);
            if (!values || !Object.keys(values).length) {
                return false;
            }
            ev.preventDefault();
            ev.stopPropagation();
            this._pbmsUpdateMonthValues(record, values);
            return true;
        }

        if (!this.pbmsMonthCopySource) {
            return false;
        }
        const source = this.pbmsMonthCopySource;
        if (source.family !== cell.family || !this._pbmsIsRowMonthEditable(record)) {
            return false;
        }

        const range = this.pbmsMonthCopyRange;
        const fields = range && String(range.id) === String(cell.id)
            ? range.fields
            : [cell.field];
        const values = {};
        const isSameRow = String(source.id) === String(cell.id);
        for (const field of fields) {
            if (isSameRow && field === source.field) {
                continue;
            }
            const targetCell = cell.row.querySelector(`td[name="${field}"]`);
            const input = targetCell?.querySelector("input, textarea");
            if (!input || input.disabled || input.readOnly) {
                this.pbmsMonthCopyNotification.add(
                    _t("Select an editable monthly row before pasting figures."),
                    { type: "warning" }
                );
                return false;
            }
            values[field] = source.value;
        }
        if (!Object.keys(values).length) {
            return false;
        }

        ev.preventDefault();
        ev.stopPropagation();
        this._pbmsUpdateMonthValues(record, values);
        return true;
    },

    _pbmsTrackMonthRange(ev) {
        if (!this.rootRef.el?.contains(ev.target)) {
            return;
        }
        if (ev.target.closest?.(".o_pbms_month_action_button")) {
            return;
        }
        const cell = this._pbmsGetMonthCell(ev.target);
        if (cell && !ev.shiftKey) {
            this.pbmsMonthLastFocusedCell = cell;
        }
        if (!cell || !ev.shiftKey || !this.pbmsMonthCopySource) {
            if (!ev.shiftKey) {
                this.pbmsMonthCopyRange = null;
                this._pbmsPaintMonthRange();
            }
            return;
        }
        const source = this.pbmsMonthCopySource;
        if (source.family !== cell.family) {
            return;
        }
        const first = String(source.id) === String(cell.id) ? Math.min(source.month, cell.month) : 1;
        const last = String(source.id) === String(cell.id) ? Math.max(source.month, cell.month) : cell.month;
        const prefix = source.family === "hc_m" ? "hc_m" : "m";
        this.pbmsMonthCopyRange = {
            id: cell.id,
            fields: Array.from({ length: last - first + 1 }, (_, index) =>
                `${prefix}${String(first + index).padStart(2, "0")}`
            ),
        };
        this._pbmsPaintMonthRange();
    },

    _pbmsSetMonthClipboard(cell, record) {
        const value = record?.data?.[cell.field];
        if (value === undefined || value === null || value === "") {
            this.pbmsMonthCopyNotification.add(_t("The selected month has no value to copy."), { type: "warning" });
            return false;
        }
        this.pbmsMonthCopySource = {
            id: cell.id,
            field: cell.field,
            family: cell.family,
            month: cell.month,
            value,
            record,
        };
        this.pbmsMonthRowClipboard = null;
        this.pbmsMonthCopyRange = null;
        this.pbmsMonthCopyNotification.add(
            _t("Monthly figure copied. Shift-click the last month in the range, then click Paste or press Ctrl/Cmd+V."),
            { type: "info" }
        );
        return true;
    },

    pbmsCanCopyMonthRow(record) {
        return this._pbmsIsSupportedList() && Object.keys(record?.data || {}).some(parseMonthField);
    },

    pbmsCopyLastFocusedMonth(record) {
        const { family, fields } = getMonthFieldsForRecord(record);
        const values = {};
        for (const field of fields) {
            const raw = record?.data?.[field];
            values[field] = (raw === undefined || raw === null || raw === "") ? 0 : raw;
        }
        if (!Object.keys(values).length) {
            this.pbmsMonthCopyNotification.add(_t("This row has no monthly figures to copy."), { type: "warning" });
            return;
        }
        this.pbmsMonthRowClipboard = { family, values };
        this.pbmsMonthCopySource = null;
        this.pbmsMonthCopyRange = null;
        if (navigator.clipboard?.writeText) {
            const tsv = fields.map((f) => values[f]).join("\t");
            navigator.clipboard.writeText(tsv).catch(() => {});
        }
        this.pbmsMonthCopyNotification.add(
            _t("All 12 monthly figures copied from this row. Click Paste on another editable row."),
            { type: "info" }
        );
    },

    _pbmsBuildRowPasteValues(record, row) {
        const clip = this.pbmsMonthRowClipboard;
        if (!clip || !clip.values) {
            return null;
        }
        const { fields } = getMonthFieldsForRecord(record, clip.family);
        const values = {};
        for (const field of fields) {
            if (!(field in clip.values)) {
                continue;
            }
            const td = row?.querySelector(`td[name="${field}"]`);
            const input = td?.querySelector("input, textarea");
            if (input && (input.disabled || input.readOnly)) {
                continue;
            }
            values[field] = clip.values[field];
        }
        return values;
    },

    async pbmsPasteMonthRange(record) {
        if (this.pbmsMonthRowClipboard) {
            if (!this._pbmsIsRowMonthEditable(record)) {
                this.pbmsMonthCopyNotification.add(
                    _t("This row is read-only at the current stage and cannot be edited."),
                    { type: "warning" }
                );
                return;
            }
            if (this.props.list?.editedRecord?.id !== record.id && this.props.list?.enterEditMode) {
                try {
                    await this.props.list.enterEditMode(record);
                } catch {
                    // Continue directly with record.update if list handles direct update
                }
            }
            const row = this.rootRef.el?.querySelector(`tr.o_data_row[data-id="${record.id}"]`);
            const values = this._pbmsBuildRowPasteValues(record, row);
            if (!values || !Object.keys(values).length) {
                this.pbmsMonthCopyNotification.add(
                    _t("No editable monthly fields were found in this row."),
                    { type: "warning" }
                );
                return;
            }
            this._pbmsUpdateMonthValues(record, values);
            return;
        }
        const source = this.pbmsMonthCopySource;
        const range = this.pbmsMonthCopyRange;
        if (!source || !this._pbmsIsRowMonthEditable(record)) {
            this.pbmsMonthCopyNotification.add(_t("Copy a month value or row first."), { type: "warning" });
            return;
        }
        if (!range || String(range.id) !== String(record.id)) {
            this.pbmsMonthCopyNotification.add(_t("Shift-click the last month in the range first."), { type: "warning" });
            return;
        }
        const row = this.rootRef.el?.querySelector(`tr.o_data_row[data-id="${record.id}"]`);
        const values = {};
        const isSameRow = String(source.id) === String(record.id);
        for (const field of range.fields) {
            if (isSameRow && field === source.field) {
                continue;
            }
            const input = row?.querySelector(`td[name="${field}"] input, td[name="${field}"] textarea`);
            if (input && (input.disabled || input.readOnly)) {
                this.pbmsMonthCopyNotification.add(
                    _t("Select an editable monthly row before pasting figures."),
                    { type: "warning" }
                );
                return;
            }
            values[field] = source.value;
        }
        if (!Object.keys(values).length) {
            return;
        }
        this._pbmsUpdateMonthValues(record, values);
    },

    _pbmsUpdateMonthValues(record, values) {
        if (!Object.keys(values).length) {
            this.pbmsMonthCopyNotification.add(_t("No editable monthly fields were found in this row."), { type: "warning" });
            return;
        }
        Promise.resolve(record.update(values)).then(() => {
            this.pbmsMonthCopyNotification.add(
                _t("Monthly figures pasted. You can still edit each month individually."),
                { type: "success" }
            );
        }).catch((error) => {
            this.pbmsMonthCopyNotification.add(error.message || _t("Could not paste the monthly figures."), {
                type: "danger",
            });
        });
    },

    _pbmsPaintMonthRange() {
        const root = this.rootRef.el;
        if (!root) {
            return;
        }
        root.querySelectorAll("td.o_pbms_month_copy_range").forEach((cell) =>
            cell.classList.remove("o_pbms_month_copy_range")
        );
        const range = this.pbmsMonthCopyRange;
        if (!range) {
            return;
        }
        for (const row of root.querySelectorAll("tr.o_data_row")) {
            if (String(row.dataset.id) !== String(range.id)) {
                continue;
            }
            for (const field of range.fields) {
                row.querySelector(`td[name="${field}"]`)?.classList.add("o_pbms_month_copy_range");
            }
        }
    },
});
