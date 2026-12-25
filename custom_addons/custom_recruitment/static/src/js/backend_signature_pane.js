/**
 * External JS listener for backend employee nested-pane menu clicks (CSP compliant).
 */
(function () {
    if (window.__customRecBackendPaneInit) return;
    window.__customRecBackendPaneInit = true;

    document.addEventListener('click', function (ev) {
        var item = ev.target && ev.target.closest ? ev.target.closest('.js-switch-nested-pane') : null;
        if (!item) return;
        var paneId = item.getAttribute('data-pane-target');
        if (paneId && typeof window.switchNestedPane === 'function') {
            window.switchNestedPane(item, paneId);
        }
    });
})();
