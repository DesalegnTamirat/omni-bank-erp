/** @odoo-module **/

import { Component, markup, useState, onWillStart, onMounted, onPatched, onWillUnmount } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { rpc } from "@web/core/network/rpc";

export class LmsExamRunner extends Component {
    static template = "bunna_kms_lms.LmsExamRunner";

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");

        const params = (this.props.action && this.props.action.params) || {};
        const ctx = (this.props.action && this.props.action.context) || {};
        this.attemptId = params.attempt_id || ctx.default_attempt_id || (this.props.action && this.props.action.res_id) || ctx.active_id;

        this.state = useState({
            loading: true,
            busy: false,
            savingAnswer: false,
            confirmSubmit: false,
            data: null,
            currentIndex: 0,
            remainingSeconds: 0,
            fullscreen: Boolean(document.fullscreenElement),
            appealComment: "",
        });

        this._guardAttached = false;
        this._violationTriggered = false;
        this._leavingIntentionally = false;
        this._autoSubmitCalled = false;
        this._redirectTimer = null;

        this._onVisibility = () => {
            if (document.hidden) {
                this._reportViolation("tab_switch");
            }
        };
        this._onBlur = () => this._reportViolation("window_blur");
        this._onPopState = () => this._reportViolation("navigation_leave");
        this._onPageHide = () => {
            if (this.isActiveIntegrityGuard && !this._violationTriggered && !this._leavingIntentionally) {
                this._violationTriggered = true;
                const curQ = this.currentQuestion;
                try {
                    fetch("/lms/assessment/violation", {
                        method: "POST",
                        keepalive: true,
                        headers: { "Content-Type": "application/json" },
                        body: JSON.stringify({
                            jsonrpc: "2.0",
                            method: "call",
                            params: {
                                attempt_id: this.attemptId,
                                violation_type: "navigation_leave",
                                question_id: curQ ? curQ.question_id : false,
                                device_info: navigator.userAgent || "",
                            },
                        }),
                    });
                } catch (_e) {}
            }
        };
        this._onCopyCut = (ev) => {
            ev.preventDefault();
            this._reportViolation("copy_attempt");
        };
        this._onContext = (ev) => {
            ev.preventDefault();
            this._reportViolation("right_click");
        };
        this._onKeyDown = (ev) => {
            const key = (ev.key || "").toLowerCase();
            if (
                ev.key === "PrintScreen" ||
                ((ev.ctrlKey || ev.metaKey) && ["c", "x", "p", "s", "u"].includes(key))
            ) {
                ev.preventDefault();
                this._reportViolation("copy_attempt");
            }
        };
        this._onFsChange = () => {
            this.state.fullscreen = Boolean(document.fullscreenElement);
        };

        onWillStart(async () => {
            await this.loadWorkspace();
        });

        onMounted(() => {
            this._syncGuardListeners();
            if (this.state.data && this.state.data.state === "in_progress" && this.state.data.integrity_acknowledged) {
                this.enterFullscreen();
            }
            this._timerInterval = setInterval(() => this._tickTimer(), 1000);
        });

        onPatched(() => {
            this._syncGuardListeners();
        });

