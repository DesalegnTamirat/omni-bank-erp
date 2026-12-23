/** @odoo-module **/

import { DropdownItem } from "@web/core/dropdown/dropdown_item";
import { registry } from "@web/core/registry";
import { STATIC_ACTIONS_GROUP_NUMBER } from "@web/search/action_menus/action_menus";

import { Component } from "@odoo/owl";

const cogMenuRegistry = registry.category("cogMenu");
const SUPPORTED_MODELS = ["pbms.plan.category.line", "pbms.planning.category"];

export class PbmsImportExcelCog extends Component {
    static template = "bunna_pbms.ImportExcelCog";
    static components = { DropdownItem };
    static props = {};

    async onOpenImportWizard() {
        // Use env.services directly rather than useService(): clicking DropdownItem closes the
        // CogMenu popover and unmounts this component before the async RPC resolves, which
        // causes useService() wrappers to hang on destroyed components.
        const { orm, action } = this.env.services;
        const model = this.env.model;
        const resModel = model.root.resModel;
        const domain = this.env.searchModel?.domain || model.root.domain || [];
        const context = this.env.searchModel?.context || model.root.context || {};
        const act = await orm.call(
            resModel,
            "action_cog_open_import_wizard",
            [domain],
            { context }
        );
        if (act) {
            if (act.type === "ir.actions.act_window" && !act.views) {
                act.views = [[act.view_id || false, act.view_mode || "form"]];
            }
            await action.doAction(act, {
                onClose: async () => {
                    try {
                        await model.load();
                    } catch {
                        // ignore if controller unmounted
                    }
                },
            });
        }
    }
}

export const pbmsImportExcelCogItem = {
    Component: PbmsImportExcelCog,
    groupNumber: STATIC_ACTIONS_GROUP_NUMBER,
    isDisplayed: async (env) => {
        const root = env.model?.root;
        if (
            !root ||
            !["kanban", "list"].includes(env.config?.viewType) ||
            root.selection?.length ||
            !SUPPORTED_MODELS.includes(root.resModel)
        ) {
            return false;
        }
        const domain = env.searchModel?.domain || root.domain || [];
        const context = env.searchModel?.context || root.context || {};
        try {
            return Boolean(
                await env.services.orm.call(
                    root.resModel,
                    "pbms_cog_can_import_excel",
                    [domain],
                    { context }
                )
            );
        } catch {
            return false;
        }
    },
};

cogMenuRegistry.add("pbms-import-excel-menu", pbmsImportExcelCogItem, { sequence: 12 });
