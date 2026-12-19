/** @odoo-module **/

import { registry } from "@web/core/registry";

export const hrLeaveLiveChatService = {
    dependencies: ["bus_service", "mail.store", "orm", "notification"],

    start(env, { bus_service, "mail.store": mailStore, orm, notification }) {
        async function openLeaveChatWindow(channelId, focus = false) {
            if (!channelId) {
                return;
            }
            try {
                const thread = await mailStore.Thread.getOrFetch({
                    model: "discuss.channel",
                    id: channelId,
                });
                if (thread) {
                    await thread.openChatWindow({ focus });
                }
            } catch (err) {
                console.warn("hrLeaveLiveChatService: could not open chat window", err);
            }
        }

        // 1. Real-time push while user is logged in
        bus_service.subscribe("hr_leave_custom/open_chat", async (payload) => {
            if (!payload) {
                return;
            }
            if (payload.channel_id) {
                await openLeaveChatWindow(payload.channel_id, true);
            }
            if (payload.title) {
                notification.add(payload.message || payload.title, {
                    title: payload.title,
                    type: payload.notif_type || "info",
                    sticky: false,
                });
            }
        });

        // 2. Immediately open unread leave chat windows upon ERP login / load
        setTimeout(async () => {
            try {
                const unreadChannels = await orm.call(
                    "hr.leave",
                    "get_unread_leave_chat_channels",
                    []
                );
                if (Array.isArray(unreadChannels) && unreadChannels.length > 0) {
                    for (const ch of unreadChannels) {
                        await openLeaveChatWindow(ch.channel_id, false);
                    }
                    notification.add(
                        `You have ${unreadChannels.length} unread Leave Request notification(s).`,
                        {
                            title: "Leave Notifications",
                            type: "warning",
                            sticky: false,
                        }
                    );
                }
            } catch (err) {
                // Ignore quietly if user lacks permission or session is closing
                console.debug("hrLeaveLiveChatService startup check skipped:", err);
            }
        }, 1500);
    },
};

registry.category("services").add("hr_leave_live_chat", hrLeaveLiveChatService);
