(function () {
    'use strict';

    document.addEventListener('contextmenu', function (e) {
        e.preventDefault();
    });

    var vid = document.getElementById('kmsStreamVideo');
    if (!vid) return;

    var warn = document.getElementById('kmsSkipWarn');
    var badge = document.getElementById('kmsResumeBadge');
    var btnPlay = document.getElementById('kmsBtnPlay');
    var btnRew = document.getElementById('kmsBtnRew');
    var track = document.getElementById('kmsTrack');
    var trackMax = document.getElementById('kmsTrackMax');
    var trackCur = document.getElementById('kmsTrackCur');
    var timeLbl = document.getElementById('kmsTime');
    var btnMute = document.getElementById('kmsBtnMute');
    var btnFs = document.getElementById('kmsBtnFs');

    var videoId = Number(vid.dataset.videoId || 0);
    var enforceAntiSkip = vid.dataset.antiSkip === 'true';
    var maxWatched = parseFloat(vid.dataset.maxWatched || '0') || 0;
    var resumeAt = parseFloat(vid.dataset.resumeAt || '0') || 0;
    var csrfToken = vid.dataset.csrfToken || '';
    var resumed = false;
    var lastSavedAt = 0;
    var lastWallMs = Date.now();

    function fmt(sec) {
        sec = Math.max(0, Math.floor(sec || 0));
        var m = Math.floor(sec / 60);
        var s = sec % 60;
        return m + ':' + (s < 10 ? '0' : '') + s;
    }

    function refreshUi() {
        var dur = vid.duration || 0;
        var cur = vid.currentTime || 0;
        if (btnPlay) btnPlay.textContent = vid.paused ? '▶ Play' : '⏸ Pause';
        if (btnMute) btnMute.textContent = vid.muted ? '🔇' : '🔊';
        if (timeLbl) timeLbl.textContent = fmt(cur) + ' / ' + fmt(dur);
        if (dur > 0) {
            if (trackMax) trackMax.style.width = Math.min(100, (Math.max(maxWatched, cur) / dur) * 100) + '%';
            if (trackCur) trackCur.style.width = Math.min(100, (cur / dur) * 100) + '%';
        }
    }

    function showWarn(msg) {
        if (!warn) return;
        warn.textContent = msg;
        warn.style.display = 'block';
        clearTimeout(warn._t);
        warn._t = setTimeout(function () {
            warn.style.display = 'none';
        }, 3500);
    }

    function lockRate() {
        if (!enforceAntiSkip) return;
        if (vid.playbackRate !== 1.0) {
            vid.playbackRate = 1.0;
            showWarn('Fast-forward playback speed is disabled. Normal 1x streaming enforced.');
        }
        if (vid.defaultPlaybackRate !== 1.0) {
            vid.defaultPlaybackRate = 1.0;
        }
    }

    function clampForward() {
        if (!enforceAntiSkip) return false;
        if (vid.currentTime > maxWatched + 0.5) {
            vid.currentTime = maxWatched;
            showWarn('Skipping forward is disabled. Please watch the video sequentially.');
            refreshUi();
            return true;
        }
        return false;
    }

    function applyResume() {
        if (resumed) return;
        resumed = true;
        lastWallMs = Date.now();
        if (resumeAt > 0 && (!vid.duration || resumeAt < vid.duration - 1.0)) {
            try {
                vid.currentTime = resumeAt;
                if (badge) {
                    badge.textContent = 'Resumed at ' + fmt(resumeAt);
                    badge.style.display = 'inline-block';
                }
            } catch (_e) {
                // Ignore seek error before metadata settles
            }
        }
        refreshUi();
    }

    function saveProgress(useBeacon) {
        var cur = vid.currentTime || 0;
        if (cur <= 0 && maxWatched <= 0) return;
        var fd = new FormData();
        fd.append('csrf_token', csrfToken);
        fd.append('video_id', String(videoId));
        fd.append('current_seconds', String(cur));
        if (useBeacon && navigator.sendBeacon) {
            navigator.sendBeacon('/kms/video/progress', fd);
            return;
        }
        fetch('/kms/video/progress', {
            method: 'POST',
            body: fd,
            keepalive: true
        }).catch(function () {});
    }

    if (enforceAntiSkip) {
        vid.removeAttribute('controls');
        vid.addEventListener('click', function () {
            if (vid.paused) vid.play().catch(function () {});
            else vid.pause();
        });
        if (btnPlay) {
            btnPlay.addEventListener('click', function () {
                if (vid.paused) vid.play().catch(function () {});
                else vid.pause();
            });
        }
        if (btnRew) {
            btnRew.addEventListener('click', function () {
                vid.currentTime = Math.max(0, (vid.currentTime || 0) - 10);
                lastWallMs = Date.now();
                refreshUi();
            });
        }
        if (btnMute) {
            btnMute.addEventListener('click', function () {
                vid.muted = !vid.muted;
                refreshUi();
            });
        }
        if (btnFs) {
            btnFs.addEventListener('click', function () {
                var box = vid.parentElement;
                if (document.fullscreenElement) {
                    document.exitFullscreen().catch(function () {});
                } else if (box && box.requestFullscreen) {
                    box.requestFullscreen().catch(function () {});
                }
            });
        }
        if (track) {
            track.addEventListener('click', function (ev) {
                if (!vid.duration) return;
                var rect = track.getBoundingClientRect();
                var pct = Math.max(0, Math.min(1, (ev.clientX - rect.left) / rect.width));
                var target = pct * vid.duration;
                if (target <= maxWatched) {
                    vid.currentTime = target;
                    lastWallMs = Date.now();
                    refreshUi();
                } else {
                    showWarn('Skipping forward is disabled. You can only seek within watched sections.');
                }
            });
        }
        document.addEventListener('keydown', function (ev) {
            if (
                ev.key === 'ArrowRight' ||
                ev.key === 'End' ||
                ev.key === 'PageUp' ||
                ev.key === 'PageDown' ||
                ev.key === 'l' ||
                ev.key === 'L' ||
                ev.key === '>' ||
                ev.key === 'MediaFastForward'
            ) {
                ev.preventDefault();
                ev.stopPropagation();
                showWarn('Keyboard fast-forward/skipping is disabled.');
            }
        }, true);
        setInterval(function () {
            lockRate();
            clampForward();
            refreshUi();
        }, 250);
    }

    vid.addEventListener('loadedmetadata', applyResume);
    vid.addEventListener('canplay', function () {
        if (!resumed || (resumeAt > 0 && vid.currentTime < 1 && (!vid.duration || resumeAt < vid.duration - 1.0))) {
            resumed = false;
            applyResume();
        }
        refreshUi();
    }, { once: true });
    vid.addEventListener('ratechange', lockRate);
    vid.addEventListener('play', function () {
        lastWallMs = Date.now();
        lockRate();
        refreshUi();
    });
    vid.addEventListener('pause', function () {
        saveProgress(false);
        refreshUi();
    });
    vid.addEventListener('seeking', clampForward);
    vid.addEventListener('seeked', clampForward);
    vid.addEventListener('timeupdate', function () {
        lockRate();
        var now = Date.now();
        var cur = vid.currentTime || 0;
        var elapsedSec = Math.max(0.0, (now - lastWallMs) / 1000.0);
        lastWallMs = now;
        if (enforceAntiSkip && cur > maxWatched + Math.min(1.25, elapsedSec + 0.5)) {
            vid.currentTime = maxWatched;
            showWarn('Skipping forward is disabled. Please watch the video sequentially.');
            refreshUi();
            return;
        }
        if (cur > maxWatched) {
            maxWatched = cur;
        }
        refreshUi();
        if (now - lastSavedAt >= 4000) {
            lastSavedAt = now;
            saveProgress(false);
        }
    });
    vid.addEventListener('ended', function () {
        saveProgress(false);
        refreshUi();
    });
    window.addEventListener('pagehide', function () {
        saveProgress(true);
    });
    window.addEventListener('beforeunload', function () {
        saveProgress(true);
    });
})();
