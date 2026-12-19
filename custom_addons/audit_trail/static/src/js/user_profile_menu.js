/** @odoo-module **/
import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";

function myProfileConfirmationItem(env) {
    return {
        type: "item",
        id: "audit_my_profile_confirmation",
        description: _t("My Profile Confirmation"),
        callback: () => {
            window.location.href = "/audit/profile_confirmation";
        },
        sequence: 55,
    };
}

registry.category("user_menuitems").add("audit_my_profile_confirmation", myProfileConfirmationItem);
