/** @odoo-module **/

import { ChatWindow } from "@mail/core/common/chat_window_model";
import { Thread } from "@mail/core/common/thread_model";
import { patch } from "@web/core/utils/patch";
import { registry } from "@web/core/registry";

function hasUnread(thread) {
    if (!thread) {
        return false;
    }
    return Boolean(
        (thread.importantCounter || 0) > 0 ||
            (thread.self_member_id?.message_unread_counter || 0) > 0 ||
            (thread.message_needaction_counter || 0) > 0
    );
}

/**
 * Mark a discuss.channel thread as read on the server and immediately clear
 * its unread counters so the top header count drops right away.
 */
async function markThreadReadOnOpen(thread) {
    if (!thread || thread.model !== "discuss.channel" || thread.markedAsUnread) {
        return;
    }
    thread.scrollUnread = false;
    if (thread.self_member_id) {
        thread.self_member_id.message_unread_counter = 0;
        thread.self_member_id.message_unread_counter_ui = 0;
    }
    if ((thread.message_needaction_counter || 0) > 0) {
        thread.markAllMessagesAsRead();
    }
    if (!thread.newestPersistentOfAllMessage && !thread.isLoaded) {
        await thread.loadAround();
    }
    thread.markAsRead();
}

patch(ChatWindow.prototype, {
    async open(options = {}) {
        await super.open(options);
        await markThreadReadOnOpen(this.thread);
    },

    async fold() {
        // Read chats do not stay as folded bubbles; close them cleanly instead.
        if (this.thread?.model === "discuss.channel" && !hasUnread(this.thread)) {
            await this.close();
            return;
        }
        await super.fold();
    },
});

/**
 * Keep incoming messages folded as bottom-right bubbles with their unread count
 * (never auto-open the popup unless the user opens it). If the user already
 * has that chat window open, keep it marked read.
 */
patch(Thread.prototype, {
    async notifyMessageToUser(message) {
        await super.notifyMessageToUser(message);
        if (
            this.model !== "discuss.channel" ||
            !this.inChathubOnNewMessage ||
            this.store.env.services.ui?.isSmall ||
            this.self_member_id?.mute_until_dt ||
            this.store.self?.im_status?.includes("busy") ||
            message?.author_id?.eq?.(this.store.self)
        ) {
            return;
        }
        await this.store.chatHub.initPromise;
        const chatWindow = this.store.ChatWindow.get({ thread: this });
        if (chatWindow && chatWindow.isOpen && chatWindow.canShow) {
            await markThreadReadOnOpen(this);
        }
    },

    markAsRead(options) {
        super.markAsRead(options);
        // If a folded bubble was marked read elsewhere (e.g. Discuss / header), remove its bubble.
        if (this.model === "discuss.channel" && !this.markedAsUnread) {
            const cw = this.store.ChatWindow.get({ thread: this });
            if (cw && cw.hubAsFolded) {
                cw.close();
            }
        }
    },
});

/**
 * On login / backend startup:
 * - Remove any stale already-read chat windows/bubbles restored from localStorage
 *   so read popups/bubbles do not appear again.
 * - Show bottom-right folded bubbles ONLY for channels that actually have unread messages.
 */
export const roleManagementChatHubBootstrap = {
    dependencies: ["mail.store", "mail.chat_hub", "ui"],
    start(env, { "mail.store": store, ui }) {
        (async () => {
            try {
                await store.chatHub.initPromise;
                if (ui.isSmall || store.discuss?.isActive) {
                    return;
                }
                if (store.channels?.status === "not_fetched") {
                    await store.channels.fetch();
                }

                // Close already-read windows/bubbles restored from localStorage so they do not reappear
                for (const cw of [...store.chatHub.opened, ...store.chatHub.folded]) {
                    if (cw.thread?.model === "discuss.channel" && !hasUnread(cw.thread)) {
                        await cw.close();
                    }
                }

                const chats = store.discuss?.chats?.threads || [];
                const channelThreads = store.discuss?.channels?.threadsWithCounter || [];
                const seen = new Set();
                const unread = [];

                for (const t of [...chats, ...channelThreads]) {
                    if (t && t.model === "discuss.channel" && !seen.has(t.id) && hasUnread(t)) {
                        seen.add(t.id);
                        unread.push(t);
                    }
                }

                const limit = Math.max(1, store.chatHub.maxFolded || 5);
                for (const thread of unread.slice(0, limit)) {
                    if (!store.ChatWindow.get({ thread })) {
                        const cw = store.ChatWindow.insert({ thread });
                        await cw.fold();
                    }
                }
            } catch {
                // Never block UI startup if mail store is unavailable.
            }
        })();
    },
};

registry
    .category("services")
    .add("role_management.chat_hub_bootstrap", roleManagementChatHubBootstrap);
