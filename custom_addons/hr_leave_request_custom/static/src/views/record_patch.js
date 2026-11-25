/** @odoo-module **/
/**
 * record_patch.js
 *
 * Patches Record._displayInvalidFieldNotification so the "Missing required
 * fields" toast names every missing field explicitly instead of showing a
 * generic message.
 *
 * Example output:
 *   "Missing required fields: Leave Reason, Start Date"
 */

import { patch } from "@web/core/utils/patch";
import { Record } from "@web/model/relational_model/record";
import { _t } from "@web/core/l10n/translation";

patch(Record.prototype, {
    _displayInvalidFieldNotification() {
        // Collect human-readable labels for every invalid field.
        const labels = [];
        for (const fieldName of this._invalidFields) {
            const activeField = this.activeFields && this.activeFields[fieldName];
            const fieldDef   = this.fields && this.fields[fieldName];
            // Prefer the view-level string, then the field definition string, then the raw name.
            const label =
                (activeField && activeField.string) ||
                (fieldDef   && fieldDef.string)     ||
                fieldName;
            labels.push(label);
        }

        if (!labels.length) {
            // Fallback — should never happen, but keep it safe.
            return this.model.notification.add(_t("Missing required fields"), { type: "danger" });
        }

        const message = _t("Missing required fields: %s", labels.join(", "));
        return this.model.notification.add(message, { type: "danger" });
    },
});
