/** @odoo-module **/

import { onMounted, onPatched } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { X2ManyField, x2ManyField } from "@web/views/fields/x2many/x2many_field";

export class AutosaveX2ManyField extends X2ManyField {
    setup() {
        super.setup();
        this._kmsAutoSaving = false;
        onMounted(() => this._hookListAutosave());
        onPatched(() => this._hookListAutosave());
    }

    _hookListAutosave() {
        const list = this.list;
        if (!list || list._kmsAutosaveHooked) {
            return;
        }
        list._kmsAutosaveHooked = true;
        const origLeaveEditMode = list.leaveEditMode.bind(list);
        list.leaveEditMode = async (params = {}) => {
            const hadEdited = Boolean(list.editedRecord);
            const left = await origLeaveEditMode(params);
            if (
                left &&
                hadEdited &&
                !params.discard &&
                !this.props.readonly &&
                this.props.record.dirty &&
                !this._kmsAutoSaving
            ) {
                const parentRecord = this.props.record;
                const isValid =
                    typeof parentRecord.checkValidity === "function"
                        ? parentRecord.checkValidity({ silent: true })
                        : typeof parentRecord._checkValidity === "function"
                        ? parentRecord._checkValidity({ silent: true, displayNotification: false })
                        : true;
                if (isValid) {
                    this._kmsAutoSaving = true;
                    try {
                        await parentRecord.save();
                    } finally {
                        this._kmsAutoSaving = false;
                    }
                }
            }
            return left;
        };
    }
}

export const autosaveX2ManyField = {
    ...x2ManyField,
    component: AutosaveX2ManyField,
};

registry.category("fields").add("autosave_one2many", autosaveX2ManyField);
