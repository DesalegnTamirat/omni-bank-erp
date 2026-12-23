/** @odoo-module **/

import { onMounted, onPatched } from "@odoo/owl";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { patch } from "@web/core/utils/patch";
import { useService } from "@web/core/utils/hooks";
import { X2ManyField, x2ManyField } from "@web/views/fields/x2many/x2many_field";
import { X2ManyFieldDialog } from "@web/views/fields/relational_utils";
import { FormController } from "@web/views/form/form_controller";
import { ListController } from "@web/views/list/list_controller";
import { NavBar } from "@web/webclient/navbar/navbar";

function applyKmsLmsScope(controller, className) {
    const resModel = controller.props?.resModel || "";
    if (resModel.startsWith("kms.") || resModel.startsWith("lms.")) {
        const markRoot = () => {
            if (controller.rootRef?.el) {
                controller.rootRef.el.classList.add(className);
            }
        };
        onMounted(markRoot);
        onPatched(markRoot);
    }
}

patch(FormController.prototype, {
    setup() {
        super.setup(...arguments);
        applyKmsLmsScope(this, "o_kms_lms_form");
    },
});

patch(ListController.prototype, {
    setup() {
        super.setup(...arguments);
        applyKmsLmsScope(this, "o_kms_lms_list");
    },
});

patch(NavBar.prototype, {
    get currentApp() {
        const app = super.currentApp;
        if (app && app.xmlid === "bunna_kms_lms.menu_kms_lms_root") {
            return { ...app, name: "Dashboard" };
        }
        return app;
    },
});

function stripHtml(val) {
    const raw = typeof val === "string" ? val : (val && val.toString ? val.toString() : "");
    return raw.replace(/<[^>]*>/g, " ").replace(/&nbsp;/g, " ").trim();
}

function validateQuestionPoolRecord(record) {
    if (!record || record.resModel !== "lms.question.pool") {
        return null;
    }
    if (!stripHtml(record.data.question_text)) {
        return _t("Please enter the Question Text before saving this question.");
    }
    const qType = record.data.question_type || "single";
    const opts = record.data.option_ids?.records || [];
    if (opts.length < 2) {
        return _t("Each question must have at least 2 answer choices in 'Answer Options & Scoring'.");
    }
    const texts = opts.map((o) => (o.data.option_text || "").trim());
    const emptyIdx = texts.findIndex((t) => !t);
    if (emptyIdx !== -1) {
        return _t("Answer Option #%s is missing Choice Text. Please enter text or delete the blank row.", emptyIdx + 1);
    }
    const lowered = texts.map((t) => t.toLowerCase());
    if (new Set(lowered).size !== lowered.length) {
        return _t("Answer choices must be unique — duplicate Choice Text found.");
    }
    const correctCount = opts.filter((o) => Boolean(o.data.is_correct)).length;
    if (correctCount < 1) {
        return _t("Please mark at least one 'Correct Choice' in 'Answer Options & Scoring' before saving.");
    }
    if (qType === "boolean") {
        const textSet = new Set(lowered);
        if (!textSet.has("true") || !textSet.has("false") || opts.length !== 2) {
            return _t("True / False questions must only have 'True' and 'False' options.");
        }
        if (correctCount !== 1) {
            return _t("True / False questions must have exactly ONE correct answer selected.");
        }
    } else if (qType === "single" && correctCount !== 1) {
        return _t("Single Choice questions can only have ONE correct answer selected.");
    }
    return null;
}

function validateAssessmentDialogRecord(record) {
    if (!record || record.resModel !== "lms.assessment") {
        return null;
    }
    if (!(record.data.name || "").trim()) {
        return _t("Please enter a Title before saving.");
    }
    const sampleSize = Number(record.data.sample_size || 0);
    if (sampleSize <= 0) {
        return _t("Questions to Deliver (Sample Size) must be greater than zero.");
    }
    if (record.data.is_section_quiz) {
        if (!record.data.prerequisite_lesson_id) {
            return _t("Please select a Prerequisite Section before saving this quiz.");
        }
        const qCount = record.data.quiz_question_ids?.records?.length || 0;
        if (qCount < 1) {
            return _t("Please add at least 1 question under 'Quiz Questions' before saving this quiz.");
        }
        if (sampleSize > qCount) {
            return _t("Questions to Deliver (%s) cannot exceed the number of Quiz Questions (%s).", sampleSize, qCount);
        }
    }
    return null;
}

patch(X2ManyFieldDialog.prototype, {
    setup() {
        super.setup(...arguments);
        this._kmsNotification = useService("notification");
    },

    async save(params) {
        if (this.record?.resModel === "lms.question.pool") {
            const err = validateQuestionPoolRecord(this.record);
            if (err) {
                this._kmsNotification.add(err, {
                    title: _t("Question Validation"),
                    type: "danger",
                });
                return false;
            }
        } else if (this.record?.resModel === "lms.assessment") {
            const err = validateAssessmentDialogRecord(this.record);
            if (err) {
                this._kmsNotification.add(err, {
                    title: _t("Quiz / Assessment Validation"),
                    type: "danger",
                });
                return false;
            }
        }
        return super.save(params);
    },
});

export class AutosaveX2ManyField extends X2ManyField {
    setup() {
        super.setup();
        this._kmsAutoSaving = false;
        onMounted(() => this._hookListAutosave());
        onPatched(() => this._hookListAutosave());
    }

    _hookListAutosave() {
        const list = this.list;
        if (!list || list._kmsAutosaveHooked) {
            return;
        }
        list._kmsAutosaveHooked = true;
        const origLeaveEditMode = list.leaveEditMode.bind(list);
        list.leaveEditMode = async (params = {}) => {
            const hadEdited = Boolean(list.editedRecord);
            const left = await origLeaveEditMode(params);
            if (
                left &&
                hadEdited &&
                !params.discard &&
                !this.props.readonly &&
                this.props.record.dirty &&
                !this._kmsAutoSaving
            ) {
                const parentRecord = this.props.record;
                const isValid =
                    typeof parentRecord.checkValidity === "function"
                        ? parentRecord.checkValidity({ silent: true })
                        : typeof parentRecord._checkValidity === "function"
                        ? parentRecord._checkValidity({ silent: true, displayNotification: false })
                        : true;
                if (isValid) {
                    this._kmsAutoSaving = true;
                    try {
                        await parentRecord.save();
                    } finally {
                        this._kmsAutoSaving = false;
                    }
                }
            }
            return left;
        };
    }
}

export const autosaveX2ManyField = {
    ...x2ManyField,
    component: AutosaveX2ManyField,
};

registry.category("fields").add("autosave_one2many", autosaveX2ManyField);
