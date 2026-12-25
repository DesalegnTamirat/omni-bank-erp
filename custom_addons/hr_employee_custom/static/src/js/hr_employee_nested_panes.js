/**
 * Backend JS handler for HR Employee nested menu & history panes (CSP compliant).
 */
(function () {
    if (window.__hrEmployeeNestedPanesInit) return;
    window.__hrEmployeeNestedPanesInit = true;

    window.switchNestedPane = function (element, paneId) {
        if (!element || !element.parentNode) return;
        var items = element.parentNode.getElementsByClassName('vertical_menu_item');
        for (var i = 0; i < items.length; i++) {
            items[i].classList.remove('active');
        }
        element.classList.add('active');

        var panes = element.parentNode.parentNode
            ? element.parentNode.parentNode.getElementsByClassName('custom_nested_pane')
            : [];
        for (var j = 0; j < panes.length; j++) {
            panes[j].classList.add('d-none');
        }
        var target = document.getElementById(paneId);
        if (target) {
            target.classList.remove('d-none');
        }
    };

    window.switchHistoryPane = function (element, paneId) {
        if (!element || !element.parentNode) return;
        var items = element.parentNode.getElementsByClassName('history_menu_item');
        for (var i = 0; i < items.length; i++) {
            items[i].classList.remove('active');
        }
        element.classList.add('active');

        var panes = element.parentNode.parentNode
            ? element.parentNode.parentNode.getElementsByClassName('history_pane')
            : [];
        for (var j = 0; j < panes.length; j++) {
            panes[j].classList.add('d-none');
        }
        var target = document.getElementById(paneId);
        if (target) {
            target.classList.remove('d-none');
        }
    };

    document.addEventListener('click', function (ev) {
        var item = ev.target && ev.target.closest ? ev.target.closest('.js-switch-nested-pane') : null;
        if (item) {
            var paneId = item.getAttribute('data-pane-target');
            if (paneId) window.switchNestedPane(item, paneId);
            return;
        }
        var histItem = ev.target && ev.target.closest ? ev.target.closest('.js-switch-history-pane') : null;
        if (histItem) {
            var hpaneId = histItem.getAttribute('data-pane-target');
            if (hpaneId) window.switchHistoryPane(histItem, hpaneId);
        }
    });
})();
