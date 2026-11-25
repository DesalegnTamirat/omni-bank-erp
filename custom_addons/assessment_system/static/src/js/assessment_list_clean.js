/** @odoo-module **/

import { patch } from "@web/core/utils/patch";
import { ListRenderer } from "@web/views/list/list_renderer";
import { useEffect } from "@odoo/owl";

patch(ListRenderer.prototype, {
    setup() {
        super.setup(...arguments);

        useEffect(() => {
            const resModel = this.props.list?.resModel;
            const isAssessment = Boolean(
                resModel && (
                    resModel.startsWith("exam.") ||
                    resModel.startsWith("cbis.") ||
                    resModel.startsWith("assessment.") ||
                    resModel.startsWith("interview.") ||
                    resModel.startsWith("transfer.assessment.") ||
                    resModel === "applicant.assessment"
                )
            );

            if (isAssessment && this.rootRef?.el) {
                this.rootRef.el.classList.add("o_assessment_list_view");
                const innerCheckboxes = this.rootRef.el.querySelectorAll(
                    "tr.o_group_header .o_pbms_group_checkbox"
                );
                innerCheckboxes.forEach((cb) => {
                    cb.style.setProperty("display", "none", "important");
                });
            }
        });
    },
});
