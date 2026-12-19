/** @odoo-module **/
import { registry } from "@web/core/registry";

const MARKER = "[AUDIT_DENIED]";

function auditDeniedHandler(env, error, originalError) {
    const err = originalError || error;
    const message = err?.data?.message || err?.message || "";
    if (!String(message).includes(MARKER)) {
        return false; // not ours: let Odoo show its normal dialog
    }
    env.services.action.doAction({
        type: "ir.actions.client",
        tag: "audit_trail.access_denied",
        name: "Access Denied",
        target: "current",
        params: {
            title: "Access Denied",
            message:
                "You don't have permission to open this page. " +
                "If you think this is a mistake, contact your administrator.",
        },
    });
    return true; // handled: suppress the default error dialog
}

registry
    .category("error_handlers")
    .add("audit_trail.access_denied_handler", auditDeniedHandler, { sequence: 1 });