/**
 * Standalone JS for Internal/Transfer Offer Acceptance Portal Page (CSP compliant).
 */
document.addEventListener('DOMContentLoaded', function () {
    document.querySelectorAll('.js-confirm-submit').forEach(function (form) {
        form.addEventListener('submit', function (e) {
            var msg = form.getAttribute('data-confirm-msg') || 'Are you sure?';
            if (!window.confirm(msg)) {
                e.preventDefault();
            }
        });
    });

    var openBtn = document.querySelector('.js-open-decline-modal');
    var closeBtn = document.querySelector('.js-close-decline-modal');
    var modal = document.getElementById('declineModal');
    if (openBtn && modal) {
        openBtn.addEventListener('click', function () {
            modal.style.display = 'flex';
        });
    }
    if (closeBtn && modal) {
        closeBtn.addEventListener('click', function () {
            modal.style.display = 'none';
        });
    }
});
