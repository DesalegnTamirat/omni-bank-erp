/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { MessagingMenu } from "@mail/core/public_web/messaging_menu";

const SUCCESSION_NOTIFICATION_MODELS = new Set([
    "succession.critical.position",
    "succession.candidate",
    "succession.development.plan",
]);

function isSuccessionRecord(model, resId) {
    return Boolean(model && resId && SUCCESSION_NOTIFICATION_MODELS.has(model));
}

patch(MessagingMenu.prototype, {
    async _openSuccessionChatPopup(model, resId, message) {
        this.dropdown?.close?.();
        const orm = this.env.services.orm;
        let channelId = false;
        try {
            channelId = await orm.call(
                "succession.notify.mixin",
                "open_notification_chat_for_record",
                [model, Number(resId), message?.id || false]
            );
        } catch {
            // Fallback to opening record directly if chat RPC fails
        }
        if (channelId) {
            const chatThread = await this.store.Thread.getOrFetch({
                model: "discuss.channel",
                id: channelId,
            });
            if (chatThread) {
                await chatThread.openChatWindow({ focus: true });
                chatThread.markAsRead?.();
                return;
            }
        }
        this.env.services.action.doAction({
            type: "ir.actions.act_window",
            res_model: model,
            res_id: Number(resId),
            views: [[false, "form"]],
            target: "current",
        });
    },

    onClickThread(isMarkAsRead, thread, message) {
        if (!isMarkAsRead && isSuccessionRecord(thread?.model, thread?.id)) {
            const msg =
                message ||
                thread.needactionMessages?.at?.(-1) ||
                thread.newestPersistentOfAllMessage ||
                thread.messages?.at?.(-1);
            if (thread.needactionMessages?.length > 0) {
                this.markAsRead(thread);
            } else {
                thread.markAllMessagesAsRead?.();
            }
            this._openSuccessionChatPopup(thread.model, thread.id, msg);
            return;
        }
        return super.onClickThread(...arguments);
    },

    onClickInboxMsg(isMarkAsRead, msg) {
        const model = msg?.thread?.model || msg?.model;
        const resId = msg?.thread?.id || msg?.res_id;
        if (!isMarkAsRead && isSuccessionRecord(model, resId)) {
            msg.setDone?.();
            this._openSuccessionChatPopup(model, resId, msg);
            return;
        }
        return super.onClickInboxMsg(...arguments);
    },

    async openThread(thread) {
        if (isSuccessionRecord(thread?.model, thread?.id)) {
            const msg =
                thread.needactionMessages?.at?.(-1) ||
                thread.newestPersistentOfAllMessage ||
                thread.messages?.at?.(-1);
            if (thread.needactionMessages?.length > 0) {
                this.markAsRead(thread);
            } else {
                thread.markAllMessagesAsRead?.();
            }
            await this._openSuccessionChatPopup(thread.model, thread.id, msg);
            return;
        }
        return super.openThread(...arguments);
    },
});
