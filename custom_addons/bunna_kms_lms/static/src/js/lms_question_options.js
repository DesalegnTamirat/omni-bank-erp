/** @odoo-module **/

import { onMounted, onPatched, onWillUnmount } from "@odoo/owl";
import { AlertDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { X2ManyField, x2ManyField } from "@web/views/fields/x2many/x2many_field";

export class LmsQuestionOptionsField extends X2ManyField {
    setup() {
        super.setup();
        this.dialog = useService("dialog");
        this._warnOpen = false;
        this._onDomChange = this._handleDomCheckboxClick.bind(this);
        onMounted(() => {
            this._hookOptionRecords();
            document.addEventListener("click", this._onDomChange, true);
        });
        onPatched(() => this._hookOptionRecords());
        onWillUnmount(() => {
            document.removeEventListener("click", this._onDomChange, true);
        });
    }

    get isBooleanQuestion() {
        return this.props.record?.data?.question_type === "boolean";
    }

    get isSingleAnswerMode() {
        const qt = this.props.record?.data?.question_type;
        return qt === "single" || qt === "boolean";
    }

    get canCreate() {
        return super.canCreate && !this.isBooleanQuestion;
    }

    get rendererProps() {
        const props = super.rendererProps;
        if (this.isBooleanQuestion && props.activeActions) {
            props.activeActions = {
                ...props.activeActions,
                create: false,
                delete: false,
            };
            props.allowSelectors = false;
        }
        return props;
    }

    _showSingleAnswerAlert() {
        if (this._warnOpen) {
            return;
        }
        this._warnOpen = true;
        this.dialog.add(
            AlertDialog,
            {
                title: _t("Single Correct Answer Only"),
                body: _t(
                    "Only one correct answer can be selected for Single Choice or True/False questions. Uncheck the existing correct answer first, or change Question Type to 'Multiple Correct Answers'."
                ),
            },
            {
                onClose: () => {
                    this._warnOpen = false;
                },
            }
        );
    }

    _handleDomCheckboxClick(ev) {
        if (!this.isSingleAnswerMode) {
            return;
        }
        const checkbox = ev.target?.closest?.(
            '.o_field_widget[name="option_ids"] td[name="is_correct"] input[type="checkbox"]'
        );
        if (!checkbox || !checkbox.checked) {
            return;
        }
        const list = this.list;
        if (!list) {
            return;
        }
        const rowEl = checkbox.closest("tr");
        const rowId = rowEl?.dataset?.id;
        if (!rowId) {
            return;
        }
        const otherChecked = list.records.some(
            (r) => r.id !== rowId && Boolean(r.data.is_correct)
        );
        if (otherChecked) {
            ev.preventDefault();
            ev.stopPropagation();
            checkbox.checked = false;
            this._showSingleAnswerAlert();
        }
    }

    _hookOptionRecords() {
        const list = this.list;
        if (!list || !list.records) {
            return;
        }
        for (const rec of list.records) {
            if (rec._kmsOptHooked) {
                continue;
            }
            rec._kmsOptHooked = true;
            const origUpdate = rec.update.bind(rec);
            rec.update = async (changes, ...rest) => {
                if (
                    changes &&
                    Object.prototype.hasOwnProperty.call(changes, "is_correct") &&
                    changes.is_correct &&
                    this.isSingleAnswerMode
                ) {
                    const otherChecked = this.list.records.some(
                        (r) => r !== rec && Boolean(r.data.is_correct)
                    );
                    if (otherChecked) {
                        this._showSingleAnswerAlert();
                        return origUpdate({ ...changes, is_correct: false }, ...rest);
                    }
                }
                return origUpdate(changes, ...rest);
            };
        }
    }
}

export const lmsQuestionOptionsField = {
    ...x2ManyField,
    component: LmsQuestionOptionsField,
};

registry.category("fields").add("lms_question_options", lmsQuestionOptionsField);
