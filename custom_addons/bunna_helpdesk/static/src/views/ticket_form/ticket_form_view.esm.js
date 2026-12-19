/** @odoo-module **/

import { _t } from "@web/core/l10n/translation";
import { onMounted, onWillUnmount } from "@odoo/owl";
import { FormController } from "@web/views/form/form_controller";
import { formView } from "@web/views/form/form_view";
import { registry } from "@web/core/registry";

const ALLOWED_CONTROL_KEYS = new Set([
    "Backspace",
    "Delete",
    "Tab",
    "Escape",
    "Enter",
    "ArrowLeft",
    "ArrowRight",
    "ArrowUp",
    "ArrowDown",
    "Home",
    "End",
]);

function sanitizePhoneValue(val) {
    if (!val) {
        return "";
    }
    const leadPlus = val.startsWith("+");
    const digits = val.replace(/\D+/g, "");
    return (leadPlus ? "+" : "") + digits;
}

export class HelpdeskTicketFormController extends FormController {
    setup() {
        super.setup();
        this._isExecutingCBSLookup = false;

        this._onRestrictedFieldKeydown = (ev) => {
            const target = ev.target;
            if (!target || target.tagName !== "INPUT") {
                return;
            }
            if (!target.closest(".o_helpdesk_ticket_form")) {
                return;
            }
            if (ev.ctrlKey || ev.metaKey || ev.altKey || ALLOWED_CONTROL_KEYS.has(ev.key)) {
                return;
            }
            const fieldEl = target.closest(".o_field_widget[name]");
            const fieldName = fieldEl ? fieldEl.getAttribute("name") : "";
            if (fieldName === "customer_name") {
                if (ev.key && ev.key.length === 1 && /\d/.test(ev.key)) {
                    ev.preventDefault();
                }
            } else if (fieldName === "partner_phone" || fieldName === "partner_phone_secondary") {
                if (ev.key === "+") {
                    const start = target.selectionStart ?? 0;
                    const end = target.selectionEnd ?? 0;
                    const remainingBefore = target.value.slice(0, start);
                    const remainingAfter = target.value.slice(end);
                    if (start !== 0 || remainingBefore.includes("+") || remainingAfter.includes("+")) {
                        ev.preventDefault();
                    }
                    return;
                }
                if (!ev.key || ev.key.length !== 1 || !/\d/.test(ev.key)) {
                    ev.preventDefault();
                }
            }
        };

        this._onRestrictedFieldInput = (ev) => {
            const target = ev.target;
            if (!target || target.tagName !== "INPUT") {
                return;
            }
            if (!target.closest(".o_helpdesk_ticket_form")) {
                return;
            }
            const fieldEl = target.closest(".o_field_widget[name]");
            const fieldName = fieldEl ? fieldEl.getAttribute("name") : "";
            const raw = target.value || "";
            let cleaned = raw;
            if (fieldName === "customer_name") {
                cleaned = raw.replace(/\d+/g, "");
            } else if (fieldName === "partner_phone" || fieldName === "partner_phone_secondary") {
                cleaned = sanitizePhoneValue(raw);
            } else {
                return;
            }
            if (cleaned !== raw) {
                const pos = target.selectionStart ?? cleaned.length;
                const removedBefore = raw.slice(0, pos).length - (
                    fieldName === "customer_name"
                        ? raw.slice(0, pos).replace(/\d+/g, "").length
                        : sanitizePhoneValue(raw.slice(0, pos)).length
                );
                target.value = cleaned;
                const nextPos = Math.max(0, pos - removedBefore);
                if (typeof target.setSelectionRange === "function") {
                    target.setSelectionRange(nextPos, nextPos);
                }
            }
        };

        onMounted(() => {
            document.addEventListener("keydown", this._onRestrictedFieldKeydown, true);
            document.addEventListener("input", this._onRestrictedFieldInput, true);
        });

        onWillUnmount(() => {
            document.removeEventListener("keydown", this._onRestrictedFieldKeydown, true);
            document.removeEventListener("input", this._onRestrictedFieldInput, true);
        });
    }

    async beforeExecuteActionButton(clickParams) {
        if (clickParams && clickParams.name === "action_lookup_cbs_account") {
            const record = this.model.root;
            const data = record ? record.data : {};
            try {
                const res = await this.env.services.orm.call("helpdesk.ticket", "rpc_lookup_cbs", [{
                    account_number: data.account_number || "",
                    cif_number: data.cif_number || "",
                    fayda_number: data.fayda_number || "",
                    partner_phone: data.partner_phone || "",
                    partner_phone_secondary: data.partner_phone_secondary || "",
                    customer_name: data.customer_name || "",
                    customer_status: data.customer_status || "",
                    customer_type: data.customer_type || "",
                }]);

                if (res && res.data && Object.keys(res.data).length > 0) {
                    await record.update(res.data);
                }

                if (res && res.message) {
                    this.env.services.notification.add(res.message, {
                        title: res.found ? _t("Finacle CBS Customer") : _t("Finacle Search Result"),
                        type: res.found ? "success" : "info",
                        sticky: false,
                    });
                }
            } catch (err) {
                console.error("CBS Lookup error:", err);
                this.env.services.notification.add(
                    _t("Error querying Finacle CBS. Please check customer details and try again."),
                    { type: "danger" }
                );
            }
            return false;
        }
        return super.beforeExecuteActionButton(...arguments);
    }

    get modelParams() {
        const params = super.modelParams;
        params.config = {
            ...params.config,
            context: {
                ...(params.config?.context || {}),
                bunna_require_cbs_button: true,
            },
        };
        return params;
    }

    _ensureFinacleSearchedBeforeSave(record) {
        if (record && !record.resId && !Boolean(record.data?.cbs_searched)) {
            this.env.services.notification.add(
                _t("The Finacle search is not made. First search in Finacle!"),
                {
                    title: _t("Finacle Search Mandatory"),
                    type: "danger",
                    sticky: true,
                }
            );
            return false;
        }
        return true;
    }

    async onWillSaveRecord(record) {
        if (!this._ensureFinacleSearchedBeforeSave(record)) {
            return false;
        }
        return super.onWillSaveRecord(...arguments);
    }

    async save(params) {
        if (this._isExecutingCBSLookup) {
            return super.save(...arguments);
        }

        const record = this.model.root;
        if (!this._ensureFinacleSearchedBeforeSave(record)) {
            return false;
        }

        return super.save(...arguments);
    }
}

export const HelpdeskTicketFormView = {
    ...formView,
    Controller: HelpdeskTicketFormController,
};

registry.category("views").add("helpdesk_ticket_form", HelpdeskTicketFormView);
