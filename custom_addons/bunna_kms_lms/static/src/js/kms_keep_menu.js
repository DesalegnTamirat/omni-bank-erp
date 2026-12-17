/** @odoo-module **/

import { registry } from "@web/core/registry";

const kmsKeepMenuService = {
    dependencies: ["menu", "action"],
    start(env, { menu, action }) {
        const ensureKmsMenu = () => {
            const ctrl = action.currentController;
            const act = ctrl && ctrl.action;
            if (!act) {
                return;
            }
            const model = act.res_model || "";
            const tag = act.tag || "";
            const isKmsLms =
                model.startsWith("kms.") ||
                model.startsWith("lms.") ||
                tag.startsWith("bunna_kms_") ||
                tag.startsWith("bunna_lms_");
            if (!isKmsLms) {
                return;
            }
            const currentApp = menu.getCurrentApp();
            if (currentApp && currentApp.xmlid === "bunna_kms_lms.menu_kms_lms_root") {
                return;
            }
            const kmsApp = menu.getApps().find((a) => a.xmlid === "bunna_kms_lms.menu_kms_lms_root");
            if (kmsApp) {
                menu.setCurrentMenu(kmsApp);
            }
        };

        env.bus.addEventListener("ACTION_MANAGER:UI-UPDATED", ensureKmsMenu);
        return {};
    },
};

registry.category("services").add("kms_keep_menu", kmsKeepMenuService);
