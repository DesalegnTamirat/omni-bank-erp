/** @odoo-module **/

import { FormController } from "@web/views/form/form_controller";
import { ListController } from "@web/views/list/list_controller";
import { patch } from "@web/core/utils/patch";
import { useService } from "@web/core/utils/hooks";

const ROLE_CRUD_MODELS = {
    "hr.auto.role.rule": "Access Rule",
    "hr.auto.role.bundle": "Role Bundle",
    "hr.auto.role.temporary": "Temporary Role",
    "hr.auto.role.notification.config": "Role Notification Configuration",
    "ir.model.access": "Model Access Right (ACL)",
    "ir.rule": "Record Rule",
};

function showCrudToast(notification, resModel, verb, recordName, type = "success") {
    const entity = ROLE_CRUD_MODELS[resModel];
    if (!entity || !notification) {
        return;
    }
    const label = recordName ? `${entity} "${recordName}"` : entity;
    notification.add(`${label} ${verb}.`, {
        title: `${entity} ${verb.charAt(0).toUpperCase() + verb.slice(1)}`,
        type,
        sticky: false,
    });
}

patch(FormController.prototype, {
    setup() {
        super.setup();
        this.roleCrudNotification = useService("notification");
        this._roleWasNew = false;
        this._roleInActionButton = false;
    },

    async onWillSaveRecord(record, changes) {
        this._roleWasNew = Boolean(record.isNew);
        return super.onWillSaveRecord(record, changes);
    },

    async beforeExecuteActionButton(clickParams) {
        this._roleInActionButton = true;
        try {
            return await super.beforeExecuteActionButton(clickParams);
        } finally {
            this._roleInActionButton = false;
        }
    },

    async onRecordSaved(record, changes) {
        await super.onRecordSaved(record, changes);
        if (!ROLE_CRUD_MODELS[record.resModel] || this._roleInActionButton || this.env.inDialog) {
            return;
        }
        const recName = record.data?.name || record.data?.display_name || "";
        if (this._roleWasNew) {
            showCrudToast(this.roleCrudNotification, record.resModel, "created successfully", recName, "success");
        } else if (changes && Object.prototype.hasOwnProperty.call(changes, "active")) {
            showCrudToast(
                this.roleCrudNotification,
                record.resModel,
                changes.active ? "restored" : "archived",
                recName,
                changes.active ? "success" : "warning"
            );
        } else {
            showCrudToast(this.roleCrudNotification, record.resModel, "updated", recName, "success");
        }
    },

    async duplicateRecord() {
        await super.duplicateRecord();
        const resModel = this.model?.root?.resModel;
        if (ROLE_CRUD_MODELS[resModel]) {
            const recName = this.model.root.data?.name || "";
            showCrudToast(this.roleCrudNotification, resModel, "duplicated", recName, "info");
        }
    },

    get archiveDialogProps() {
        const props = super.archiveDialogProps;
        const resModel = this.model?.root?.resModel;
        if (!ROLE_CRUD_MODELS[resModel]) {
            return props;
        }
        const recName = this.model.root.data?.name || "";
        const origConfirm = props.confirm;
        return {
            ...props,
            confirm: async () => {
                await origConfirm();
                showCrudToast(this.roleCrudNotification, resModel, "archived", recName, "warning");
            },
        };
    },

    getStaticActionMenuItems() {
        const items = super.getStaticActionMenuItems();
        const resModel = this.model?.root?.resModel;
        if (ROLE_CRUD_MODELS[resModel] && items.unarchive) {
            const origUnarchive = items.unarchive.callback;
            const recName = this.model.root.data?.name || "";
            items.unarchive.callback = async () => {
                await origUnarchive();
                showCrudToast(this.roleCrudNotification, resModel, "restored", recName, "success");
            };
        }
        return items;
    },

    get deleteConfirmationDialogProps() {
        const props = super.deleteConfirmationDialogProps;
        const resModel = this.model?.root?.resModel;
        if (!ROLE_CRUD_MODELS[resModel]) {
            return props;
        }
        const recName = this.model.root.data?.name || "";
        const origConfirm = props.confirm;
        return {
            ...props,
            confirm: async () => {
                await origConfirm();
                if (!this.model.root.resId) {
                    showCrudToast(this.roleCrudNotification, resModel, "deleted", recName, "warning");
                }
            },
        };
    },
});

patch(ListController.prototype, {
    setup() {
        super.setup();
        this.roleCrudNotification = useService("notification");
        this._roleListWasNew = false;
    },

    async onWillSaveRecord(record, changes) {
        this._roleListWasNew = Boolean(record.isNew);
        return super.onWillSaveRecord(record, changes);
    },

    async onRecordSaved(record, changes) {
        await super.onRecordSaved(record, changes);
        if (!ROLE_CRUD_MODELS[record.resModel]) {
            return;
        }
        const recName = record.data?.name || record.data?.display_name || "";
        if (this._roleListWasNew) {
            showCrudToast(this.roleCrudNotification, record.resModel, "created successfully", recName, "success");
        } else if (changes && Object.prototype.hasOwnProperty.call(changes, "active")) {
            showCrudToast(
                this.roleCrudNotification,
                record.resModel,
                changes.active ? "enabled" : "archived",
                recName,
                changes.active ? "success" : "warning"
            );
        } else {
            showCrudToast(this.roleCrudNotification, record.resModel, "updated", recName, "success");
        }
    },
});
