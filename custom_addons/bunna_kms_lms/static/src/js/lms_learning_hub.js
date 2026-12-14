/** @odoo-module **/

import { Component, markup, useRef, useState, onWillStart, onWillUnmount } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { rpc } from "@web/core/network/rpc";

export class LmsLearningHub extends Component {
    static template = "bunna_kms_lms.LmsLearningHub";

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.state = useState({
            loading: true,
            activeTab: "courses",
            searchText: "",
            levelFilter: "",
            lbPeriod: "month",
            courses: [],
            myProfile: {},
            leaderboard: [],
            badgeLevels: [],
            overallMaxXp: 0,
            learningCurve: [],
        });
        this.levelOptions = [
            { value: "", label: "All Levels" },
            { value: "beginner", label: "Beginner" },
            { value: "intermediate", label: "Intermediate" },
            { value: "advanced", label: "Advanced" },
            { value: "expert", label: "Expert" },
        ];
        onWillStart(async () => {
            await this.loadHubData();
        });
    }

    async loadHubData() {
        this.state.loading = true;
        try {
            const data = await this.orm.call("lms.course", "get_learner_dashboard_data", []);
            this.state.courses = data.courses || [];
            this.state.myProfile = data.my_profile || {};
            this.state.leaderboard = data.leaderboard || [];
            this.state.badgeLevels = data.badge_levels || [];
            this.state.overallMaxXp = data.overall_max_xp || 0;
            this.state.learningCurve = data.learning_curve || [];
        } finally {
            this.state.loading = false;
        }
    }

    get filteredCourses() {
        const q = (this.state.searchText || "").trim().toLowerCase();
        const lvl = this.state.levelFilter;
        return this.state.courses.filter((c) => {
            if (lvl && c.level !== lvl) return false;
            if (q && !`${c.name} ${c.code} ${c.category}`.toLowerCase().includes(q)) return false;
            return true;
        });
    }

    setTab(tab) {
        this.state.activeTab = tab;
    }

    setLevelFilter(lvl) {
        this.state.levelFilter = lvl;
    }

    async changeLeaderboardPeriod(period) {
        this.state.lbPeriod = period;
        const lb = await this.orm.call("hr.employee", "get_gamification_leaderboard_data", [period]);
        this.state.myProfile = lb.my_profile || this.state.myProfile;
        this.state.leaderboard = lb.leaderboard || [];
        this.state.badgeLevels = lb.badge_levels || [];
        this.state.overallMaxXp = lb.overall_max_xp || 0;
    }

    async openCoursePlayer(courseId) {
        const act = await this.orm.call("lms.course", "action_open_course_player_ui", [[courseId]]);
        if (act) {
            await this.action.doAction(act);
        }
    }
}

registry.category("actions").add("bunna_lms_learning_dashboard", LmsLearningHub);


export class LmsCoursePlayer extends Component {
    static template = "bunna_kms_lms.LmsCoursePlayer";

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.videoRef = useRef("playerVideo");
        const params = (this.props.action && this.props.action.params) || {};
        const ctx = (this.props.action && this.props.action.context) || {};
        this.enrollmentId = params.enrollment_id || ctx.default_enrollment_id || ctx.active_id;
        this.state = useState({
            loading: true,
            data: null,
            showFeedback: false,
            fbStar: 5,
            fbComment: "",
            fbAnswers: {},
            maxWatched: 0,
            vidPaused: true,
            vidMuted: false,
            vidCurPct: 0,
            vidMaxPct: 0,
            vidTimeLabel: "0:00 / 0:00",
        });
        this._lastSyncAt = 0;
        this._lastWallMs = Date.now();

