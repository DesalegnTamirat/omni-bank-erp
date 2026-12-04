/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { ListRenderer } from "@web/views/list/list_renderer";
import { FormController } from "@web/views/form/form_controller";
import { x2ManyCommands } from "@web/core/orm_service";
import { onMounted, onPatched } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";

const AUTOMATCH_WIZARD_MODELS = [
    "succession.candidate.nomination.wizard",
    "succession.auto.match.wizard",
];

/**
 * Batch-updates `colName` across all cached and uncached lines of a StaticList
 * inside a single mutex pass with zero per-row server onchange round-trips.
 */
async function applyBatchSelection(list, newValue, colName = "is_selected") {
    if (!list) {
        return;
    }
    const targetVal = Boolean(newValue);
    // leaveEditMode acquires list.model.mutex internally, so call it BEFORE runInMutex to avoid deadlock
    if (list.editedRecord && typeof list.leaveEditMode === "function") {
        await list.leaveEditMode({ canAbandon: true });
    }
    const runInMutex = list.model?.mutex
        ? (fn) => list.model.mutex.exec(fn)
        : (fn) => fn();

    await runInMutex(async () => {

        const currentIds = list._currentIds || list.currentIds || [];
        const currentSet = currentIds.length ? new Set(currentIds) : null;
        const cachedMap = list._cache || {};
        const cachedRecords = Object.keys(cachedMap).length
            ? Object.values(cachedMap).filter(
                  (r) => r && (!currentSet || currentSet.has(r.resId || r._virtualId))
              )
            : list.records || [];

        const toUpdate = cachedRecords.filter((r) => Boolean(r.data[colName]) !== targetVal);
        if (toUpdate.length) {
            await Promise.all(
                toUpdate.map((record) => {
                    if (typeof record._update === "function") {
                        return record._update(
                            { [colName]: targetVal },
                            { withoutOnchange: true, withoutParentUpdate: true }
                        );
                    }
                    record.data[colName] = targetVal;
                    if (record._changes) {
                        record._changes[colName] = targetVal;
                    }
                    record.dirty = true;
                    return Promise.resolve();
                })
            );
        }

        // Propagate selection to uncached pages (e.g. rows 41-150) without loading them
        if (currentIds.length && typeof list._applyCommands === "function") {
            const uncachedCommands = [];
            for (const id of currentIds) {
                if (!cachedMap[id]) {
                    if (list._unknownRecordCommands?.[id]) {
                        list._unknownRecordCommands[id] = list._unknownRecordCommands[id].filter(
                            (cmd) =>
                                !(
                                    cmd[0] === x2ManyCommands.UPDATE &&
                                    cmd[2] &&
                                    Object.keys(cmd[2]).length === 1 &&
                                    colName in cmd[2]
                                )
                        );
                        if (!list._unknownRecordCommands[id].length) {
                            delete list._unknownRecordCommands[id];
                        }
                    }
                    uncachedCommands.push([x2ManyCommands.UPDATE, id, { [colName]: targetVal }]);
                }
            }
            if (uncachedCommands.length) {
                list._applyCommands(uncachedCommands);
            }
        }

        if (typeof list._onUpdate === "function") {
            await list._onUpdate({ withoutOnchange: true });
        }
    });
}

patch(FormController.prototype, {
    async beforeExecuteActionButton(clickParams) {
        const resModel = this.model?.root?.resModel;
        if (
            AUTOMATCH_WIZARD_MODELS.includes(resModel) &&
            (clickParams?.name === "action_select_all" || clickParams?.name === "action_deselect_all")
        ) {
            const listField =
                resModel === "succession.auto.match.wizard" ? "match_line_ids" : "line_ids";
            const list = this.model.root.data?.[listField];
            if (list) {
                await applyBatchSelection(
                    list,
                    clickParams.name === "action_select_all",
                    "is_selected"
                );
                return false;
            }
        }
        return super.beforeExecuteActionButton(...arguments);
    },
});

