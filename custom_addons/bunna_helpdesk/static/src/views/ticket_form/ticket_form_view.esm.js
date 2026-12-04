/** @odoo-module **/

import { _t } from "@web/core/l10n/translation";
import { FormController } from "@web/views/form/form_controller";
import { formView } from "@web/views/form/form_view";
import { registry } from "@web/core/registry";

export class HelpdeskTicketFormController extends FormController {
    setup() {
        super.setup();
        this._isExecutingCBSLookup = false;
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

    async save(params) {
        if (this._isExecutingCBSLookup) {
            return super.save(...arguments);
        }

        const record = this.model.root;
        const data = record ? record.data : {};

        const isNewRecord = !record.resId;

        // Strictly check whether Finacle CBS search has been performed for new tickets
        if (isNewRecord) {
            const isSearched = Boolean(data.cbs_searched);

            if (!isSearched) {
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
        }

        return super.save(...arguments);
    }
}

export const HelpdeskTicketFormView = {
    ...formView,
    Controller: HelpdeskTicketFormController,
};

registry.category("views").add("helpdesk_ticket_form", HelpdeskTicketFormView);
