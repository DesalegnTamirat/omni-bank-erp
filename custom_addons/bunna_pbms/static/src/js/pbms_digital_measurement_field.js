/** @odoo-module **/

import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { FloatField, floatField } from "@web/views/fields/float/float_field";
import { formatInteger } from "@web/views/fields/formatters";
import { InvalidNumberError, parseInteger } from "@web/views/fields/parsers";

/**
 * Dynamic numeric field widget for Digital Banking lines:
 * - When the row's `measurement` is "number", parse & format strictly as an integer.
 * - When the row's `measurement` is "amount" or "percent", parse & format as a float.
 */
export class PbmsDigitalMeasurementField extends FloatField {
    get isIntegerMode() {
        return this.props.record?.data?.measurement === "number";
    }

    parse(value) {
        if (this.isIntegerMode) {
            if (this.props.inputType === "number") {
                const num = Number(value);
                if (!Number.isInteger(num)) {
                    throw new InvalidNumberError(`"${value}" is not a correct integer`);
                }
                return num;
            }
            return parseInteger(value, { allowOperation: true });
        }
        return super.parse(value);
    }

    get formattedValue() {
        if (this.isIntegerMode) {
            if (typeof this.value === "number" && !Number.isInteger(this.value)) {
                return super.formattedValue;
            }
            if (
                !this.props.formatNumber ||
                (!this.props.readonly && this.props.inputType === "number")
            ) {
                if (this.value === false) {
                    return "";
                }
                return this.value;
            }
            if (this.props.humanReadable && !this.state.hasFocus) {
                return formatInteger(this.value, {
                    humanReadable: true,
                    decimals: this.props.decimals,
                });
            }
            return formatInteger(this.value, { humanReadable: false });
        }
        return super.formattedValue;
    }
}

export const pbmsDigitalMeasurementField = {
    ...floatField,
    displayName: _t("Digital Banking Measurement Float/Integer"),
    component: PbmsDigitalMeasurementField,
    fieldDependencies: [{ name: "measurement", type: "selection" }],
};

registry.category("fields").add("pbms_digital_measurement", pbmsDigitalMeasurementField);
