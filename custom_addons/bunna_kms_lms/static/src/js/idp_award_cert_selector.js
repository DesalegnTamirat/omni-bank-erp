/** @odoo-module **/

import { Component } from "@odoo/owl";
import { AutoComplete } from "@web/core/autocomplete/autocomplete";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { patch } from "@web/core/utils/patch";
import { standardFieldProps } from "@web/views/fields/standard_field_props";

function _extractId(val) {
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

export class IdpAwardCertSelectorField extends Component {
    static template = "bunna_kms_lms.IdpAwardCertSelectorField";
    static components = { AutoComplete };
    static props = {
        ...standardFieldProps,
    };

    setup() {
        this.orm = useService("orm");
    }

    get employeeId() {
        return _extractId(this.props.record?.data?.idp_employee_id);
    }

    get hasSelection() {
        return Boolean(
            _extractId(this.props.record?.data?.award_id) ||
            _extractId(this.props.record?.data?.lms_certificate_id)
        );
    }

    get displayValue() {
        const data = this.props.record?.data || {};
        if (data.proof_display_label) {
            return data.proof_display_label;
        }
        if (data.lms_certificate_id?.display_name) {
            return data.lms_certificate_id.display_name;
        }
        if (data.award_id?.display_name) {
            return data.award_id.display_name;
        }
        return "";
    }

    get placeholderText() {
        return _t("Select Award or LMS Certificate...");
    }

    get sources() {
        return [
            {
                placeholder: _t("Loading..."),
                options: async (request) => {
                    const empId = this.employeeId;
                    if (!empId) {
                        return [];
                    }
                    const res = await this.orm.call(
                        "hr.career.idp.line",
                        "get_eligible_awards_and_certs",
                        [empId, request || ""]
                    );
                    const items = [];
                    for (const cert of res?.certs || []) {
                        items.push({
                            label: `[LMS Cert] ${cert.label}`,
                            onSelect: async () => {
                                await this.props.record.update({
                                    award_id: false,
                                    lms_certificate_id: {
                                        id: cert.id,
                                        display_name: cert.label,
                                    },
                                    proof_display_label: cert.label,
                                });
                            },
                        });
                    }
                    for (const award of res?.awards || []) {
                        items.push({
                            label: `[HR Award] ${award.label}`,
                            onSelect: async () => {
                                await this.props.record.update({
                                    lms_certificate_id: false,
                                    award_id: {
                                        id: award.id,
                                        display_name: award.label,
                                    },
                                    proof_display_label: award.label,
                                });
                            },
                        });
                    }
                    return items;
                },
            },
        ];
    }

    async onClearIfEmpty({ inputValue }) {
        if (!inputValue && this.hasSelection) {
            await this.clearSelection();
        }
    }

    async clearSelection() {
        await this.props.record.update({
            award_id: false,
            lms_certificate_id: false,
            proof_display_label: false,
        });
    }
}

registry.category("fields").add("idp_award_cert_selector", {
    component: IdpAwardCertSelectorField,
    displayName: _t("IDP Award / LMS Certificate Selector"),
    supportedTypes: ["many2one"],
});

// Patch IdpCertificatePreviewField (from hr_employee_custom) so the Certificate/Awards View link
// supports both HR Awards (/web/content) and Earned LMS Certificates (/kms_lms/idp/certificate/preview).
const _CERT_PREVIEW_PATCHED = Symbol("bunna_kms_lms_cert_preview_patched");
const _fieldsRegistry = registry.category("fields");

function _applyCertificatePreviewPatch() {
    const entry = _fieldsRegistry.get("idp_certificate_preview", null);
    const Comp = entry?.component;
    if (!Comp || Comp[_CERT_PREVIEW_PATCHED]) {
        return Boolean(Comp && Comp[_CERT_PREVIEW_PATCHED]);
    }
    Comp[_CERT_PREVIEW_PATCHED] = true;

    patch(Comp.prototype, {
        get awardId() {
            const url = this.props.record?.data?.proof_preview_url;
            if (url) {
                return true;
            }
            return super.awardId;
        },

        get filename() {
            return this.props.record?.data?.proof_filename_or_label || super.filename;
        },

        get previewUrl() {
            return this.props.record?.data?.proof_preview_url || super.previewUrl;
        },
    });
    return true;
}

if (!_applyCertificatePreviewPatch()) {
    _fieldsRegistry.addEventListener("UPDATE", (ev) => {
        if (ev?.detail?.key === "idp_certificate_preview") {
            _applyCertificatePreviewPatch();
        }
    });
}

registry.category("services").add("bunna_kms_lms.idp_cert_preview_patch", {
    start() {
        _applyCertificatePreviewPatch();
    },
});
