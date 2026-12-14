/** @odoo-module **/

import { Component, useState, onMounted, onWillUnmount } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
import { rpc } from "@web/core/network/rpc";

export class LmsExamIntegrityGuard extends Component {
    static template = "bunna_kms_lms.LmsExamIntegrityGuard";
    static props = {
        ...standardFieldProps,
    };

    setup() {
        this.triggered = false;
        this.state = useState({
            fullscreen: Boolean(document.fullscreenElement),
            warning: "",
        });
        this._onVisibility = this._handleVisibilityChange.bind(this);
        this._onBlur = this._handleWindowBlur.bind(this);
        this._onCopyCut = this._handleCopyAttempt.bind(this);
        this._onContext = this._handleContextMenu.bind(this);
        this._onKeyDown = this._handleKeyDown.bind(this);
        this._onFsChange = () => {
            this.state.fullscreen = Boolean(document.fullscreenElement);
        };

        onMounted(() => {
            if (this.isActiveGuard) {
                document.addEventListener("visibilitychange", this._onVisibility);
                window.addEventListener("blur", this._onBlur);
                document.addEventListener("copy", this._onCopyCut, true);
                document.addEventListener("cut", this._onCopyCut, true);
                document.addEventListener("contextmenu", this._onContext, true);
                document.addEventListener("keydown", this._onKeyDown, true);
                document.addEventListener("fullscreenchange", this._onFsChange);
                document.body.classList.add("o_lms_exam_no_select");
            }
        });
        onWillUnmount(() => {
            document.removeEventListener("visibilitychange", this._onVisibility);
            window.removeEventListener("blur", this._onBlur);
            document.removeEventListener("copy", this._onCopyCut, true);
            document.removeEventListener("cut", this._onCopyCut, true);
            document.removeEventListener("contextmenu", this._onContext, true);
            document.removeEventListener("keydown", this._onKeyDown, true);
            document.removeEventListener("fullscreenchange", this._onFsChange);
            document.body.classList.remove("o_lms_exam_no_select");
        });
    }

    get isActiveGuard() {
        const data = this.props.record.data;
        return Boolean(
            data.state === "in_progress" &&
            data.enforce_integrity_controls &&
            data.integrity_acknowledged &&
            this.props.record.resId
        );
    }

    enterFullscreen() {
        if (document.documentElement.requestFullscreen) {
            document.documentElement.requestFullscreen().catch(() => {});
        }
    }

    _handleVisibilityChange() {
        if (document.hidden) {
            this._reportViolation("tab_switch");
        }
    }

    _handleWindowBlur() {
        this._reportViolation("window_blur");
    }

    _handleCopyAttempt(ev) {
        ev.preventDefault();
        this._reportViolation("copy_attempt");
    }

    _handleContextMenu(ev) {
        ev.preventDefault();
        this._reportViolation("right_click");
    }

    _handleKeyDown(ev) {
        const key = (ev.key || "").toLowerCase();
        if (
            ev.key === "PrintScreen" ||
            ((ev.ctrlKey || ev.metaKey) && ["c", "x", "p", "s", "u"].includes(key))
        ) {
            ev.preventDefault();
            this._reportViolation("copy_attempt");
        }
    }

    async _reportViolation(violationType) {
        if (!this.isActiveGuard || this.triggered) {
            return;
        }
        this.triggered = true;
        this.state.warning = `Integrity violation (${violationType}) detected. Terminating attempt...`;
        try {
            await rpc("/lms/assessment/violation", {
                attempt_id: this.props.record.resId,
                violation_type: violationType,
                device_info: navigator.userAgent || "",
            });
            await this.props.record.model.root.load();
        } catch (_e) {
            // Best-effort server reporting
        }
    }
}

export const lmsExamIntegrityGuard = {
    component: LmsExamIntegrityGuard,
    supportedTypes: ["boolean"],
};

registry.category("fields").add("lms_exam_guard", lmsExamIntegrityGuard);
