/** @odoo-module **/

import { registry } from "@web/core/registry";
import { user } from "@web/core/user";

export const disciplineLoginAlertService = {
    dependencies: ["orm", "notification"],
    start(env, { orm, notification }) {
        const uid = user.userId;
        if (!uid) {
            return;
        }
        const storageKey = `discipline_login_alert_shown_${uid}`;
        if (sessionStorage.getItem(storageKey)) {
            return;
        }
        sessionStorage.setItem(storageKey, "1");

        // Delay slightly so WebClient finishes mounting before showing the toast
        setTimeout(async () => {
            try {
                const res = await orm.call("discipline.case", "get_pending_user_alerts", []);
                if (res && res.count > 0 && res.message) {
                    notification.add(res.message, {
                        title: "Pending Disciplinary Action",
                        type: "warning",
                        sticky: false,
                    });
                }
            } catch {
                // Non-blocking: ignore if user lacks access or during session teardown
            }
        }, 1500);
    },
};

registry.category("services").add("discipline_login_alert", disciplineLoginAlertService);
