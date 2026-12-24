/** @odoo-module **/

import { Component, useRef, useState, onMounted, onWillUnmount } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { standardFieldProps } from "@web/views/fields/standard_field_props";
import { rpc } from "@web/core/network/rpc";
import { session } from "@web/session";

export class LmsVideoPlayerField extends Component {
    static template = "bunna_kms_lms.LmsVideoPlayerField";
    static props = {
        ...standardFieldProps,
    };

    setup() {
        this.playerContainerRef = useRef("playerContainer");
        this.videoRef = useRef("videoEl");
        this.syncTimer = null;
        this.state = useState({
            quality: "720p",
            maxWatched: this.getInitialMaxSeconds(),
            warning: "",
            progressPct: 0,
            vidPaused: true,
            vidMuted: false,
            isFullscreen: false,
            vidCurPct: 0,
            vidMaxPct: 0,
            vidTimeLabel: "0:00 / 0:00",
        });

        this._lastWallMs = Date.now();
        this._onFullscreenChange = () => {
            const container = this.playerContainerRef.el;
            this.state.isFullscreen = Boolean(document.fullscreenElement && container && document.fullscreenElement === container);
        };
        onMounted(() => {
            document.addEventListener("fullscreenchange", this._onFullscreenChange);
            this.syncTimer = setInterval(() => this.syncProgress(false), 5000);
            this._rateInterval = setInterval(() => {
                this.onRateChange();
                this._refreshVideoUi();
            }, 250);
        });
        onWillUnmount(() => {
            document.removeEventListener("fullscreenchange", this._onFullscreenChange);
            if (this.syncTimer) {
                clearInterval(this.syncTimer);
            }
            if (this._rateInterval) {
                clearInterval(this._rateInterval);
            }
        });
    }

    get videoId() {
        const val = this.props.record.data[this.props.name];
        if (!val) {
            return this.props.record.resModel === "lms.video.asset" ? this.props.record.resId : false;
        }
        return Array.isArray(val) ? val[0] : (val.id || val);
    }

    get enrollmentId() {
        return this.props.record.resModel === "lms.enrollment" ? this.props.record.resId : false;
    }

    get lessonId() {
        const lessonVal = this.props.record.data.current_lesson_id;
        return lessonVal ? (Array.isArray(lessonVal) ? lessonVal[0] : lessonVal.id) : false;
    }

    getInitialMaxSeconds() {
        return Number(this.props.record.data.max_watched_seconds || this.props.record.data.last_video_seconds || 0);
    }

    get streamUrl() {
        if (!this.videoId) {
            return "";
        }
        return `/lms/video/stream/${this.videoId}?quality=${encodeURIComponent(this.state.quality)}`;
    }

    get watermarkLabel() {
        const userName = session.name || "Authorized User";
        const compName = (session.user_companies && session.user_companies.allowed_companies &&
            Object.values(session.user_companies.allowed_companies)[0]?.name) || "KMS & LMS";
        return `${compName} | ${userName} | Protected Training Content`;
    }

    _fmtSec(sec) {
        const s = Math.max(0, Math.floor(sec || 0));
        const m = Math.floor(s / 60);
        const r = s % 60;
        return `${m}:${r < 10 ? "0" : ""}${r}`;
    }

    _refreshVideoUi() {
        const el = this.videoRef.el;
        if (!el) return;
        const dur = el.duration || 0;
        const cur = el.currentTime || 0;
        this.state.vidPaused = Boolean(el.paused);
        this.state.vidMuted = Boolean(el.muted);
        this.state.vidTimeLabel = `${this._fmtSec(cur)} / ${this._fmtSec(dur)}`;
        if (dur > 0) {
            this.state.vidCurPct = Math.min(100, Math.round((cur / dur) * 100));
            this.state.vidMaxPct = Math.min(100, Math.round((Math.max(this.state.maxWatched, cur) / dur) * 100));
        }
    }

    onTogglePlay() {
        const el = this.videoRef.el;
        if (!el) return;
        if (el.paused) {
            el.play().catch(() => {});
        } else {
            el.pause();
        }
        this._refreshVideoUi();
    }

    onRewind10() {
        const el = this.videoRef.el;
        if (!el) return;
        el.currentTime = Math.max(0, (el.currentTime || 0) - 10);
        this._lastWallMs = Date.now();
        this._refreshVideoUi();
    }

    onToggleMute() {
        const el = this.videoRef.el;
        if (!el) return;
        el.muted = !el.muted;
        this._refreshVideoUi();
    }

