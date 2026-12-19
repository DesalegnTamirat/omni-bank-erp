/** @odoo-module **/

import { onMounted, onPatched } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { X2ManyField, x2ManyField } from "@web/views/fields/x2many/x2many_field";

export class AutoSaveX2ManyField extends X2ManyField {
    setup() {
        super.setup();
        this._autoSaving = false;
        const syncIfUnsaved = async () => {
            if (this._autoSaving || !this.props.record) {
                return;
            }
            if (!this.props.record.data?.critical_position_id) {
                return;
            }
            const hasNewLines = (this.list?.records || []).some((r) => r.isNew);
            if (hasNewLines) {
                this._autoSaving = true;
                try {
                    await this.props.record.save({ reload: true });
                } finally {
                    this._autoSaving = false;
                }
            }
        };
        onMounted(syncIfUnsaved);
        onPatched(syncIfUnsaved);
    }
}

export const autoSaveX2ManyField = {
    ...x2ManyField,
    component: AutoSaveX2ManyField,
};

registry.category("fields").add("auto_save_x2many", autoSaveX2ManyField);
