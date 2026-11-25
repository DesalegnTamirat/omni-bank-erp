import { registry } from "@web/core/registry";
import { _t } from "@web/core/l10n/translation";
import { rpc } from "@web/core/network/rpc";

export const escalationPopupService = {
    dependencies: ["notification", "action", "bus_service"],
    start(env, { notification, action, bus_service }) {
        let isChecking = false;
        const shownPopupIds = new Set();
        const shownTicketIds = new Set();
        const activeNotificationCloses = new Map(); // ticket_id -> closeFn

        async function dismissTicket(ticketId, popupId) {
            // 1. Immediately close notification toast from screen
            const closeFn = activeNotificationCloses.get(ticketId);
            if (closeFn) {
                activeNotificationCloses.delete(ticketId);
                try {
                    closeFn();
                } catch (_) {}
            }
            // 2. Mark acknowledged in backend
            try {
                await rpc("/bunna_helpdesk/acknowledge_escalation", {
                    popup_id: popupId,
                    ticket_id: ticketId,
                });
            } catch (_) {}
        }

        async function checkPendingEscalations() {
            if (isChecking) {
                return;
            }
            isChecking = true;
            try {
                const popups = await rpc("/bunna_helpdesk/get_pending_escalations", {});
                if (popups && popups.length > 0) {
                    for (const item of popups) {
                        // Prevent duplicate notifications for same ticket or popup
                        if (shownTicketIds.has(item.ticket_id) || shownPopupIds.has(item.id)) {
                            continue;
                        }
                        shownTicketIds.add(item.ticket_id);
                        shownPopupIds.add(item.id);

                        const messageContent = [
                            `📌 Ticket #: ${item.ticket_number}`,
                            `👤 Customer: ${item.customer_name} (${item.customer_phone})`,
                            `🏢 Unit: ${item.operating_unit_name || "Assigned Unit"}`,
                            `🚨 Stage: ${item.escalation_level_name}`,
                            `👤 Escalated By: ${item.escalated_by_name}`,
                            `🕒 Date: ${item.escalation_date}`,
                            item.issue_description ? `📝 Issue: ${item.issue_description}` : "",
                        ].filter(Boolean).join("\n");

                        let closeNotification = null;
                        closeNotification = notification.add(messageContent, {
                            title: _t("🚨 Action Required: New Ticket Escalated to You!"),
                            type: "warning",
                            sticky: true,
                            buttons: [
                                {
                                    name: _t("Open Ticket"),
                                    primary: true,
                                    onClick: async () => {
                                        await dismissTicket(item.ticket_id, item.id);
                                        action.doAction({
                                            type: "ir.actions.act_window",
                                            res_model: "helpdesk.ticket",
                                            res_id: item.ticket_id,
                                            views: [[false, "form"]],
                                            target: "current",
                                        });
                                    },
                                },
                                {
                                    name: _t("Acknowledge & Dismiss"),
                                    onClick: async () => {
                                        await dismissTicket(item.ticket_id, item.id);
                                    },
                                },
                            ],
                            onClose: () => {
                                activeNotificationCloses.delete(item.ticket_id);
                                dismissTicket(item.ticket_id, item.id);
                            },
                        });

                        if (closeNotification) {
                            activeNotificationCloses.set(item.ticket_id, closeNotification);
                        }
                    }
                }
            } catch (err) {
                // Silently ignore network or offline issues during polling
            } finally {
                isChecking = false;
            }
        }

        // Real-time bus notification trigger without creating duplicate toasts
        if (bus_service) {
            bus_service.subscribe("bunna_helpdesk.ticket_escalated", () => {
                checkPendingEscalations();
            });
            bus_service.start();
        }

        // 1. Initial check when user opens desktop / PC web client
        setTimeout(checkPendingEscalations, 1500);

        // 2. Periodic background check every 30 seconds for live incoming escalations
        setInterval(checkPendingEscalations, 30000);
    },
};

registry.category("services").add("escalation_popup", escalationPopupService);
