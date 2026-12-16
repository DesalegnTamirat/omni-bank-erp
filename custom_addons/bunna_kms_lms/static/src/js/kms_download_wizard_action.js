/** @odoo-module **/

import { registry } from "@web/core/registry";

registry.category("actions").add("kms_download_and_close_wizard", async (env, action) => {
    const url = action.params && action.params.url;
    if (url) {
        const link = document.createElement("a");
        link.href = url;
        link.style.display = "none";
        document.body.appendChild(link);
        link.click();
        link.remove();
    }
    await env.services.action.doAction({ type: "ir.actions.act_window_close" });
});