patch(ListRenderer.prototype, {
    setup() {
        super.setup(...arguments);

        try {
            this.orm = useService("orm");
        } catch (_) {
            this.orm = this.env.services?.orm;
        }
        try {
            this.actionService = useService("action");
        } catch (_) {
            this.actionService = this.env.services?.action;
        }

        const updateSelectAllHeader = () => {
            const table = this.tableRef?.el;
            if (!table) {
                return;
            }

            // Only run if this table has an is_selected column
            const th = table.querySelector('th[data-name="is_selected"]');
            if (!th) {
                return;
            }

            const records = this.props.list?.records || [];

            // Keep DOM .checked properties synced with record.data.is_selected across renders/pages
            for (const rec of records) {
                const row = table.querySelector(`tr[data-id="${rec.id}"]`);
                const input = row?.querySelector(
                    '.o_automatch_row_checkbox_cell input[type="checkbox"], td[data-name="is_selected"] input[type="checkbox"]'
                );
                if (input) {
                    input.checked = Boolean(rec.data.is_selected);
                }
            }

            const box = th.querySelector("input[type='checkbox']");
            if (!box) {
                return;
            }

            const isAll = records.length > 0 && records.every((r) => Boolean(r.data.is_selected));
            const isAny = records.some((r) => Boolean(r.data.is_selected));

            box.checked = isAll;
            box.indeterminate = !isAll && isAny;
        };

        this.updateSelectAllHeader = updateSelectAllHeader;

        const removeTopScrollbar = () => {
            const table = this.tableRef?.el;
            if (!table) {
                return;
            }
            const renderer = table.parentElement;
            const container = renderer?.parentElement;
            if (container) {
                container.querySelectorAll(".o_automatch_top_scrollbar").forEach((el) => el.remove());
            }
        };

        onMounted(() => {
            removeTopScrollbar();
            updateSelectAllHeader();
        });
        onPatched(() => {
            removeTopScrollbar();
            updateSelectAllHeader();
        });
    },

    isAutoMatchAllSelected(column) {
        if (!this.props.list || !this.props.list.records) {
            return false;
        }
        const colName = column?.name || "is_selected";
        const records = this.props.list.records;
        return records.length > 0 && records.every((r) => Boolean(r.data[colName]));
    },

    async toggleAutoMatchRecord(record, column, ev) {
        if (!record) {
            return;
        }
        if (ev) {
            ev.stopPropagation();
        }
        const colName = column?.name || "is_selected";
        const currentValue = Boolean(record.data[colName]);
        const newValue = !currentValue;

        const table = this.tableRef?.el;
        if (table) {
            const row = table.querySelector(`tr[data-id="${record.id}"]`);
            if (row) {
                row.querySelectorAll('input[type="checkbox"]').forEach((input) => {
                    input.checked = newValue;
                });
            }
        } else if (ev?.target) {
            const input =
                ev.target.tagName === "INPUT" ? ev.target : ev.target.querySelector("input");
            if (input) {
                input.checked = newValue;
            }
        }

        try {
            const list = this.props.list;
            if (list?.editedRecord && typeof list.leaveEditMode === "function") {
                await list.leaveEditMode({ canAbandon: true });
            }
            const runInMutex = record.model?.mutex
                ? (fn) => record.model.mutex.exec(fn)
                : (fn) => fn();
            await runInMutex(async () => {
                if (typeof record._update === "function") {
                    await record._update(
                        { [colName]: newValue },
                        { withoutOnchange: true, withoutParentUpdate: true }
                    );
                } else {
                    await record.update({ [colName]: newValue });
                }
                if (typeof list?._onUpdate === "function") {
                    await list._onUpdate({ withoutOnchange: true });
                }
            });
        } catch (e) {
            console.warn("record.update note:", e);
            record.data[colName] = newValue;
            if (record._changes) {
                record._changes[colName] = newValue;
            }
            record.dirty = true;
        }

        if (typeof this.updateSelectAllHeader === "function") {
            this.updateSelectAllHeader();
        }
    },

    async onClickSortColumn(column) {
        if (column && column.name === "is_selected") {
            await this.toggleAutoMatchSelectAll(column);
            return;
        }
        return super.onClickSortColumn(...arguments);
    },

    async onCellClicked(record, column, ev, newWindow) {
        if (column && column.name === "is_selected") {
            await this.toggleAutoMatchRecord(record, column, ev);
            return;
        }
        return super.onCellClicked(...arguments);
    },

    async toggleAutoMatchSelectAll(column, ev) {
        if (ev) {
            ev.stopPropagation();
        }
        if (!this.props.list || !this.props.list.records) {
            return;
        }
        const colName = column?.name || "is_selected";
        const records = this.props.list.records;
        if (!records.length) {
            return;
        }
        const isAll = records.every((r) => Boolean(r.data[colName]));
        const newValue = !isAll;

        const table = this.tableRef?.el;
        const headerBox = table?.querySelector('th[data-name="is_selected"] input[type="checkbox"]');
        if (headerBox) {
            headerBox.checked = newValue;
            headerBox.indeterminate = false;
        } else if (ev?.target && ev.target.tagName === "INPUT") {
            ev.target.checked = newValue;
            ev.target.indeterminate = false;
        }
        if (table) {
            const rowCheckboxes = table.querySelectorAll(
                '.o_automatch_row_checkbox_cell input[type="checkbox"], tbody td[data-name="is_selected"] input[type="checkbox"]'
            );
            for (const cb of rowCheckboxes) {
                cb.checked = newValue;
            }
        }

        try {
            await applyBatchSelection(this.props.list, newValue, colName);
        } finally {
            if (typeof this.updateSelectAllHeader === "function") {
                this.updateSelectAllHeader();
            }
        }
    },
});
