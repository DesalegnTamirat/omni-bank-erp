/** @odoo-module **/

import { Component, toRaw } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { getFieldDomain } from "@web/model/relational_model/utils";
import { CharField } from "@web/views/fields/char/char_field";
import { Many2One } from "@web/views/fields/many2one/many2one";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

const ACTIVITY_RESOURCE_MAP = {
    training_program: {
        field: "lms_course_id",
        relation: "lms.course",
        placeholder: _t("Select matching LMS Course..."),
    },
    mentoring: {
        field: "mentoring_id",
        relation: "kms.mentoring.assignment",
        placeholder: _t("Auto-fetched Mentorship..."),
    },
    document_sop: {
        field: "kms_document_id",
        relation: "kms.document",
        placeholder: _t("Select matching Document / SOP..."),
    },
    digital_library: {
        field: "digital_library_id",
        relation: "kms.digital.library",
        placeholder: _t("Select matching E-Book..."),
    },
};

export class IdpResourceSelectorField extends Component {
    static template = "bunna_kms_lms.IdpResourceSelectorField";
    static components = { Many2One, CharField };
    static props = {
        ...standardFieldProps,
        placeholder: { type: String, optional: true },
    };

    get activeRelationalConfig() {
        const record = this.props.record;
        const activityType = record?.data?.activity_type;
        const cfg = ACTIVITY_RESOURCE_MAP[activityType];
        if (!cfg || !record?.fields?.[cfg.field]) {
            return null;
        }
        return cfg;
    }

    get hasLegacyTextFallback() {
        const cfg = this.activeRelationalConfig;
        if (!cfg) {
            return false;
        }
        return Boolean(
            this.props.readonly &&
            !this.props.record.data[cfg.field] &&
            this.props.record.data[this.props.name]
        );
    }

    get many2OneProps() {
        const cfg = this.activeRelationalConfig;
        const record = this.props.record;
        const hasCompetency = Boolean(record?.data?.competency_id);
        const placeholder = hasCompetency
            ? cfg.placeholder
            : _t("Select Goal / Competency first...");

        const rawVal = toRaw(record.data[cfg.field]);
        const value =
            rawVal && !rawVal.display_name && record.data[this.props.name]
                ? { ...rawVal, display_name: record.data[this.props.name] }
                : rawVal;

        return {
            canCreate: false,
            canCreateEdit: false,
            canOpen: true,
            canQuickCreate: false,
            canWrite: false,
            context: {},
            domain: () => getFieldDomain(record, cfg.field),
            id: `${this.props.id || this.props.name}_${cfg.field}`,
            openActionContext: () => ({}),
            placeholder,
            preventMemoization: true,
            readonly: Boolean(this.props.readonly),
            relation: cfg.relation,
            string: this.props.record.fields[cfg.field]?.string || _t("Resource / Support"),
            update: (value, options = {}) =>
                record.update({ [cfg.field]: value }, options),
            value,
        };
    }

    get charFieldProps() {
        return {
            id: this.props.id,
            name: this.props.name,
            record: this.props.record,
            readonly: this.props.readonly,
            placeholder: this.props.placeholder,
        };
    }
}

export const idpResourceSelectorField = {
    component: IdpResourceSelectorField,
    displayName: _t("IDP Resource / Support Selector"),
    supportedTypes: ["char"],
    extractProps: ({ placeholder }) => ({
        placeholder,
    }),
};

registry.category("fields").add("idp_resource_selector", idpResourceSelectorField);
