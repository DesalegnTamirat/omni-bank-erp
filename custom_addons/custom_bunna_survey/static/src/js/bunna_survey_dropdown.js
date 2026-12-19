/** @odoo-module **/

import { registry } from "@web/core/registry";
import { Interaction } from "@web/public/interaction";

/**
 * Single-select dropdown for survey questions (Bunna "Answer Display = Single-Select Dropdown").
 *
 * The template renders a <select> plus the usual hidden radio inputs. The standard Odoo survey
 * form keeps reading the radios (validation, saving, conditional questions), so this interaction
 * only mirrors the <select> choice onto the matching radio and fires a native "change" event.
 */
export class BunnaSurveyDropdown extends Interaction {
    static selector = ".o_bunna_dropdown_wrapper";
    dynamicContent = {
        ".o_bunna_dropdown_select": { "t-on-change": this.onSelectChange },
    };

    onSelectChange(ev) {
        const value = ev.currentTarget.value;
        const radios = this.el.querySelectorAll("input[type='radio'].o_survey_form_choice_item");
        let target = null;
        for (const radio of radios) {
            const match = value !== "" && radio.value === value;
            radio.checked = match;
            if (match) {
                target = radio;
            }
        }
        // "Other" choice: show / hide the free-text box like the standard widget does.
        const commentBox = this.el.querySelector(".o_survey_comment_container");
        const textarea = commentBox && commentBox.querySelector("textarea");
        if (commentBox && textarea && this.el.querySelector(".o_survey_js_form_other_comment")) {
            const isOther = value === "-1";
            commentBox.classList.toggle("d-none", !isOther);
            textarea.disabled = !isOther;
        }
        if (target) {
            target.dispatchEvent(new Event("change", { bubbles: true }));
        }
    }
}

registry
    .category("public.interactions")
    .add("custom_bunna_survey.dropdown", BunnaSurveyDropdown);