    onToggleFullscreen() {
        const container = this.playerContainerRef.el || this.videoRef.el;
        if (!container) return;
        if (document.fullscreenElement) {
            document.exitFullscreen().catch(() => {});
        } else if (container.requestFullscreen) {
            container.requestFullscreen().catch(() => {});
        }
    }

    onSeekTrackClick(ev) {
        const el = this.videoRef.el;
        if (!el || !el.duration) return;
        const rect = ev.currentTarget.getBoundingClientRect();
        const pct = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
        const target = pct * el.duration;
        if (target <= this.state.maxWatched) {
            el.currentTime = target;
            this._lastWallMs = Date.now();
            this._refreshVideoUi();
        } else {
            this.state.warning = "Skipping forward is disabled. Normal sequential streaming is enforced.";
        }
    }

    onPlay() {
        this._lastWallMs = Date.now();
        this.onRateChange();
        this._refreshVideoUi();
    }

    onLoadedMetadata() {
        const el = this.videoRef.el;
        this._lastWallMs = Date.now();
        const resumeAt = Number(this.props.record.data.last_video_seconds || 0);
        if (el && resumeAt > 0 && resumeAt < (el.duration || resumeAt + 1)) {
            el.currentTime = resumeAt;
        }
        this._refreshVideoUi();
    }

    onRateChange() {
        const el = this.videoRef.el;
        if (!el) {
            return;
        }
        if (el.playbackRate !== 1.0) {
            el.playbackRate = 1.0;
            this.state.warning = "Fast-forward playback speed is disabled. Normal 1x streaming enforced.";
        }
        if (el.defaultPlaybackRate !== 1.0) {
            el.defaultPlaybackRate = 1.0;
        }
    }

    onSeeking() {
        const el = this.videoRef.el;
        if (!el) {
            return;
        }
        const limit = Math.max(this.state.maxWatched, this.getInitialMaxSeconds()) + 0.5;
        if (el.currentTime > limit) {
            el.currentTime = this.state.maxWatched;
            this.state.warning = "Skipping forward is disabled. Normal sequential streaming is enforced.";
        }
    }

    onTimeUpdate() {
        const el = this.videoRef.el;
        if (!el) {
            return;
        }
        this.onRateChange();
        const now = Date.now();
        const elapsedSec = Math.max(0.0, (now - (this._lastWallMs || now)) / 1000.0);
        this._lastWallMs = now;
        const cur = Math.floor(el.currentTime || 0);
        if (el.currentTime > Math.max(this.state.maxWatched, this.getInitialMaxSeconds()) + Math.min(1.25, elapsedSec + 0.5)) {
            el.currentTime = this.state.maxWatched;
            this.state.warning = "Skipping forward is disabled. Normal sequential streaming is enforced.";
            return;
        }
        if (el.currentTime > this.state.maxWatched) {
            this.state.maxWatched = el.currentTime;
            this.state.warning = "";
        }
        if (el.duration > 0) {
            this.state.progressPct = Math.min(100, Math.round((cur / el.duration) * 100));
        }
        this._refreshVideoUi();
    }

    async syncProgress(completed = false) {
        const el = this.videoRef.el;
        if (!el || !this.enrollmentId || !this.lessonId) {
            return;
        }
        try {
            const res = await rpc("/lms/lesson/progress", {
                enrollment_id: this.enrollmentId,
                lesson_id: this.lessonId,
                current_seconds: Math.floor(el.currentTime || 0),
                completed: Boolean(completed),
            });
            if (res && res.blocked_skip) {
                el.currentTime = Number(res.max_watched_seconds || 0);
                this.state.warning = res.error || "Fast-forward blocked by server policy.";
            } else if (res && res.ok && completed) {
                await this.props.record.model.root.load();
            }
        } catch (_err) {
            // Ignore transient network errors during periodic sync
        }
    }

    onPause() {
        this._refreshVideoUi();
        this.syncProgress(false);
    }

    onEnded() {
        this.syncProgress(true);
    }

    onChangeQuality(ev) {
        const el = this.videoRef.el;
        const pos = el ? el.currentTime : 0;
        const wasPlaying = el ? !el.paused : false;
        this.state.quality = ev.target.value;
        setTimeout(() => {
            const updated = this.videoRef.el;
            if (updated) {
                updated.load();
                updated.currentTime = pos;
                if (wasPlaying) {
                    updated.play().catch(() => {});
                }
            }
        }, 50);
    }
}

export const lmsVideoPlayerField = {
    component: LmsVideoPlayerField,
    supportedTypes: ["many2one"],
};

registry.category("fields").add("lms_video_player", lmsVideoPlayerField);
