/** @odoo-module **/

import { evaluateBooleanExpr } from "@web/core/py_js/py";
import { registry } from "@web/core/registry";
import { SelectionField, selectionField } from "@web/views/fields/selection/selection_field";

export class PmEditableBadgeField extends SelectionField {
    static template = "project_management.EditableBadgeField";
    static props = {
        ...SelectionField.props,
        decorations: { type: Object, optional: true },
    };
    static defaultProps = {
        ...SelectionField.defaultProps,
        decorations: {},
    };

    get badgeClass() {
        const evalContext = this.props.record.evalContextWithVirtualIds;
        for (const decorationName in this.props.decorations) {
            if (evaluateBooleanExpr(this.props.decorations[decorationName], evalContext)) {
                if (decorationName === "muted") {
                    return "text-bg-300";
                }
                return `text-bg-${decorationName}`;
            }
        }
        return "text-bg-300";
    }
}

export const pmEditableBadgeField = {
    ...selectionField,
    component: PmEditableBadgeField,
    extractProps(fieldInfo, dynamicInfo) {
        return {
            ...selectionField.extractProps(fieldInfo, dynamicInfo),
            decorations: fieldInfo.decorations || {},
        };
    },
};

registry.category("fields").add("pm_editable_badge", pmEditableBadgeField);