        onWillUnmount(() => {
            if (this.isActiveIntegrityGuard && !this._violationTriggered && !this._leavingIntentionally) {
                this._reportViolation("navigation_leave", { skipReload: true });
            }
            this._detachGuardListeners();
            if (this._timerInterval) {
                clearInterval(this._timerInterval);
            }
            if (this._redirectTimer) {
                clearTimeout(this._redirectTimer);
                this._redirectTimer = null;
            }
        });
    }

    get currentQuestion() {
        const qs = (this.state.data && this.state.data.questions) || [];
        return qs[this.state.currentIndex] || null;
    }

    get answeredCount() {
        const qs = (this.state.data && this.state.data.questions) || [];
        return qs.filter((q) => Array.isArray(q.selected_option_ids) && q.selected_option_ids.length > 0).length;
    }

    get formattedRemainingTime() {
        const total = Math.max(0, Math.floor(this.state.remainingSeconds || 0));
        const hrs = Math.floor(total / 3600);
        const mins = Math.floor((total % 3600) / 60);
        const secs = total % 60;
        const pad = (n) => (n < 10 ? `0${n}` : `${n}`);
        return hrs > 0 ? `${hrs}:${pad(mins)}:${pad(secs)}` : `${pad(mins)}:${pad(secs)}`;
    }

    get isActiveIntegrityGuard() {
        const d = this.state.data;
        return Boolean(
            d &&
            d.state === "in_progress" &&
            d.enforce_integrity_controls &&
            d.integrity_acknowledged &&
            this.attemptId
        );
    }

    _syncGuardListeners() {
        if (this.isActiveIntegrityGuard && !this._guardAttached) {
            this._guardAttached = true;
            document.addEventListener("visibilitychange", this._onVisibility);
            window.addEventListener("blur", this._onBlur);
            window.addEventListener("popstate", this._onPopState);
            window.addEventListener("pagehide", this._onPageHide);
            window.addEventListener("beforeunload", this._onPageHide);
            document.addEventListener("copy", this._onCopyCut, true);
            document.addEventListener("cut", this._onCopyCut, true);
            document.addEventListener("contextmenu", this._onContext, true);
            document.addEventListener("keydown", this._onKeyDown, true);
            document.addEventListener("fullscreenchange", this._onFsChange);
            document.body.classList.add("o_lms_exam_no_select");
        } else if (!this.isActiveIntegrityGuard && this._guardAttached) {
            this._detachGuardListeners();
        }
    }

    _detachGuardListeners() {
        if (!this._guardAttached) return;
        this._guardAttached = false;
        document.removeEventListener("visibilitychange", this._onVisibility);
        window.removeEventListener("blur", this._onBlur);
        window.removeEventListener("popstate", this._onPopState);
        window.removeEventListener("pagehide", this._onPageHide);
        window.removeEventListener("beforeunload", this._onPageHide);
        document.removeEventListener("copy", this._onCopyCut, true);
        document.removeEventListener("cut", this._onCopyCut, true);
        document.removeEventListener("contextmenu", this._onContext, true);
        document.removeEventListener("keydown", this._onKeyDown, true);
        document.removeEventListener("fullscreenchange", this._onFsChange);
        document.body.classList.remove("o_lms_exam_no_select");
    }

    _tickTimer() {
        const d = this.state.data;
        if (!d || d.state !== "in_progress" || !d.integrity_acknowledged) return;
        if (this.isActiveIntegrityGuard && !document.hasFocus()) {
            this._reportViolation("window_blur");
            return;
        }
        if (!d.time_limit_minutes) return;
        if (this.state.remainingSeconds > 0) {
            this.state.remainingSeconds -= 1;
        } else if (!this._autoSubmitCalled && !this.state.busy) {
            this._autoSubmitCalled = true;
            this.submitAssessment(true);
        }
    }

    async loadWorkspace() {
        if (!this.attemptId) {
            this.state.loading = false;
            return;
        }
        this.state.loading = true;
        try {
            const data = await this.orm.call("lms.assessment.attempt", "get_exam_workspace_data", [[this.attemptId]]);
            this.state.data = data;
            this.state.remainingSeconds = data.remaining_seconds || 0;
            this.state.appealComment = data.appeal_comment || "";
            if (this.state.currentIndex >= (data.questions || []).length) {
                this.state.currentIndex = 0;
            }
            if (data && data.state !== "in_progress") {
                this.exitFullscreen();
            }
        } finally {
            this.state.loading = false;
        }
    }

    renderHtml(htmlStr) {
        return markup(htmlStr || "");
    }

    enterFullscreen() {
        if (!document.fullscreenElement && document.documentElement.requestFullscreen) {
            document.documentElement.requestFullscreen().catch(() => {});
        }
    }

    exitFullscreen() {
        if (document.fullscreenElement && document.exitFullscreen) {
            document.exitFullscreen().catch(() => {});
        }
    }

    async acknowledgeRules() {
        this.state.busy = true;
        try {
            this.enterFullscreen();
            await this.orm.call("lms.assessment.attempt", "action_acknowledge_integrity", [[this.attemptId]]);
            await this.loadWorkspace();
        } finally {
            this.state.busy = false;
        }
    }

    goToQuestion(idx) {
        const qs = (this.state.data && this.state.data.questions) || [];
        if (idx >= 0 && idx < qs.length) {
            this.state.currentIndex = idx;
            this.state.confirmSubmit = false;
        }
    }

    prevQuestion() {
        if (this.state.currentIndex > 0) {
            this.state.currentIndex -= 1;
            this.state.confirmSubmit = false;
        }
    }

    nextQuestion() {
        const qs = (this.state.data && this.state.data.questions) || [];
        if (this.state.currentIndex < qs.length - 1) {
            this.state.currentIndex += 1;
            this.state.confirmSubmit = false;
        }
    }

    async selectOption(q, optionId) {
        if (!this.state.data || this.state.data.state !== "in_progress") return;
        let nextIds;
        if (q.question_type === "multi") {
            const current = new Set(q.selected_option_ids || []);
            if (current.has(optionId)) {
                current.delete(optionId);
            } else {
                current.add(optionId);
            }
            nextIds = Array.from(current);
        } else {
            nextIds = [optionId];
        }
        q.selected_option_ids = nextIds;
        q.answered = nextIds.length > 0;
        this.state.confirmSubmit = false;

        this.state.savingAnswer = true;
        try {
            await this.orm.call("lms.assessment.attempt", "action_save_player_answer", [
                [this.attemptId],
                q.answer_id,
                nextIds,
            ]);
        } finally {
            this.state.savingAnswer = false;
        }
    }

    cancelSubmitConfirm() {
        this.state.confirmSubmit = false;
    }

    async submitAssessment(force = false) {
        const total = (this.state.data && this.state.data.questions && this.state.data.questions.length) || 0;
        if (!force && this.answeredCount < total && !this.state.confirmSubmit) {
            this.state.confirmSubmit = true;
            return;
        }
        this.state.confirmSubmit = false;
        this.state.busy = true;
        try {
            this._leavingIntentionally = true;
            this._detachGuardListeners();
            await this.orm.call("lms.assessment.attempt", "action_submit_answers", [[this.attemptId]], {
                timed_out: Boolean(force && this.state.remainingSeconds <= 0),
            });
            this.exitFullscreen();
            await this.loadWorkspace();
            const d = this.state.data;
            if (d && d.post_fail_action === "retake") {
                this.notification.add(
                    `You scored ${d.score_percentage}% (Pass mark: ${d.passing_score_percentage}%). Click 'Retake Assessment' when you are ready (${d.attempts_remaining} attempt(s) left).`,
                    { type: "warning" }
                );
            } else if (d && d.post_fail_action === "restart_course") {
                this.notification.add(
                    `You scored ${d.score_percentage}% (Pass mark: ${d.passing_score_percentage}%). All ${d.max_attempts} attempt(s) are used. Course flagged as Not Taken to restart fresh (your initial Pre-Assessment result is kept).`,
                    { type: "danger" }
                );
            } else {
                this.notification.add("Assessment submitted successfully.", { type: "success" });
            }
        } finally {
            this.state.busy = false;
        }
    }

    _scheduleRedirect(fn, delayMs) {
        if (this._redirectTimer) {
            clearTimeout(this._redirectTimer);
        }
        this._redirectTimer = setTimeout(() => {
            this._redirectTimer = null;
            fn();
        }, delayMs);
    }

    async retakeAssessment() {
        if (!this.state.data || !this.state.data.assessment_id || this.state.busy) {
            return;
        }
        if (this._redirectTimer) {
            clearTimeout(this._redirectTimer);
            this._redirectTimer = null;
        }
        this.state.busy = true;
        try {
            this.enterFullscreen();
            const act = await this.orm.call("lms.assessment", "action_start_exam", [[this.state.data.assessment_id]]);
            if (act && act.res_id) {
                this.attemptId = act.res_id;
                this.state.currentIndex = 0;
                this.state.confirmSubmit = false;
                this._autoSubmitCalled = false;
                this._violationTriggered = false;
                this._leavingIntentionally = false;
                await this.loadWorkspace();
            } else if (act && act.type) {
                await this.action.doAction(act);
            }
        } finally {
            this.state.busy = false;
        }
    }

    async submitAppeal() {
        if (this.state.busy || (this.state.data && this.state.data.appeal_submitted)) {
            return;
        }
        this.state.busy = true;
        try {
            const act = await this.orm.call("lms.assessment.attempt", "action_submit_player_appeal", [
                [this.attemptId],
                this.state.appealComment,
            ]);
            if (this.state.data) {
                this.state.data.appeal_submitted = true;
            }
            this.notification.add("Your explanation has been submitted to HR for review.", { type: "success" });
            this._detachGuardListeners();
            await this.action.doAction(act && act.type ? act : "bunna_kms_lms.action_lms_hub_client", {
                clearBreadcrumbs: true,
            });
        } finally {
            this.state.busy = false;
        }
    }

    async backToHub() {
        this._leavingIntentionally = true;
        this._detachGuardListeners();
        await this.action.doAction("bunna_kms_lms.action_lms_hub_client", { clearBreadcrumbs: true });
    }

    async openCourseFeedback() {
        if (!this.state.data || !this.state.data.enrollment_id || this.state.busy) {
            return;
        }
        this._leavingIntentionally = true;
        this._detachGuardListeners();
        await this.action.doAction({
            type: "ir.actions.client",
            tag: "bunna_lms_course_player",
            name: this.state.data.course_name || "Course Feedback",
            context: { default_enrollment_id: this.state.data.enrollment_id },
            params: { enrollment_id: this.state.data.enrollment_id, open_feedback: true },
        });
    }

    async backToCourse() {
        this._leavingIntentionally = true;
        this._detachGuardListeners();
        const act = await this.orm.call("lms.assessment.attempt", "action_back_to_course", [[this.attemptId]]);
        if (act) {
            await this.action.doAction(act);
        }
    }

    async _reportViolation(violationType, opts = {}) {
        if (!this.isActiveIntegrityGuard || this._violationTriggered) {
            return;
        }
        this._violationTriggered = true;
        this._detachGuardListeners();
        try {
            const curQ = this.currentQuestion;
            await rpc("/lms/assessment/violation", {
                attempt_id: this.attemptId,
                violation_type: violationType,
                question_id: curQ ? curQ.question_id : false,
                device_info: navigator.userAgent || "",
            });
            if (!opts.skipReload) {
                await this.loadWorkspace();
            }
        } catch (_e) {
            if (!opts.skipReload) {
                await this.loadWorkspace();
            }
        }
    }
}

registry.category("actions").add("bunna_lms_exam_runner", LmsExamRunner);
