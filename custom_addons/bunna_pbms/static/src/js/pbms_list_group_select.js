/** @odoo-module **/
/**
 * PBMS List Group Select — cascade select-all and group checkboxes to all child rows.
 *
 * Works together with pbms_list_group_select.xml which injects a checkbox
 * element into each group header row.
 *
 * Behaviour:
 *  • Click table header checkbox → Selects / deselects ALL records across ALL groups (domain-wide)
 *  • Click group header checkbox → Selects / deselects ALL child records in that group
 *  • When all selected           → All checkboxes show checked (✓)
 *  • When partially selected     → Group checkboxes show indeterminate (–)
 */

import { patch } from "@web/core/utils/patch";
import { ListRenderer } from "@web/views/list/list_renderer";
import { useEffect } from "@odoo/owl";

/**
 * Recursively find a group by its ID across top-level and nested groups.
 */
function findGroupById(groups, groupId) {
    if (!groups || !groups.length) return null;
    for (const g of groups) {
        if (String(g.id) === String(groupId)) return g;
        if (g.list?.groups?.length) {
            const found = findGroupById(g.list.groups, groupId);
            if (found) return found;
        }
    }
    return null;
}

/**
 * Recursively collect all leaf records within a group (including all nested subgroups).
 */
function getAllRecordsInGroup(group) {
    if (!group || !group.list) return [];
    if (group.list.groups && group.list.groups.length) {
        let all = [];
        for (const sub of group.list.groups) {
            all = all.concat(getAllRecordsInGroup(sub));
        }
        return all;
    }
    if (group.list.records && group.list.records.length) {
        return group.list.records;
    }
    return [];
}

patch(ListRenderer.prototype, {

    setup() {
        super.setup(...arguments);

        // After every render, update checked & indeterminate states on group checkboxes
        useEffect(() => {
            this._syncGroupCheckboxes();
        });
    },

    /**
     * Recursively collect all loaded records across the entire list (all groups and subgroups).
     */
    _getAllLoadedRecords(list) {
        if (!list) return [];
        if (!list.isGrouped) {
            return list.records || [];
        }
        let records = [];
        const traverseGroups = (groups) => {
            if (!groups || !groups.length) return;
            for (const g of groups) {
                if (g.list?.records?.length) {
                    records = records.concat(g.list.records);
                }
                if (g.list?.groups?.length) {
                    traverseGroups(g.list.groups);
                }
            }
        };
        traverseGroups(list.groups || []);
        return records;
    },

    /**
     * Overridden toggleSelection for the table header select-all checkbox.
     * Ensures clicking the header checkbox selects ALL records across ALL groups,
     * setting isDomainSelected = true so bulk operations (e.g. Bulk Approve)
     * apply to the entire plan line set.
     */
    async toggleSelection() {
        const resModel = this.props.list?.resModel;
        if (!resModel || !resModel.startsWith("pbms.")) {
            return super.toggleSelection(...arguments);
        }
        if (!this.canSelectRecord) {
            return;
        }

        const list = this.props.list;
        const allLoaded = this._getAllLoadedRecords(list);
        const isAllSelected = Boolean(
            list.isDomainSelected ||
            (allLoaded.length > 0 && allLoaded.every((r) => r.selected))
        );

        if (isAllSelected) {
            // Deselect all
            if (list.selectDomain) {
                await list.selectDomain(false);
            }
            for (const rec of allLoaded) {
                if (rec.selected) {
                    rec.toggleSelection(false);
                }
            }
            if (list.selection && list.selection.length) {
                for (const rec of [...list.selection]) {
                    rec.toggleSelection(false);
                }
            }
        } else {
            // Select all records across all groups and domain
            if (list.selectDomain) {
                await list.selectDomain(true);
            }
            for (const rec of allLoaded) {
                if (!rec.selected) {
                    rec.toggleSelection(true);
                }
            }
        }
        this._syncGroupCheckboxes();
    },

    /**
     * Sync checked / indeterminate state for all group-header checkboxes.
     * Called after every render cycle.
     */
    _syncGroupCheckboxes() {
        if (!this.rootRef || !this.rootRef.el) {
            return;
        }
        const resModel = this.props.list?.resModel;
        if (!resModel || !resModel.startsWith("pbms.")) {
            return;
        }
        const isDomainSelected = Boolean(this.props.list?.isDomainSelected);
        const checkboxes = this.rootRef.el.querySelectorAll(
            "tr.o_group_header .o_pbms_group_checkbox"
        );
        checkboxes.forEach((cb) => {
            const tr = cb.closest("tr.o_group_header");
            const groupId = (tr && tr.dataset.groupId) || cb.dataset.groupId;
            if (!groupId) return;

            if (isDomainSelected) {
                cb.checked = true;
                cb.indeterminate = false;
                return;
            }

            const group = findGroupById(this.props.list.groups || [], groupId);
            if (!group) return;

            const records = getAllRecordsInGroup(group);
            if (!records.length) {
                cb.checked = false;
                cb.indeterminate = false;
                return;
            }
            const selectedCount = records.filter((r) => r.selected).length;
            if (selectedCount === 0) {
                cb.checked = false;
                cb.indeterminate = false;
            } else if (selectedCount === records.length) {
                cb.checked = true;
                cb.indeterminate = false;
            } else {
                cb.checked = false;
                cb.indeterminate = true;
            }
        });
    },

    /**
     * Called when the user clicks the checkbox on a group header row.
     * Selects or deselects every child record in that group (including nested subgroups).
     *
     * @param {MouseEvent} ev
     * @param {Group}      group
     */
    async onGroupCheckboxChange(ev, group) {
        ev.stopPropagation();
        if (!this.canSelectRecord) {
            return;
        }
        // If domain was selected, deselect domain first so we toggle only this group
        if (this.props.list?.isDomainSelected && this.props.list.selectDomain) {
            await this.props.list.selectDomain(false);
        }
        const records = getAllRecordsInGroup(group);
        if (!records.length) {
            return;
        }
        // If all are selected → deselect all; otherwise → select all
        const allSelected = records.every((rec) => rec.selected);
        const targetState = !allSelected;
        for (const record of records) {
            if (record.selected !== targetState) {
                record.toggleSelection(targetState);
            }
        }
        this._syncGroupCheckboxes();
    },

    /**
     * True when every record in the group (and all nested subgroups) is selected.
     * Used in the template for the initial `checked` attribute.
     */
    isGroupFullySelected(group) {
        if (this.props.list?.isDomainSelected) {
            return true;
        }
        const records = getAllRecordsInGroup(group);
        if (!records.length) {
            return false;
        }
        return records.every((rec) => rec.selected);
    },

    /**
     * True when some (but not all) records in the group (and all nested subgroups) are selected.
     * Used in the template for the initial `data-indeterminate` attribute
     * (actual `indeterminate` JS property is set in _syncGroupCheckboxes).
     */
    isGroupPartiallySelected(group) {
        if (this.props.list?.isDomainSelected) {
            return false;
        }
        const records = getAllRecordsInGroup(group);
        if (!records.length) {
            return false;
        }
        const selectedCount = records.filter((rec) => rec.selected).length;
        return selectedCount > 0 && selectedCount < records.length;
    },
});
