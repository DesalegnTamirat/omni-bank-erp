/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { ListController } from "@web/views/list/list_controller";
import { evaluateBooleanExpr } from "@web/core/py_js/py";

patch(ListController.prototype, {
    evalViewModifier(modifier) {
        if (!modifier) {
            return super.evalViewModifier(...arguments);
        }
        let evalContext = this.model && this.model.root ? { ...this.model.root.evalContext } : {};
        
        // Default state value when no records selected or empty
        evalContext.state = false;

        const selection = this.model && this.model.root && this.model.root.selection;
        if (selection && selection.length > 0) {
            const states = new Set(
                selection.map((r) => r.data && r.data.state).filter(Boolean)
            );
            // If submitted records are present, state is treated as 'submitted' for review buttons
            if (states.has("submitted")) {
                evalContext.state = "submitted";
            } else if (states.has("under_review")) {
                evalContext.state = "under_review";
            } else if (states.has("approved")) {
                evalContext.state = "approved";
            } else {
                evalContext.state = states.values().next().value || false;
            }
        }

        try {
            return evaluateBooleanExpr(modifier, evalContext);
        } catch (e) {
            return false;
        }
    },

    async afterExecuteActionButton(clickParams) {
        await super.afterExecuteActionButton(...arguments);
        if (clickParams && (clickParams.name === "action_bulk_start_review" || clickParams.name === "action_bulk_approve")) {
            const root = this.model && this.model.root;
            if (root && root.selection) {
                [...root.selection].forEach((record) => {
                    record.toggleSelection(false);
                });
                if (root.selectDomain) {
                    root.selectDomain(false);
                }
            }
        }
    },
});


