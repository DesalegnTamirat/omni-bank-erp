/**
 * Consolidated frontend script for Bunna Custom Web Page & ATS standalone layouts.
 * Replaces inline <script> blocks and inline onsubmit/onclick handlers for CSP compliance.
 */
(function () {
    if (window.__bunnaWebFrontendInit) return;
    window.__bunnaWebFrontendInit = true;

    function ensureBunnaLogo() {
        var brands = document.querySelectorAll('.navbar-brand, .o_header_standard_logo, a.logo');
        brands.forEach(function (brandLink) {
            var img = brandLink.querySelector('img');
            if (!img) {
                brandLink.textContent = '';
                img = document.createElement('img');
                img.src = '/bunna_custom_web_page/static/src/img/bunna_logo.png';
                img.alt = 'Bunna Bank Logo';
                img.className = 'img-fluid';
                img.style.maxHeight = '44px';
                img.style.width = 'auto';
                img.style.objectFit = 'contain';
                brandLink.appendChild(img);
            } else if (img.src.indexOf('bunna_logo.png') === -1) {
                img.src = '/bunna_custom_web_page/static/src/img/bunna_logo.png';
                img.style.maxHeight = '44px';
                img.style.width = 'auto';
                img.style.objectFit = 'contain';
            }
        });
    }

    function ensureSingleJobMenu() {
        ensureBunnaLogo();
        var topMenu = document.getElementById('top_menu') || document.querySelector('.navbar-nav');
        if (!topMenu) return;

        var allItems = Array.from(topMenu.querySelectorAll('li.nav-item'));
        var jobItems = allItems.filter(function (li) {
            var link = li.querySelector('a');
            if (!link) return false;
            var text = link.textContent.trim().toLowerCase();
            var href = (link.getAttribute('href') || '').toLowerCase();
            return text === 'job' || text === 'jobs' || href === '/jobs' || href.indexOf('/jobs') === 0;
        });

        if (jobItems.length === 0) {
            var homeItem = allItems.find(function (li) {
                var link = li.querySelector('a');
                return link && (link.textContent.trim().toLowerCase() === 'home' || link.getAttribute('href') === '/');
            });
            var jobLi = document.createElement('li');
            jobLi.className = 'nav-item';
            jobLi.setAttribute('role', 'presentation');
            var jobLink = document.createElement('a');
            jobLink.setAttribute('role', 'menuitem');
            jobLink.setAttribute('href', '/jobs');
            jobLink.className = 'nav-link';
            var jobSpan = document.createElement('span');
            jobSpan.textContent = 'Job';
            jobLink.appendChild(jobSpan);
            jobLi.appendChild(jobLink);

            if (homeItem && homeItem.nextElementSibling) {
                topMenu.insertBefore(jobLi, homeItem.nextElementSibling);
            } else {
                topMenu.appendChild(jobLi);
            }
        } else if (jobItems.length > 1) {
            var firstLink = jobItems[0].querySelector('a');
            if (firstLink) {
                var firstSpan = firstLink.querySelector('span') || firstLink;
                firstSpan.textContent = 'Job';
            }
            for (var i = 1; i < jobItems.length; i++) {
                jobItems[i].remove();
            }
        } else {
            var singleLink = jobItems[0].querySelector('a');
            if (singleLink) {
                var singleSpan = singleLink.querySelector('span') || singleLink;
                singleSpan.textContent = 'Job';
            }
        }
    }

    function initPortalWrapperViewport() {
        if (!document.querySelector('.bunna-portal-wrapper')) return;
        document.documentElement.style.overflow = 'hidden';
        document.body.style.overflow = 'hidden';
        var wrapwrap = document.getElementById('wrapwrap');
        if (wrapwrap) {
            wrapwrap.style.height = '100vh';
            wrapwrap.style.maxHeight = '100vh';
            wrapwrap.style.overflow = 'hidden';
        }
    }

    function showAlertBox(containerEl, typeClass, extraMarginClass, text) {
        if (!containerEl) return;
        containerEl.textContent = '';
        var div = document.createElement('div');
        div.className = 'alert ' + typeClass + ' small ' + extraMarginClass;
        div.textContent = text;
        containerEl.appendChild(div);
    }

    function callCbsVerificationRpc(params) {
        return fetch('/my/candidate/check_cbs_account', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-Requested-With': 'XMLHttpRequest'
            },
            body: JSON.stringify({
                jsonrpc: '2.0',
                method: 'call',
                params: params || {}
            })
        }).then(function (res) {
            return res.json();
        });
    }

    function initJobsApplyCbsModal() {
        var triggers = document.querySelectorAll('.btn-trigger-bunna-check');
        if (!triggers.length) return;

        var selectedApplyJobId = null;
        var bunnaAutoVerifyState = {
            verified: false,
            inFlight: false,
            data: null
        };

        function showModalVerifiedResult(d, fallbackIdentifier) {
            var setTxt = function (id, val) {
                var el = document.getElementById(id);
                if (el) el.innerText = val;
            };
            setTxt('modalResAcctNo', d.account_number || '');
            setTxt('modalResName', d.name || '');
            setTxt('modalResType', d.account_type || 'Saving Account');
            setTxt('modalResStatus', d.account_status || 'Active');
            setTxt('modalResBranch', d.branch_name || 'BIB Main Branch');
            setTxt('modalResPhone', d.phone || fallbackIdentifier || '');
            var resCard = document.getElementById('modalResultCard');
            if (resCard) resCard.style.display = 'block';
            var noPanel = document.getElementById('modalNoPanel');
            if (noPanel) noPanel.style.display = 'none';

            var applyBtn = document.getElementById('btnModalProceedApply');
            if (applyBtn && selectedApplyJobId) {
                applyBtn.setAttribute('href', '/jobs/apply/' + selectedApplyJobId);
            }
        }

        function performModalPhoneCheck() {
            var autoStatusEl = document.getElementById('modalAutoPhoneStatus');
            var autoAlertEl = document.getElementById('modalAutoPhoneAlert');
            var noPanel = document.getElementById('modalNoPanel');
            var resultCard = document.getElementById('modalResultCard');
            var regPhoneEl = document.getElementById('modalRegisteredPhoneVal');
            var regPhone = regPhoneEl ? regPhoneEl.innerText.trim() : '';

            bunnaAutoVerifyState.inFlight = true;
            if (autoStatusEl) {
                autoStatusEl.classList.remove('d-none');
                autoStatusEl.classList.add('d-flex');
                autoStatusEl.style.display = 'flex';
            }
            if (autoAlertEl) autoAlertEl.textContent = '';
            if (noPanel) noPanel.style.display = 'none';
            if (resultCard) resultCard.style.display = 'none';

            callCbsVerificationRpc({
                use_registered_phone: true,
                verification_mode: 'phone',
                force_recheck: false
            })
                .then(function (result) {
                    bunnaAutoVerifyState.inFlight = false;
                    if (autoStatusEl) {
                        autoStatusEl.classList.remove('d-flex');
                        autoStatusEl.classList.add('d-none');
                        autoStatusEl.style.display = 'none';
                    }

                    var resData = result.result || result;
                    if (resData.success && resData.data) {
                        bunnaAutoVerifyState.verified = true;
                        bunnaAutoVerifyState.data = resData.data;
                        showModalVerifiedResult(resData.data, regPhone);
                        showAlertBox(
                            autoAlertEl,
                            'alert-success',
                            'mt-2 mb-0',
                            resData.message || 'Bunna Bank account verified using your registered phone number!'
                        );
                    } else {
                        var errText = resData.message || 'No Bunna Bank account was found matching your registered mobile phone number.';
                        showAlertBox(autoAlertEl, 'alert-warning', 'mt-2 mb-0', errText);
                        if (noPanel) noPanel.style.display = 'block';
                    }
                })
                .catch(function () {
                    bunnaAutoVerifyState.inFlight = false;
                    if (autoStatusEl) {
                        autoStatusEl.classList.remove('d-flex');
                        autoStatusEl.classList.add('d-none');
                        autoStatusEl.style.display = 'none';
                    }
                    showAlertBox(
                        autoAlertEl,
                        'alert-danger',
                        'mt-2 mb-0',
                        'Unable to verify your registered phone right now. Please try again shortly.'
                    );
                    if (noPanel) noPanel.style.display = 'block';
                });
        }

        triggers.forEach(function (btn) {
            btn.addEventListener('click', function (e) {
                e.preventDefault();
                selectedApplyJobId = this.getAttribute('data-job-id');
                if (bunnaAutoVerifyState.verified && selectedApplyJobId) {
                    window.location.href = '/jobs/apply/' + selectedApplyJobId;
                    return;
                }
                var modalEl = document.getElementById('bunnaAccountModal');
                if (modalEl && window.bootstrap) {
                    var modal = new bootstrap.Modal(modalEl);
                    modal.show();
                    var hasRegPhone = !!document.getElementById('modalRegisteredPhoneVal');
                    if (hasRegPhone && !bunnaAutoVerifyState.inFlight) {
                        performModalPhoneCheck();
                    } else if (!hasRegPhone) {
                        var noPanel = document.getElementById('modalNoPanel');
                        if (noPanel) noPanel.style.display = 'block';
                    }
                }
            });
        });
    }

    function initDashboardLayout() {
        var sidebarBtn = document.getElementById('sidebarToggle');
        if (sidebarBtn) {
            sidebarBtn.addEventListener('click', function (e) {
                e.preventDefault();
                document.body.classList.toggle('sidebar-collapsed');
            });
        }

        var settingsToggle = document.getElementById('settingsToggle');
        var settingsSubmenu = document.getElementById('settingsSubmenu');
        var settingsChevron = document.getElementById('settingsChevron');
        if (settingsToggle && settingsSubmenu) {
            settingsToggle.addEventListener('click', function (e) {
                e.preventDefault();
                if (settingsSubmenu.style.display === 'none' || settingsSubmenu.style.display === '') {
                    settingsSubmenu.style.display = 'block';
                    if (settingsChevron) settingsChevron.className = 'fa fa-chevron-down nav-arrow';
                } else {
                    settingsSubmenu.style.display = 'none';
                    if (settingsChevron) settingsChevron.className = 'fa fa-chevron-right nav-arrow';
                }
            });
        }

        if (sidebarBtn || document.querySelector('.ats-content')) {
            window.addEventListener('pageshow', function (event) {
                var navEntries = window.performance && window.performance.getEntriesByType
                    ? window.performance.getEntriesByType('navigation')
                    : [];
                if (event.persisted || (navEntries[0] && navEntries[0].type === 'back_forward')) {
                    window.location.reload();
                }
            });
        }
    }

    function initCbsRecheckPage() {
        var sec = document.getElementById('recheckSection');
        if (!sec) return;
        if (sec.getAttribute('data-has-bunna') === '1' || sec.getAttribute('data-has-phone') !== '1' || sec.getAttribute('data-phone-checked') === '1') {
            return;
        }

        var statusEl = document.getElementById('pageAutoPhoneStatus');
        var alertArea = document.getElementById('pageAlertArea');
        var noPanel = document.getElementById('pageNoPanel');
        var regPhoneEl = document.getElementById('pageRegisteredPhoneVal');
        var regPhone = regPhoneEl ? regPhoneEl.innerText.trim() : '';

        if (statusEl) {
            statusEl.classList.remove('d-none');
            statusEl.classList.add('d-flex');
            statusEl.style.display = 'flex';
        }
        if (alertArea) alertArea.textContent = '';
        if (noPanel) noPanel.style.display = 'none';

        callCbsVerificationRpc({
            use_registered_phone: true,
            verification_mode: 'phone',
            force_recheck: false
        })
            .then(function (result) {
                if (statusEl) {
                    statusEl.classList.remove('d-flex');
                    statusEl.classList.add('d-none');
                    statusEl.style.display = 'none';
                }
                var resData = result.result || result;
                if (resData.success && resData.data) {
                    var setTxt = function (id, val) {
                        var el = document.getElementById(id);
                        if (el) el.innerText = val;
                    };
                    setTxt('resAcctNo', resData.data.account_number || '');
                    setTxt('resName', resData.data.name || '');
                    setTxt('resType', resData.data.account_type || 'Saving Account');
                    setTxt('resStatus', resData.data.account_status || 'Active');
                    setTxt('resBranch', resData.data.branch_name || 'BIB Main Branch');
                    setTxt('resPhone', resData.data.phone || regPhone || '');
                    var resCard = document.getElementById('pageResultCard');
                    if (resCard) resCard.style.display = 'block';
                    if (noPanel) noPanel.style.display = 'none';
                    var badge = document.getElementById('pageHeaderStatusBadge');
                    if (badge) {
                        badge.className = 'badge bg-success px-3 py-2';
                        badge.textContent = 'Verified';
                    }
                    showAlertBox(
                        alertArea,
                        'alert-success',
                        'mt-2 mb-3',
                        resData.message || 'Account verified using your registered phone number.'
                    );
                } else {
                    showAlertBox(
                        alertArea,
                        'alert-warning',
                        'mt-2 mb-3',
                        resData.message || 'No Bunna Bank account was found matching your registered mobile phone number.'
                    );
                    if (noPanel) noPanel.style.display = 'block';
                }
            })
            .catch(function () {
                if (statusEl) {
                    statusEl.classList.remove('d-flex');
                    statusEl.classList.add('d-none');
                    statusEl.style.display = 'none';
                }
                showAlertBox(
                    alertArea,
                    'alert-danger',
                    'mt-2 mb-3',
                    'Error verifying registered phone number right now. Please try again shortly.'
                );
                if (noPanel) noPanel.style.display = 'block';
            });
    }

    function initPasswordPolicy() {
        function setupPolicy(pwdId, confId, prefix) {
            var pwd = document.getElementById(pwdId);
            var conf = document.getElementById(confId);
            if (!pwd) return;

            var rLen = document.getElementById(prefix + 'rule-length');
            var rUp = document.getElementById(prefix + 'rule-upper');
            var rLow = document.getElementById(prefix + 'rule-lower');
            var rNum = document.getElementById(prefix + 'rule-number');
            var rSpec = document.getElementById(prefix + 'rule-special');
            var rMatch = document.getElementById(prefix + 'rule-match');

            function setRuleState(el, label, ok) {
                if (!el) return;
                el.className = ok ? 'text-success fw-bold' : 'text-muted';
                el.textContent = '';
                var icon = document.createElement('i');
                icon.className = ok ? 'fa fa-check-circle me-1 text-success' : 'fa fa-circle-o me-1';
                el.appendChild(icon);
                el.appendChild(document.createTextNode(' ' + label));
            }

            function validate() {
                var v = pwd.value || '';
                var cv = conf ? (conf.value || '') : '';
                setRuleState(rLen, 'At least 12 characters', v.length >= 12);
                setRuleState(rUp, 'At least 1 uppercase (A-Z)', /[A-Z]/.test(v));
                setRuleState(rLow, 'At least 1 lowercase (a-z)', /[a-z]/.test(v));
                setRuleState(rNum, 'At least 1 number (0-9)', /[0-9]/.test(v));
                setRuleState(rSpec, 'At least 1 special symbol (@$!%*?&)', /[^a-zA-Z0-9\s]/.test(v));
                if (rMatch && conf) {
                    setRuleState(rMatch, 'Passwords match', v.length >= 12 && v === cv);
                }
            }

            pwd.addEventListener('input', validate);
            if (conf) conf.addEventListener('input', validate);
            validate();
        }

        function isPasswordInput(el) {
            if (!el || !el.getAttribute) return false;
            var name = (el.getAttribute('name') || '').toLowerCase();
            var id = (el.getAttribute('id') || '').toLowerCase();
            var type = (el.getAttribute('type') || '').toLowerCase();
            return type === 'password' || name.indexOf('password') !== -1 || id.indexOf('password') !== -1;
        }

        ['paste', 'copy', 'cut', 'drop'].forEach(function (evt) {
            document.addEventListener(evt, function (e) {
                if (isPasswordInput(e.target)) {
                    e.preventDefault();
                    e.stopPropagation();
                    return false;
                }
            }, true);
        });

        document.addEventListener('click', function (e) {
            var btn = e.target && e.target.closest ? e.target.closest('.toggle-pwd-btn') : null;
            if (!btn) return;
            e.preventDefault();
            e.stopPropagation();
            var tid = btn.getAttribute('data-target');
            var inp = document.getElementById(tid);
            if (!inp) return;
            var icon = btn.querySelector('i');
            if (inp.type === 'password') {
                inp.type = 'text';
                if (icon) icon.className = 'fa fa-eye-slash';
            } else {
                inp.type = 'password';
                if (icon) icon.className = 'fa fa-eye';
            }
        });

        setupPolicy('reg_password', 'reg_confirm_password', '');
        setupPolicy('reset_password', 'reset_confirm_password', 'reset-');
        setupPolicy('chg_new_password', 'chg_confirm_password', 'chg-');
    }

    function initConfirmSubmits() {
        document.addEventListener('submit', function (e) {
            var form = e.target;
            if (!form || !form.classList || !form.classList.contains('js-confirm-submit')) return;
            var msg = form.getAttribute('data-confirm-msg') || 'Are you sure you want to continue?';
            if (!window.confirm(msg)) {
                e.preventDefault();
                e.stopPropagation();
            }
        });
    }

    function initAll() {
        ensureBunnaLogo();
        ensureSingleJobMenu();
        initPortalWrapperViewport();
        initJobsApplyCbsModal();
        initDashboardLayout();
        initCbsRecheckPage();
        initPasswordPolicy();
        initConfirmSubmits();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initAll);
    } else {
        initAll();
    }
})();
