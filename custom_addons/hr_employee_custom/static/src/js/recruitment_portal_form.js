/**
 * External frontend JS for recruitment_portal_templates.xml (CSP compliant).
 * Replaces inline <script> blocks and oninput handlers.
 */
(function () {
    if (window.__hrRecruitmentPortalFormInit) return;
    window.__hrRecruitmentPortalFormInit = true;

    function enforceAlphaOnly(inputEl, stripNumbers) {
        var val = stripNumbers ? inputEl.value.replace(/[0-9]/g, '') : inputEl.value;
        if (/^[a-zA-Z\s]*$/.test(val)) {
            inputEl.value = val;
        } else {
            window.alert('Please enter only alphabets and spaces.');
            inputEl.value = '';
        }
    }

    function createSelectCell(name, id, options) {
        var td = document.createElement('td');
        var sel = document.createElement('select');
        sel.name = name;
        if (id) sel.id = id;
        sel.required = true;
        options.forEach(function (opt) {
            var o = document.createElement('option');
            o.value = opt[0];
            o.textContent = opt[1];
            sel.appendChild(o);
        });
        td.appendChild(sel);
        return td;
    }

    function createInputCell(type, name, extraClass, attrs) {
        var td = document.createElement('td');
        var inp = document.createElement('input');
        inp.type = type;
        inp.name = name;
        inp.className = 'form-control o_website_form_input' + (extraClass ? ' ' + extraClass : '');
        if (attrs) {
            Object.keys(attrs).forEach(function (k) {
                if (k === 'required' && attrs[k]) inp.required = true;
                else inp.setAttribute(k, attrs[k]);
            });
        }
        td.appendChild(inp);
        return td;
    }

    document.addEventListener('DOMContentLoaded', function () {
        // Delegated input validation for alpha-only fields (including dynamically added rows)
        document.addEventListener('input', function (e) {
            var target = e.target;
            if (!target || !target.classList) return;
            if (target.classList.contains('js-alpha-strip-num')) {
                enforceAlphaOnly(target, true);
            } else if (target.classList.contains('js-alpha-only')) {
                enforceAlphaOnly(target, false);
            }
        });

        // Dynamic table 1: addRowButton
        var addRowButton = document.getElementById('addRowButton');
        var tableBody = document.querySelector('table tbody');
        var rowCount = 1;
        if (addRowButton && tableBody) {
            addRowButton.addEventListener('click', function (e) {
                e.preventDefault();
                var idx = rowCount + 1;
                var tr = document.createElement('tr');
                tr.appendChild(createSelectCell('admission', 'admission' + idx, [
                    ['regular', 'Regular'], ['distance', 'Distance'], ['extension', 'Extension'], ['summer', 'Summer']
                ]));
                tr.appendChild(createSelectCell('institution', 'institution' + idx, [
                    ['private', 'Private'], ['government', 'Government']
                ]));
                tr.appendChild(createInputCell('text', 'edu' + idx, 'js-alpha-strip-num', { required: true }));
                tr.appendChild(createInputCell('date', 'start_date' + idx, '', { required: true }));
                tr.appendChild(createInputCell('date', 'end_date' + idx, '', { required: true }));
                tr.appendChild(createInputCell('text', 'spec' + idx, 'js-alpha-strip-num', { required: true }));
                tr.appendChild(createInputCell('text', 'cgpa' + idx, '', { step: '0.01', min: '0', required: true }));
                tableBody.appendChild(tr);
                rowCount++;
            });
        }

        // Dynamic table 2: addRowButton1
        var addRowButton1 = document.getElementById('addRowButton1');
        var tableBody1 = document.getElementById('tableBody1');
        var rowCount1 = 1;
        if (addRowButton1 && tableBody1) {
            addRowButton1.addEventListener('click', function (e) {
                e.preventDefault();
                var idx = rowCount1 + 1;
                var tr = document.createElement('tr');
                tr.appendChild(createSelectCell('admission', 'admission', [
                    ['regular', 'Regular'], ['distance', 'Distance'], ['extension', 'Extension'], ['summer', 'Summer']
                ]));
                tr.appendChild(createSelectCell('institution', 'institution', [
                    ['private', 'Private'], ['government', 'Government']
                ]));
                tr.appendChild(createInputCell('text', 'edu' + idx, 'js-alpha-strip-num', { required: true }));
                tr.appendChild(createInputCell('date', 'start_date' + idx, '', { required: true }));
                tr.appendChild(createInputCell('date', 'end_date' + idx, '', { required: true }));
                tr.appendChild(createInputCell('text', 'spec' + idx, 'js-alpha-strip-num', { required: true }));
                tr.appendChild(createInputCell('number', 'cgpa' + idx, '', { step: '0.01', min: '0', required: true }));
                tableBody1.appendChild(tr);
                rowCount1++;
            });
        }

        // Dynamic table 3: addRowButton2
        var addRowButton2 = document.getElementById('addRowButton2');
        var workExpTable = document.getElementById('workExperienceTable');
        var rowCount2 = 1;
        if (addRowButton2 && workExpTable) {
            addRowButton2.addEventListener('click', function (e) {
                e.preventDefault();
                var idx = rowCount2 + 1;
                var tr = document.createElement('tr');
                tr.appendChild(createInputCell('text', 'emp' + idx, 'js-alpha-strip-num', { required: true }));
                tr.appendChild(createInputCell('text', 'role' + idx, 'js-alpha-strip-num', { required: true }));
                tr.appendChild(createInputCell('date', 'start_datee' + idx, '', { required: true }));
                tr.appendChild(createInputCell('date', 'end_datee' + idx, '', { required: true }));
                tr.appendChild(createInputCell('text', 'leaving' + idx, 'js-alpha-strip-num', { required: true }));
                tr.appendChild(createInputCell('number', 'earned' + idx, '', { required: true }));
                tr.appendChild(createInputCell('checkbox', 'yes' + idx, '', { required: true }));
                tr.appendChild(createInputCell('checkbox', 'paid' + idx, '', { required: true }));
                tr.appendChild(createInputCell('text', 'ref_name' + idx, 'js-alpha-strip-num', { required: true }));
                tr.appendChild(createInputCell('text', 'ref_pos' + idx, 'js-alpha-strip-num', { required: true }));
                tr.appendChild(createInputCell('text', 'ref_email' + idx, '', { required: true }));
                tr.appendChild(createInputCell('tel', 'ref_tel' + idx, '', {
                    required: true,
                    pattern: '[0-9]{10}',
                    title: 'Please enter a 10-digit phone number'
                }));
                workExpTable.appendChild(tr);
                rowCount2++;
            });
        }
    });
})();
