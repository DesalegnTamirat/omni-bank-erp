/**
 * Consolidated frontend script for custom_recruitment ATS Portal & Job Acceptance pages.
 * Replaces inline <script> blocks and inline onclick/onchange handlers for CSP compliance.
 */
(function () {
    if (window.__customRecPortalInit) return;
    window.__customRecPortalInit = true;

    function initWorkunitPreferences() {
        var selects = document.querySelectorAll('.workunit-pref-select');
        if (!selects.length) return;
        var errorBanner = document.getElementById('pref-validation-error');
        var form = document.querySelector('form[action*="/apply"]');

        function updateOptions() {
            var selectedValues = [];
            selects.forEach(function (s) {
                if (s.value) selectedValues.push(s.value);
            });

            var hasDuplicates = false;
            var counts = {};
            selectedValues.forEach(function (val) {
                counts[val] = (counts[val] || 0) + 1;
                if (counts[val] > 1) hasDuplicates = true;
            });

            if (errorBanner) {
                if (hasDuplicates) errorBanner.classList.remove('d-none');
                else errorBanner.classList.add('d-none');
            }

            selects.forEach(function (s) {
                var myVal = s.value;
                s.querySelectorAll('option').forEach(function (opt) {
                    if (!opt.value) return;
                    opt.disabled = (opt.value !== myVal && selectedValues.indexOf(opt.value) !== -1);
                });
            });
        }

        selects.forEach(function (s) {
            s.addEventListener('change', updateOptions);
        });

        if (form) {
            form.addEventListener('submit', function (e) {
                var selectedValues = [];
                var allFilled = true;
                selects.forEach(function (s) {
                    if (!s.value) allFilled = false;
                    else selectedValues.push(s.value);
                });
                var setVals = new Set(selectedValues);
                if (!allFilled || setVals.size !== selectedValues.length) {
                    e.preventDefault();
                    if (errorBanner) {
                        errorBanner.textContent = !allFilled
                            ? 'Please select all work unit preferences.'
                            : 'Duplicate work units selected. Each preference must be a different work unit.';
                        errorBanner.classList.remove('d-none');
                    }
                    return false;
                }
            });
        }
    }

    function initDobAndAge() {
        var dobEl = document.getElementById('dobInput');
        var ageEl = document.getElementById('ageInput');
        if (!dobEl || !ageEl) return;

        var eighteenYearsAgo = new Date();
        eighteenYearsAgo.setFullYear(eighteenYearsAgo.getFullYear() - 18);
        dobEl.setAttribute('max', eighteenYearsAgo.toISOString().split('T')[0]);

        function calcAge(dob) {
            var today = new Date();
            var birth = new Date(dob);
            var age = today.getFullYear() - birth.getFullYear();
            var m = today.getMonth() - birth.getMonth();
            if (m < 0 || (m === 0 && today.getDate() < birth.getDate())) age--;
            return age;
        }

        function validateCandidateAge(age) {
            var warn = document.getElementById('dobAgeWarning');
            if (age !== null && !isNaN(age) && age < 18) {
                if (warn) warn.classList.remove('d-none');
                dobEl.classList.add('is-invalid');
                ageEl.classList.add('is-invalid');
            } else {
                if (warn) warn.classList.add('d-none');
                dobEl.classList.remove('is-invalid');
                ageEl.classList.remove('is-invalid');
            }
        }

        function calcDob(age) {
            var today = new Date();
            var year = today.getFullYear() - parseInt(age, 10);
            var mm = String(today.getMonth() + 1).padStart(2, '0');
            var dd = String(today.getDate()).padStart(2, '0');
            return year + '-' + mm + '-' + dd;
        }

        dobEl.addEventListener('change', function () {
            if (this.value) {
                var a = calcAge(this.value);
                ageEl.value = a;
                validateCandidateAge(a);
            }
        });

        if (dobEl.value) {
            validateCandidateAge(calcAge(dobEl.value));
        }

        ageEl.addEventListener('input', function () {
            var v = parseInt(this.value, 10);
            if (!isNaN(v) && v >= 0 && v <= 100) {
                dobEl.value = calcDob(v);
            }
        });
    }

    function updateBadges(containerId, cardSelector, badgeSelector, removeBtnSelector, labelPrefix) {
        var container = document.getElementById(containerId);
        if (!container) return;
        var cards = container.querySelectorAll(cardSelector);
        cards.forEach(function (card, idx) {
            var badge = card.querySelector(badgeSelector);
            if (badge) badge.innerText = labelPrefix + ' #' + (idx + 1);
            var removeBtn = card.querySelector(removeBtnSelector);
            if (removeBtn) {
                removeBtn.style.display = cards.length > 1 ? 'inline-block' : 'none';
            }
        });
    }

    function initMultiCardSections() {
        // Education add/remove + delegated field changes
        var addEduBtn = document.querySelector('.js-add-edu-card');
        if (addEduBtn) {
            addEduBtn.addEventListener('click', function () {
                var container = document.getElementById('eduCardsContainer');
                var firstCard = container ? container.querySelector('.edu-entry-card') : null;
                if (!firstCard) return;
                var clone = firstCard.cloneNode(true);
                clone.querySelectorAll('input:not([type="checkbox"]):not([type="hidden"])').forEach(function (i) { i.value = ''; });
                clone.querySelectorAll('select').forEach(function (s) { s.selectedIndex = 0; });
                clone.querySelectorAll('input[type="checkbox"]').forEach(function (c) { c.checked = false; });
                clone.querySelectorAll('input[type="file"]').forEach(function (f) { f.value = ''; });
                clone.querySelectorAll('.other-field-div, .other-inst-div, .cost-sharing-div').forEach(function (d) { d.style.display = 'none'; });
                container.appendChild(clone);
                updateBadges('eduCardsContainer', '.edu-entry-card', '.edu-badge-num', '.btn-remove-edu', 'Qualification');
            });
        }

        // Experience add/remove
        var addExpBtn = document.querySelector('.js-add-exp-card');
        if (addExpBtn) {
            addExpBtn.addEventListener('click', function () {
                var container = document.getElementById('expCardsContainer');
                var firstCard = container ? container.querySelector('.exp-entry-card') : null;
                if (!firstCard) return;
                var clone = firstCard.cloneNode(true);
                clone.querySelectorAll('input:not([type="checkbox"]):not([type="hidden"])').forEach(function (i) { i.value = ''; });
                clone.querySelectorAll('textarea').forEach(function (t) { t.value = ''; });
                clone.querySelectorAll('select').forEach(function (s) { s.selectedIndex = 0; });
                clone.querySelectorAll('input[type="checkbox"]').forEach(function (c) { c.checked = false; });
                clone.querySelectorAll('input[type="file"]').forEach(function (f) { f.value = ''; });
                clone.querySelectorAll('.end-date-div').forEach(function (d) { d.style.display = 'block'; });
                container.appendChild(clone);
                updateBadges('expCardsContainer', '.exp-entry-card', '.exp-badge-num', '.btn-remove-exp', 'Experience');
            });
        }

        // Certification add/remove
        var addCertBtn = document.querySelector('.js-add-cert-card');
        if (addCertBtn) {
            addCertBtn.addEventListener('click', function () {
                var container = document.getElementById('certCardsContainer');
                var firstCard = container ? container.querySelector('.cert-entry-card') : null;
                if (!firstCard) return;
                var clone = firstCard.cloneNode(true);
                clone.querySelectorAll('input:not([type="checkbox"]):not([type="hidden"])').forEach(function (i) { i.value = ''; });
                clone.querySelectorAll('input[type="checkbox"]').forEach(function (c) { c.checked = false; });
                clone.querySelectorAll('input[type="file"]').forEach(function (f) { f.value = ''; });
                clone.querySelectorAll('.expiry-date-div').forEach(function (d) { d.style.display = 'none'; });
                container.appendChild(clone);
                updateBadges('certCardsContainer', '.cert-entry-card', '.cert-badge-num', '.btn-remove-cert', 'Certification');
            });
        }

        // Language add/remove
        var addLangBtn = document.querySelector('.js-add-lang-card');
        if (addLangBtn) {
            addLangBtn.addEventListener('click', function () {
                var container = document.getElementById('langCardsContainer');
                var firstCard = container ? container.querySelector('.lang-entry-card') : null;
                if (!firstCard) return;
                var clone = firstCard.cloneNode(true);
                clone.querySelectorAll('select').forEach(function (s) { s.selectedIndex = 0; });
                container.appendChild(clone);
                updateBadges('langCardsContainer', '.lang-entry-card', '.lang-badge-num', '.btn-remove-lang', 'Language');
            });
        }

        // Delegated clicks for card removals, confirm links, offer modals, alert dismissal
        document.addEventListener('click', function (e) {
            var target = e.target;
            if (!target || !target.closest) return;

            var rmEdu = target.closest('.btn-remove-edu');
            if (rmEdu) {
                var eduCont = document.getElementById('eduCardsContainer');
                if (eduCont && eduCont.querySelectorAll('.edu-entry-card').length > 1) {
                    rmEdu.closest('.edu-entry-card').remove();
                    updateBadges('eduCardsContainer', '.edu-entry-card', '.edu-badge-num', '.btn-remove-edu', 'Qualification');
                }
                return;
            }

            var rmExp = target.closest('.btn-remove-exp');
            if (rmExp) {
                var expCont = document.getElementById('expCardsContainer');
                if (expCont && expCont.querySelectorAll('.exp-entry-card').length > 1) {
                    rmExp.closest('.exp-entry-card').remove();
                    updateBadges('expCardsContainer', '.exp-entry-card', '.exp-badge-num', '.btn-remove-exp', 'Experience');
                }
                return;
            }

            var rmCert = target.closest('.btn-remove-cert');
            if (rmCert) {
                var certCont = document.getElementById('certCardsContainer');
                if (certCont && certCont.querySelectorAll('.cert-entry-card').length > 1) {
                    rmCert.closest('.cert-entry-card').remove();
                    updateBadges('certCardsContainer', '.cert-entry-card', '.cert-badge-num', '.btn-remove-cert', 'Certification');
                }
                return;
            }

            var rmLang = target.closest('.btn-remove-lang');
            if (rmLang) {
                var langCont = document.getElementById('langCardsContainer');
                if (langCont && langCont.querySelectorAll('.lang-entry-card').length > 1) {
                    rmLang.closest('.lang-entry-card').remove();
                    updateBadges('langCardsContainer', '.lang-entry-card', '.lang-badge-num', '.btn-remove-lang', 'Language');
                }
                return;
            }

            var confirmLink = target.closest('.js-confirm-link');
            if (confirmLink) {
                var msg = confirmLink.getAttribute('data-confirm-msg') || 'Are you sure?';
                if (!window.confirm(msg)) {
                    e.preventDefault();
                    e.stopPropagation();
                }
                return;
            }

            var openModalBtn = target.closest('.js-open-offer-modal');
            if (openModalBtn) {
                var mid = openModalBtn.getAttribute('data-modal-id');
                var el = mid ? document.getElementById(mid) : null;
                if (el) {
                    el.style.display = 'block';
                    el.classList.add('show');
                    document.body.classList.add('modal-open');
                }
                return;
            }

            var closeModalBtn = target.closest('.js-close-offer-modal');
            if (closeModalBtn) {
                var cmid = closeModalBtn.getAttribute('data-modal-id');
                var cel = cmid ? document.getElementById(cmid) : null;
                if (cel) {
                    cel.style.display = 'none';
                    cel.classList.remove('show');
                    document.body.classList.remove('modal-open');
                }
                return;
            }

            var closeAlertBtn = target.closest('.js-close-alert');
            if (closeAlertBtn) {
                var alertEl = closeAlertBtn.closest('.alert');
                if (alertEl) alertEl.remove();
            }
        });

        // Delegated changes for dynamically cloned fields inside cards
        document.addEventListener('change', function (e) {
            var target = e.target;
            if (!target) return;

            if (target.matches('.edu-entry-card [name="field_of_study"]')) {
                var cardF = target.closest('.edu-entry-card');
                var divF = cardF ? cardF.querySelector('.other-field-div') : null;
                if (divF) divF.style.display = target.value === 'Other' ? 'block' : 'none';
            } else if (target.matches('.edu-entry-card [name="institution"]')) {
                var cardI = target.closest('.edu-entry-card');
                var divI = cardI ? cardI.querySelector('.other-inst-div') : null;
                if (divI) divI.style.display = target.value === 'Other' ? 'block' : 'none';
            } else if (target.matches('.edu-entry-card [name="has_cost_sharing"]')) {
                var cardC = target.closest('.edu-entry-card');
                var divC = cardC ? cardC.querySelector('.cost-sharing-div') : null;
                if (divC) divC.style.display = target.checked ? 'block' : 'none';
            } else if (target.matches('.exp-entry-card [name="is_current"]')) {
                var cardE = target.closest('.exp-entry-card');
                var divE = cardE ? cardE.querySelector('.end-date-div') : null;
                if (divE) divE.style.display = target.checked ? 'none' : 'block';
            } else if (target.matches('.cert-entry-card .has-expiry-check')) {
                var cardCe = target.closest('.cert-entry-card');
                var divCe = cardCe ? cardCe.querySelector('.expiry-date-div') : null;
                if (divCe) divCe.style.display = target.checked ? 'block' : 'none';
            }
        });
    }

    function initExperienceCalculator() {
        var hasExpCb = document.getElementById('hasWorkExpCheckbox');
        if (hasExpCb) {
            hasExpCb.addEventListener('change', function () {
                var block = document.getElementById('experienceDetailsBlock');
                var noExpBlock = document.getElementById('noExperienceBlock');
                if (block) block.style.display = this.checked ? 'block' : 'none';
                if (noExpBlock) noExpBlock.style.display = this.checked ? 'none' : 'block';
            });
        }

        var bunnaSelect = document.getElementById('bunnaExpSelect');
        if (bunnaSelect) {
            bunnaSelect.addEventListener('change', function () {
                var block = document.getElementById('bunnaFieldsBlock');
                if (block) block.style.display = this.value === 'yes' ? 'flex' : 'none';
            });
        }

        function calcYearsBetween(startStr, endStr, isCurrent) {
            if (!startStr) return 0;
            var s = new Date(startStr);
            var e = (isCurrent || !endStr) ? new Date() : new Date(endStr);
            var diff = (e - s) / (1000 * 60 * 60 * 24 * 365.25);
            return diff > 0 ? Math.round(diff * 100) / 100 : 0;
        }

        function setCardYrs(el, val) {
            if (!el) return;
            el.textContent = val.toFixed(2) + ' ';
            var sm = document.createElement('small');
            sm.className = 'fs-6';
            sm.textContent = 'Yrs';
            el.appendChild(sm);
        }

        function recalcExperienceCards() {
            var banking = 0;
            var nonBanking = 0;
            document.querySelectorAll('.exp-saved-row').forEach(function (row) {
                var sector = row.getAttribute('data-sector');
                var start = row.getAttribute('data-start');
                var end = row.getAttribute('data-end');
                var curr = row.getAttribute('data-current') === '1';
                var yrs = calcYearsBetween(start, end, curr);
                if (sector === 'banking') banking += yrs;
                else nonBanking += yrs;
            });

            var formStart = document.querySelector('#addExpContainer [name="start_date"]');
            var formEnd = document.querySelector('#addExpContainer [name="end_date"]');
            var formCurrent = document.querySelector('#addExpContainer [name="is_current"]');
            var formSector = document.querySelector('#addExpContainer [name="sector_type"]');
            if (formStart && formStart.value) {
                var isCurr = formCurrent && formCurrent.checked;
                var formYrs = calcYearsBetween(formStart.value, formEnd ? formEnd.value : '', isCurr);
                var sec = formSector ? formSector.value : 'banking';
                if (sec === 'banking') banking += formYrs;
                else nonBanking += formYrs;
            }

            setCardYrs(document.getElementById('cardBankingExp'), banking);
            setCardYrs(document.getElementById('cardNonBankingExp'), nonBanking);
            setCardYrs(document.getElementById('cardTotalExp'), banking + nonBanking);
        }

        var addExpContainer = document.getElementById('addExpContainer');
        if (addExpContainer) {
            ['start_date', 'end_date', 'is_current', 'sector_type'].forEach(function (name) {
                var el = addExpContainer.querySelector('[name="' + name + '"]');
                if (el) el.addEventListener('change', recalcExperienceCards);
            });
            recalcExperienceCards();
        }
    }

    function initProfileFormValidation() {
        document.querySelectorAll('.file-validate-input').forEach(function (input) {
            input.addEventListener('change', function () {
                var file = this.files[0];
                if (!file) return;
                var maxMb = parseFloat(this.getAttribute('data-max-size') || '5');
                var recMb = parseFloat(this.getAttribute('data-rec-size') || '2');
                var typeName = this.getAttribute('data-type-name') || 'File';
                var maxBytes = maxMb * 1024 * 1024;
                var fileSizeMb = (file.size / (1024 * 1024)).toFixed(2);
                if (file.size > maxBytes) {
                    window.alert(
                        'File Too Large!\n\nThe selected ' + typeName + ' (' + fileSizeMb +
                        ' MB) exceeds the maximum allowed limit of ' + maxMb +
                        ' MB.\n\nPlease upload a smaller or compressed file (Recommended: < ' + recMb + ' MB).'
                    );
                    this.value = '';
                }
            });
        });

        var profileTabs = document.querySelector('#atsValidationAlertContainer') || document.querySelector('#eduMainForm') || document.querySelector('#expMainForm') || document.querySelector('#certMainForm') || document.querySelector('#langMainForm');
        if (!profileTabs) return;

        function getFieldLabel(el) {
            if (el.getAttribute('data-field-name')) return el.getAttribute('data-field-name');
            var container = el.closest('.col-md-6, .col-md-4, .col-md-3, .col-md-8, .col-md-12, .col-12, .mb-3, .form-group');
            if (container) {
                var label = container.querySelector('label');
                if (label) {
                    var txt = label.innerText.replace('*', '').replace(/\s+/g, ' ').trim();
                    if (txt) return txt;
                }
            }
            return el.placeholder || el.name || 'Required Field';
        }

        document.querySelectorAll('form').forEach(function (form) {
            form.addEventListener('submit', function (e) {
                if (form.classList.contains('js-confirm-submit')) return;
                var valid = true;
                var firstInvalid = null;
                var missingFieldNames = [];

                form.querySelectorAll('.is-invalid').forEach(function (el) { el.classList.remove('is-invalid'); });
                form.querySelectorAll('.ats-inline-feedback').forEach(function (el) { el.remove(); });
                var alertBox = document.getElementById('atsValidationAlertContainer');
                if (alertBox) alertBox.textContent = '';

                function markFieldInvalid(el, fieldName) {
                    if (!el) return;
                    el.classList.add('is-invalid');
                    valid = false;
                    var labelName = fieldName || getFieldLabel(el);
                    if (missingFieldNames.indexOf(labelName) === -1) missingFieldNames.push(labelName);
                    if (!firstInvalid) firstInvalid = el;

                    var existingFeedback = el.parentNode.querySelector('.ats-inline-feedback');
                    if (!existingFeedback) {
                        var feedback = document.createElement('div');
                        feedback.className = 'ats-inline-feedback text-danger small mt-1 fw-semibold';
                        var ic = document.createElement('i');
                        ic.className = 'fa fa-exclamation-circle me-1';
                        feedback.appendChild(ic);
                        feedback.appendChild(document.createTextNode(' ' + labelName + ' is required.'));
                        if (el.nextSibling) el.parentNode.insertBefore(feedback, el.nextSibling);
                        else el.parentNode.appendChild(feedback);
                    }
                }

                if (form.action && form.action.indexOf('step=2') !== -1) {
                    var fn = form.querySelector('[name="first_name"]');
                    if (fn && !fn.value.trim()) markFieldInvalid(fn, 'First Name');
                    var mn = form.querySelector('[name="middle_name"]');
                    if (mn && !mn.value.trim()) markFieldInvalid(mn, "Father's Name (Middle Name)");
                    var phone = form.querySelector('[name="phone"]');
                    if (phone) {
                        var pVal = phone.value.trim().replace(/[\s\-\(\)]/g, '');
                        if (!pVal) markFieldInvalid(phone, 'Mobile Phone Number');
                        else if (!/^(\+251|00251|251|0)(9|7)\d{8}$/.test(pVal)) {
                            markFieldInvalid(phone, 'Ethiopian Phone Number (Must start with 09, 07, or +251 followed by 8 digits, e.g. 0911223344)');
                        }
                    }
                    var gender = form.querySelector('[name="gender"]');
                    if (gender && !gender.value.trim()) markFieldInvalid(gender, 'Gender');
                }

                if (form.id === 'eduMainForm' || (form.action && form.action.indexOf('step=3') !== -1)) {
                    var isEditEdu = !!form.querySelector('[name="edit_id"]');
                    var hasSavedEdu = document.querySelectorAll('.table tbody tr').length > 0;
                    form.querySelectorAll('.edu-entry-card').forEach(function (card, idx) {
                        var fStudy = card.querySelector('[name="field_of_study"]');
                        var inst = card.querySelector('[name="institution"]');
                        var otherF = card.querySelector('[name="other_field_of_study"]');
                        var otherI = card.querySelector('[name="other_institution"]');
                        var fVal = fStudy ? fStudy.value.trim() : '';
                        var iVal = inst ? inst.value.trim() : '';
                        var otherFVal = otherF ? otherF.value.trim() : '';
                        var otherIVal = otherI ? otherI.value.trim() : '';
                        var cardStarted = fVal !== '' || iVal !== '' || isEditEdu || (!hasSavedEdu && idx === 0);
                        if (cardStarted) {
                            if (!fVal || (fVal === 'Other' && !otherFVal)) {
                                markFieldInvalid(fVal === 'Other' ? otherF : fStudy, fVal === 'Other' ? 'Custom Field of Study' : 'Field of Study / Major');
                            }
                            if (!iVal || (iVal === 'Other' && !otherIVal)) {
                                markFieldInvalid(iVal === 'Other' ? otherI : inst, iVal === 'Other' ? 'Custom Institution' : 'School / College / University');
                            }
                        }
                    });
                }

                if (form.id === 'expMainForm' || (form.action && form.action.indexOf('step=4') !== -1)) {
                    var hasExpCb = document.getElementById('hasWorkExpCheckbox');
                    if (hasExpCb && hasExpCb.checked) {
                        var isEditExp = !!form.querySelector('[name="edit_id"]');
                        var hasSavedExp = document.querySelectorAll('.exp-saved-row').length > 0;
                        form.querySelectorAll('.exp-entry-card').forEach(function (card) {
                            var pos = card.querySelector('[name="position"]');
                            var org = card.querySelector('[name="organization"]');
                            var sDate = card.querySelector('[name="start_date"]');
                            var pVal = pos ? pos.value.trim() : '';
                            var oVal = org ? org.value.trim() : '';
                            var sVal = sDate ? sDate.value.trim() : '';
                            var cardStarted = pVal !== '' || oVal !== '' || sVal !== '' || isEditExp || !hasSavedExp;
                            if (cardStarted) {
                                if (!pVal) markFieldInvalid(pos, 'Job Title / Position');
                                if (!oVal) markFieldInvalid(org, 'Company / Organization');
                                if (!sVal) markFieldInvalid(sDate, 'Start Date');
                            }
                        });
                    }
                }

                form.querySelectorAll('input, select, textarea').forEach(function (el) {
                    if (el.type === 'hidden' || el.type === 'submit' || el.type === 'button') return;
                    if (el.offsetParent === null && el.type !== 'file') return;
                    if (el.hasAttribute('required') && !el.value.trim()) {
                        markFieldInvalid(el, getFieldLabel(el));
                    } else if (el.validity && !el.validity.valid) {
                        markFieldInvalid(el, getFieldLabel(el));
                    }
                });

                if (!valid) {
                    e.preventDefault();
                    if (alertBox && missingFieldNames.length > 0) {
                        var wrapper = document.createElement('div');
                        wrapper.className = 'alert alert-danger shadow-sm border-0 d-flex align-items-start mb-4';
                        wrapper.setAttribute('role', 'alert');
                        wrapper.style.borderLeft = '5px solid #dc3545';
                        wrapper.style.backgroundColor = '#fff5f5';

                        var tri = document.createElement('i');
                        tri.className = 'fa fa-exclamation-triangle text-danger fs-4 me-3 mt-1';
                        wrapper.appendChild(tri);

                        var body = document.createElement('div');
                        body.className = 'flex-grow-1';
                        var h6 = document.createElement('h6');
                        h6.className = 'fw-bold text-danger mb-1';
                        h6.textContent = 'Missing Required Fields!';
                        var p = document.createElement('p');
                        p.className = 'small text-dark mb-1';
                        p.textContent = 'Please complete the following required information before continuing:';
                        var ul = document.createElement('ul');
                        ul.className = 'mb-0 small text-danger ps-3';
                        missingFieldNames.forEach(function (name) {
                            var li = document.createElement('li');
                            var st = document.createElement('strong');
                            st.textContent = name;
                            li.appendChild(st);
                            ul.appendChild(li);
                        });
                        body.appendChild(h6);
                        body.appendChild(p);
                        body.appendChild(ul);
                        wrapper.appendChild(body);

                        var closeBtn = document.createElement('button');
                        closeBtn.type = 'button';
                        closeBtn.className = 'btn-close js-close-alert';
                        closeBtn.setAttribute('aria-label', 'Close');
                        wrapper.appendChild(closeBtn);

                        alertBox.appendChild(wrapper);
                        alertBox.scrollIntoView({ behavior: 'smooth', block: 'center' });
                    } else if (firstInvalid) {
                        firstInvalid.focus();
                        firstInvalid.scrollIntoView({ behavior: 'smooth', block: 'center' });
                    }
                    if (form.reportValidity) form.reportValidity();
                }
            });

            function clearInvalid(el) {
                if (el && el.classList && el.classList.contains('is-invalid')) {
                    el.classList.remove('is-invalid');
                    if (el.parentNode) {
                        var fb = el.parentNode.querySelector('.ats-inline-feedback');
                        if (fb) fb.remove();
                    }
                }
            }
            form.addEventListener('input', function (e) { clearInvalid(e.target); });
            form.addEventListener('change', function (e) { clearInvalid(e.target); });
        });
    }

    function initAtsChangePasswordPolicy() {
        var pwd = document.getElementById('ats_new_password');
        var conf = document.getElementById('ats_confirm_password');
        if (!pwd) return;

        var rLen = document.getElementById('ats-rule-length');
        var rUp = document.getElementById('ats-rule-upper');
        var rLow = document.getElementById('ats-rule-lower');
        var rNum = document.getElementById('ats-rule-number');
        var rSpec = document.getElementById('ats-rule-special');
        var rMatch = document.getElementById('ats-rule-match');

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
            if (rMatch && conf) setRuleState(rMatch, 'Passwords match', v.length >= 12 && v === cv);
        }

        pwd.addEventListener('input', validate);
        if (conf) conf.addEventListener('input', validate);
        validate();
    }

    function initJobAcceptancePortal() {
        var acceptRadio = document.getElementById('decision_accept');
        var declineRadio = document.getElementById('decision_decline');
        var reasonBox = document.getElementById('reason_box');
        if (!acceptRadio || !declineRadio || !reasonBox) return;

        acceptRadio.addEventListener('click', function () {
            reasonBox.style.display = 'none';
        });
        declineRadio.addEventListener('click', function () {
            reasonBox.style.display = 'block';
        });
    }

    function initAll() {
        initWorkunitPreferences();
        initDobAndAge();
        initMultiCardSections();
        initExperienceCalculator();
        initProfileFormValidation();
        initAtsChangePasswordPolicy();
        initJobAcceptancePortal();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initAll);
    } else {
        initAll();
    }
})();