        onWillStart(async () => {
            await this.refreshPlayer();
        });
        this._onPageHide = () => this._sendVideoBeacon();
        window.addEventListener("pagehide", this._onPageHide);
        this._rateInterval = setInterval(() => {
            this.onVideoRateChange();
            this._refreshVideoUi();
        }, 250);
        onWillUnmount(() => {
            this._sendVideoBeacon();
            window.removeEventListener("pagehide", this._onPageHide);
            if (this._rateInterval) {
                clearInterval(this._rateInterval);
            }
        });
    }

    async refreshPlayer() {
        if (!this.enrollmentId) {
            this.state.loading = false;
            return;
        }
        this.state.loading = true;
        try {
            this.state.data = await this.orm.call("lms.enrollment", "get_player_workspace_data", [[this.enrollmentId]]);
            this.state.maxWatched = this.state.data.max_watched_seconds || 0;
        } finally {
            this.state.loading = false;
        }
    }

    async backToHub() {
        await this.action.doAction("bunna_kms_lms.action_lms_hub_client");
    }

    async openCertificate() {
        if (!this.state.data || !this.state.data.certificate_id) return;
        await this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "lms.certificate.record",
            res_id: this.state.data.certificate_id,
            views: [[false, "form"]],
            target: "current",
        });
    }

    async selectLesson(lessonId) {
        const res = await this.orm.call("lms.enrollment", "action_select_player_lesson", [[this.enrollmentId], lessonId]);
        if (res && res.type) {
            await this.action.doAction(res);
            return;
        }
        this.state.showFeedback = false;
        await this.refreshPlayer();
    }

    async completeCurrentChapter() {
        const res = await this.orm.call("lms.enrollment", "action_complete_current_lesson", [[this.enrollmentId]]);
        if (res && res.type) {
            await this.action.doAction(res);
            return;
        }
        this.notification.add("Chapter completed!", { type: "success" });
        await this.refreshPlayer();
    }

    async startAssessment(assessmentId) {
        const act = await this.orm.call("lms.assessment", "action_start_exam", [[assessmentId]]);
        if (act && act.type) {
            await this.action.doAction(act);
        }
    }

    _notifyVideoGuard(msg) {
        const now = Date.now();
        if (!this._lastGuardWarnAt || now - this._lastGuardWarnAt > 2500) {
            this._lastGuardWarnAt = now;
            this.notification.add(msg, { type: "warning" });
        }
    }

    onVideoRateChange() {
        const vid = this.videoRef.el;
        const les = this.state.data && this.state.data.current_lesson;
        if (!vid || !les || les.can_skip) return;
        if (vid.playbackRate !== 1.0) {
            vid.playbackRate = 1.0;
            this._notifyVideoGuard("Fast-forward playback speed is disabled. Normal 1x streaming enforced.");
        }
        if (vid.defaultPlaybackRate !== 1.0) {
            vid.defaultPlaybackRate = 1.0;
        }
    }

    onVideoSeeking() {
        const vid = this.videoRef.el;
        const les = this.state.data && this.state.data.current_lesson;
        if (!vid || !les || les.can_skip) return;
        if (vid.currentTime > this.state.maxWatched + 0.5) {
            vid.currentTime = this.state.maxWatched;
            this._notifyVideoGuard("Skipping forward is disabled on this video lesson.");
            this._refreshVideoUi();
        }
    }

    _fmtSec(sec) {
        const s = Math.max(0, Math.floor(sec || 0));
        const m = Math.floor(s / 60);
        const r = s % 60;
        return `${m}:${r < 10 ? "0" : ""}${r}`;
    }

    _refreshVideoUi() {
        const vid = this.videoRef.el;
        if (!vid) return;
        const dur = vid.duration || 0;
        const cur = vid.currentTime || 0;
        this.state.vidPaused = Boolean(vid.paused);
        this.state.vidMuted = Boolean(vid.muted);
        this.state.vidTimeLabel = `${this._fmtSec(cur)} / ${this._fmtSec(dur)}`;
        if (dur > 0) {
            this.state.vidCurPct = Math.min(100, Math.round((cur / dur) * 100));
            this.state.vidMaxPct = Math.min(100, Math.round((Math.max(this.state.maxWatched, cur) / dur) * 100));
        }
    }

    onTogglePlay() {
        const vid = this.videoRef.el;
        const les = this.state.data && this.state.data.current_lesson;
        if (!vid || (les && les.can_skip)) return;
        if (vid.paused) {
            vid.play().catch(() => {});
        } else {
            vid.pause();
        }
        this._refreshVideoUi();
    }

    onRewind10() {
        const vid = this.videoRef.el;
        if (!vid) return;
        vid.currentTime = Math.max(0, (vid.currentTime || 0) - 10);
        this._lastWallMs = Date.now();
        this._refreshVideoUi();
    }

    onToggleMute() {
        const vid = this.videoRef.el;
        if (!vid) return;
        vid.muted = !vid.muted;
        this._refreshVideoUi();
    }

    onSeekTrackClick(ev) {
        const vid = this.videoRef.el;
        const les = this.state.data && this.state.data.current_lesson;
        if (!vid || !vid.duration || !les || les.can_skip) return;
        const rect = ev.currentTarget.getBoundingClientRect();
        const pct = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
        const target = pct * vid.duration;
        if (target <= this.state.maxWatched) {
            vid.currentTime = target;
            this._lastWallMs = Date.now();
            this._refreshVideoUi();
        } else {
            this._notifyVideoGuard("Skipping forward is disabled. You can only rewind watched sections.");
        }
    }

    onVideoPlay() {
        this._lastWallMs = Date.now();
        this.onVideoRateChange();
        this._refreshVideoUi();
    }

    _sendVideoBeacon() {
        const vid = this.videoRef.el;
        const les = this.state.data && this.state.data.current_lesson;
        if (!vid || !les || !les.video_asset_id) return;
        const cur = Math.floor(vid.currentTime || 0);
        if (cur <= 0) return;
        const payload = JSON.stringify({
            video_id: les.video_asset_id,
            enrollment_id: this.enrollmentId || 0,
            lesson_id: les.id || 0,
            current_seconds: cur,
        });
        if (navigator.sendBeacon) {
            navigator.sendBeacon("/kms/video/progress", new Blob([payload], { type: "application/json" }));
        }
    }

    onVideoLoadedMetadata() {
        const vid = this.videoRef.el;
        if (!vid || !this.state.data) return;
        this._lastWallMs = Date.now();
        const resumeAt = Number(this.state.data.last_video_seconds || 0);
        const maxWatched = Number(this.state.data.max_watched_seconds || 0);
        this.state.maxWatched = Math.max(this.state.maxWatched || 0, maxWatched, resumeAt);
        if (resumeAt > 0 && (!vid.duration || resumeAt < vid.duration - 1)) {
            vid.currentTime = resumeAt;
        }
        this._refreshVideoUi();
    }

    async onVideoPause() {
        const vid = this.videoRef.el;
        const les = this.state.data && this.state.data.current_lesson;
        this._refreshVideoUi();
        if (!vid || !les) return;
        const sec = Math.floor(vid.currentTime || 0);
        if (this.state.data) {
            this.state.data.last_video_seconds = sec;
        }
        await rpc("/lms/lesson/progress", {
            enrollment_id: this.enrollmentId,
            lesson_id: les.id,
            current_seconds: sec,
            completed: false,
        });
    }

    async onVideoTimeUpdate() {
        const vid = this.videoRef.el;
        const les = this.state.data && this.state.data.current_lesson;
        if (!vid || !les) return;
        this.onVideoRateChange();
        const now = Date.now();
        const elapsedSec = Math.max(0.0, (now - (this._lastWallMs || now)) / 1000.0);
        this._lastWallMs = now;
        if (!les.can_skip && vid.currentTime > this.state.maxWatched + Math.min(1.25, elapsedSec + 0.5)) {
            vid.currentTime = this.state.maxWatched;
            this._notifyVideoGuard("Skipping forward is disabled on this video lesson.");
            this._refreshVideoUi();
            return;
        }
        if (vid.currentTime > this.state.maxWatched) {
            this.state.maxWatched = vid.currentTime;
        }
        this._refreshVideoUi();
        if (now - this._lastSyncAt >= 4000) {
            this._lastSyncAt = now;
            await rpc("/lms/lesson/progress", {
                enrollment_id: this.enrollmentId,
                lesson_id: les.id,
                current_seconds: Math.floor(vid.currentTime),
                completed: false,
            });
        }
    }

    async onVideoEnded() {
        const les = this.state.data && this.state.data.current_lesson;
        if (!les) return;
        await rpc("/lms/lesson/progress", {
            enrollment_id: this.enrollmentId,
            lesson_id: les.id,
            current_seconds: Math.floor(this.state.maxWatched),
            completed: true,
        });
        await this.refreshPlayer();
    }

    setFbAnswer(qId, val) {
        this.state.fbAnswers[String(qId)] = val;
    }

    setFbStar(starVal) {
        this.state.fbStar = starVal;
    }

    openFeedbackPanel() {
        this.state.showFeedback = true;
    }

    renderLessonHtml(htmlStr) {
        return markup(htmlStr || "");
    }

    async downloadLessonDocument(docId) {
        if (!docId) return;
        const act = await this.orm.call("kms.document", "action_download_watermarked_file", [[docId]]);
        if (act && act.type) {
            await this.action.doAction(act);
        }
    }

    async submitPlayerFeedback() {
        await this.orm.call("lms.enrollment", "action_submit_player_feedback", [
            [this.enrollmentId],
            this.state.fbStar,
            this.state.fbComment,
            this.state.fbAnswers,
        ]);
        this.notification.add("Thank you! Your rating and feedback have been saved.", { type: "success" });
        this.state.showFeedback = false;
        await this.refreshPlayer();
    }
}

registry.category("actions").add("bunna_lms_course_player", LmsCoursePlayer);

registry.category("actions").add("kms_download_and_close", (env, action) => {
    const url = action.params && action.params.url;
    if (url) {
        const a = document.createElement("a");
        a.href = url;
        a.download = "";
        document.body.appendChild(a);
        a.click();
        a.remove();
    }
    return { type: "ir.actions.act_window_close" };
});
