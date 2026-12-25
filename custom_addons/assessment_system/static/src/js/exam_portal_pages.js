/**
 * External JS handler for Assessment Waiting Room & Interrupted Exam pages.
 * Replaces inline <script> blocks and inline onclick/onchange attributes for CSP compliance.
 */
document.addEventListener("DOMContentLoaded", () => {
    // 1. Reload buttons (Waiting Room + Interrupted page)
    document.querySelectorAll(".js-exam-reload").forEach((btn) => {
        btn.addEventListener("click", () => {
            window.location.reload();
        });
    });

    // 2. Waiting room Target Hiring Work Unit selector
    const workUnitSelect = document.getElementById("target_work_unit_select");
    if (workUnitSelect) {
        workUnitSelect.addEventListener("change", () => {
            const unitId = workUnitSelect.value;
            const token = workUnitSelect.dataset.accessToken;
            if (!unitId || !token) return;

            const feedback = document.getElementById("target_work_unit_feedback");
            const feedbackText = document.getElementById("target_work_unit_feedback_text");
            workUnitSelect.disabled = true;

            fetch(`/exam/session/${encodeURIComponent(token)}/update_target_work_unit`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    jsonrpc: "2.0",
                    method: "call",
                    params: {
                        target_work_unit_id: parseInt(unitId, 10),
                    },
                    id: Date.now(),
                }),
            })
                .then((r) => r.json())
                .then((data) => {
                    workUnitSelect.disabled = false;
                    const res = data.result || {};
                    if (res.status === "success") {
                        if (feedback && feedbackText) {
                            feedback.className = "small mt-1 text-success fw-bold";
                            feedbackText.innerText = "Hiring Work Unit updated to: " + res.work_unit_name;
                            setTimeout(() => {
                                feedback.className = "small mt-1 text-success fw-bold d-none";
                            }, 5000);
                        }
                    } else if (feedback && feedbackText) {
                        feedback.className = "small mt-1 text-danger fw-bold";
                        feedbackText.innerText = res.message || "Failed to update work unit.";
                    }
                })
                .catch(() => {
                    workUnitSelect.disabled = false;
                    if (feedback && feedbackText) {
                        feedback.className = "small mt-1 text-danger fw-bold";
                        feedbackText.innerText = "Network error while updating work unit.";
                    }
                });
        });
    }

    // 3. Waiting room live countdown timer
    const countdownContainer = document.getElementById("countdownContainer");
    const startTimeIso = countdownContainer ? countdownContainer.dataset.startTimeIso : "";
    if (countdownContainer && startTimeIso) {
        const targetTime = new Date(startTimeIso).getTime();
        const cdHours = document.getElementById("cd-hours");
        const cdMinutes = document.getElementById("cd-minutes");
        const cdSeconds = document.getElementById("cd-seconds");
        const cdStatus = document.getElementById("countdownStatus");

        const updateCountdown = () => {
            const now = Date.now();
            const diff = targetTime - now;

            if (diff <= 0) {
                if (cdHours) cdHours.innerText = "00";
                if (cdMinutes) cdMinutes.innerText = "00";
                if (cdSeconds) cdSeconds.innerText = "00";
                if (cdStatus) {
                    cdStatus.textContent = "";
                    const span = document.createElement("span");
                    span.className = "text-success fw-bold";
                    const icon = document.createElement("i");
                    icon.className = "fa-solid fa-check-circle me-1";
                    span.appendChild(icon);
                    span.appendChild(document.createTextNode("Exam session is starting now! Loading exam questions..."));
                    cdStatus.appendChild(span);
                }
                setTimeout(() => {
                    window.location.reload();
                }, 1500);
                return;
            }

            const hours = Math.floor(diff / (1000 * 60 * 60));
            const minutes = Math.floor((diff % (1000 * 60 * 60)) / (1000 * 60));
            const seconds = Math.floor((diff % (1000 * 60)) / 1000);

            if (cdHours) cdHours.innerText = String(hours).padStart(2, "0");
            if (cdMinutes) cdMinutes.innerText = String(minutes).padStart(2, "0");
            if (cdSeconds) cdSeconds.innerText = String(seconds).padStart(2, "0");
        };

        updateCountdown();
        setInterval(updateCountdown, 1000);
    }
});
