(function () {
    'use strict';

    document.addEventListener('contextmenu', function (e) {
        e.preventDefault();
    });

    document.addEventListener('keydown', function (e) {
        if ((e.ctrlKey || e.metaKey) && ['s', 'p', 'u', 'c'].includes((e.key || '').toLowerCase())) {
            e.preventDefault();
        }
    });
})();
