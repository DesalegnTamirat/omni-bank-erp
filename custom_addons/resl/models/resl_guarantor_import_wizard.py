import difflib
import logging
import time
from collections import Counter, defaultdict

from markupsafe import Markup, escape

from odoo import _, models, tools
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

_GUARANTEE = 'resl.loan.guarantee'
_EMPLOYEE = 'hr.employee'
_STATUS_COLUMNS = ('STATUS',)
_REQUESTER_COLUMNS = ('REQUESTER', 'REQUESTOR', 'REQUESTER_ID', 'REQUESTOR_ID', 'EMPLOYEE_ID')
_GUARANTOR_COLUMNS = ('GUARANTOR', 'GUARANTOR_ID')
_STATE_COLUMNS = ('STATE',)
_COLUMN_LABELS = (
    ('status', 'STATUS'), ('requester', 'REQUESTER'),
    ('guarantor', 'GUARANTOR'), ('state', 'STATE'),
)
_LIVE_STATES = ('draft', 'pending', 'accepted')
_MAX_LOG_ROWS = 1000
_DONE_OUTCOMES = ('added', 'updated', 'unchanged')
_NAME_PREFIX = 3        # letters compared in each name (name, father, grandfather)
_NAME_PARTS = 3         # how many names are compared
_BEST_MARGIN = 0.10     # the best similar name must beat the next one by this much
_BATCH_SIZE = 100       # rows saved (committed) together
_TIME_SHARE = 0.8       # share of the server's request time limit we allow ourselves


class _ImportCache:
    """Employees / requests read once for a whole import. A recordset cannot
    carry attributes, so this holder travels in the context (it is hashable
    by identity, which a context value must be)."""
    emp_index = None
    loan_index = None


class ReslGuarantorImportWizard(models.TransientModel):
    """Configuration > Import Guarantors.

    Columns: status, requester, guarantor, state.
      * the requester and the guarantor are found by identification number or,
        when no employee has that identification, by name: first the exact full
        name, then the first 3 letters of the name, the father's name and the
        grandfather's name (so small spelling differences with hr.employee are
        accepted). When several employees fit, the closest name wins only if it
        is clearly closer than the others, otherwise the row is reported as
        ambiguous and nothing is guessed;
      * only rows whose status is "approved" are imported, the others are ignored;
      * a row with an empty value in any of the four columns is not imported;
      * the guarantor is saved on the requester's request (resl.loan) as a
        resl.loan.guarantee line with the state given in the file (accepted,
        replaced, rejected, pending...). One requester can have several rows
        (several guarantors, each with its own state): all of them are attached
        to the same request;
      * the result and the request's chatter list every guarantor by name with
        his/her state; a name matched approximately shows the HR name and the
        name written in the file.

    Big files (thousands of rows): the employees and requests are read once
    into memory (not searched row by row), the rows are saved and committed in
    batches of 100, and the chatter notes are written in bulk. If the server's
    time limit is about to be reached the import stops cleanly after a batch;
    what was already saved stays, and importing the same file again continues
    (rows already imported show as "Already there").
    Reading the file reuses the Core Banking import wizard.
    """
    _name = 'resl.guarantor.import.wizard'
    _inherit = 'resl.cbs.import.wizard'
    _description = 'Import Guarantors (status, requester, guarantor, state)'

    # -- reading the file ----------------------------------------------------
    @staticmethod
    def _column_index(header, names):
        return next((header.index(name) for name in names if name in header), None)

    @staticmethod
    def _value(row, index):
        return row[index] if index is not None and index < len(row) else None

    def _read_rows(self):
        """-> list of {'line', 'status', 'requester', 'guarantor', 'state'}."""
        self.ensure_one()
        matrix = self._load_matrix()
        if not matrix:
            raise UserError(_("The file is empty."))
        header = [self._clean(c).upper() for c in matrix[0]]
        index = {
            'status': self._column_index(header, _STATUS_COLUMNS),
            'requester': self._column_index(header, _REQUESTER_COLUMNS),
            'guarantor': self._column_index(header, _GUARANTOR_COLUMNS),
            'state': self._column_index(header, _STATE_COLUMNS),
        }
        missing = [label for key, label in _COLUMN_LABELS if index[key] is None]
        if missing:
            raise UserError(_("Missing column(s) in the first row: %s") % ', '.join(missing))
        rows = []
        for line_no, row in enumerate(matrix[1:], start=2):
            if not row or all(self._clean(c) == '' for c in row):
                continue
            item = {key: self._clean(self._value(row, idx)) for key, idx in index.items()}
            item['line'] = line_no
            rows.append(item)
        return rows

    # -- checks on one row ---------------------------------------------------
    @staticmethod
    def _empty_columns(row):
        return [label for key, label in _COLUMN_LABELS if not row[key]]

    def _state_selection(self):
        return self.env[_GUARANTEE]._fields['state'].selection

    def _state_label(self, state):
        return dict(self._state_selection()).get(state, state)

    def _normalize_state(self, text):
        """File text -> guarantee state key, or None."""
        wanted = (text or '').strip().lower()
        for key, label in self._state_selection():
            if wanted in (key, str(label).lower()):
                return key
        return None

    # -- employees and requests, read once -----------------------------------
    @staticmethod
    def _name_words(text):
        return (text or '').lower().split()

    def _cache_holder(self):
        # a fresh holder when the import was not started through action_import
        return self.env.context.get('resl_import_cache') or _ImportCache()

    def _employee_index(self):
        """Every employee (archived too) read once: plain data, no records."""
        holder = self._cache_holder()
        if holder.emp_index is not None:
            return holder.emp_index
        employees = self.env[_EMPLOYEE].sudo().with_context(active_test=False)
        fields_wanted = ['name', 'active']
        has_ident = 'employee_identification' in employees._fields
        if has_ident:
            fields_wanted.append('employee_identification')
        by_ident, by_name, by_prefix, everyone = defaultdict(list), defaultdict(list), defaultdict(list), []
        for rec in employees.search_read([], fields_wanted):
            words = self._name_words(rec['name'])
            item = (rec['id'], bool(rec['active']), words)
            everyone.append(item)
            if has_ident and rec.get('employee_identification'):
                by_ident[str(rec['employee_identification']).strip()].append(rec['id'])
            by_name[' '.join(words)].append(item)
            if words:
                by_prefix[words[0][:_NAME_PREFIX]].append(item)
        holder.emp_index = {'ident': by_ident, 'name': by_name, 'prefix': by_prefix, 'all': everyone}
        return holder.emp_index

    def _loan_index(self):
        """employee id -> [(loan id, status)], newest first; read once."""
        holder = self._cache_holder()
        if holder.loan_index is None:
            cached = defaultdict(list)
            loans = self.env['resl.loan'].sudo().search_read(
                [], ['employee_id', 'status'], order='id desc')
            for rec in loans:
                if rec['employee_id']:
                    cached[rec['employee_id'][0]].append((rec['id'], rec['status']))
            holder.loan_index = cached
        return holder.loan_index

    # -- finding the employees ------------------------------------------------
    @staticmethod
    def _prefer_active(items):
        return [i for i in items if i[1]] or items

    def _find_by_similar_name(self, name):
        """-> ids of the employees whose name, father's name and grandfather's
        name start with the same first 3 letters as those of `name` (the
        closest one if several)."""
        words = self._name_words(name)
        if len(words) < 2:      # a single word is too vague to guess from
            return []
        wanted = [word[:_NAME_PREFIX] for word in words[:_NAME_PARTS]]
        index = self._employee_index()
        if len(wanted[0]) == _NAME_PREFIX:
            candidates = index['prefix'].get(wanted[0], [])
        else:
            candidates = [i for i in index['all'] if i[2] and i[2][0].startswith(wanted[0])]

        def fits(item):
            emp_words = item[2]
            count = min(len(wanted), len(emp_words))
            if count < 2:
                return False
            for want, have in zip(wanted[:count], emp_words[:count]):
                have = have[:_NAME_PREFIX]
                size = min(len(want), len(have))
                if want[:size] != have[:size]:
                    return False
            return True

        found = self._prefer_active([i for i in candidates if fits(i)])
        if len(found) < 2:
            return [i[0] for i in found]
        # several fit: take the closest full name, only if it is clearly the closest
        full = ' '.join(words)
        scored = sorted(
            ((difflib.SequenceMatcher(None, full, ' '.join(i[2])).ratio(), i[0]) for i in found),
            reverse=True)
        if scored[0][0] - scored[1][0] >= _BEST_MARGIN:
            return [scored[0][1]]
        return [i[0] for i in found]

    def _find_employee_ids(self, ident):
        """1) identification 2) exact full name 3) similar name -> employee ids."""
        index = self._employee_index()
        ident = (ident or '').strip()
        ids = index['ident'].get(ident, [])
        if not ids and ident.isdigit():
            ids = index['ident'].get(ident.lstrip('0'), [])     # Excel drops leading zeros
        if ids:
            return list(ids)
        name = ' '.join(self._name_words(ident))
        if not name:
            return []
        exact = self._prefer_active(index['name'].get(name, []))
        if exact:
            return [i[0] for i in exact]
        return self._find_by_similar_name(name)

    def _find_employee(self, ident):
        return self.env[_EMPLOYEE].sudo().with_context(active_test=False).browse(
            self._find_employee_ids(ident))

    def _find_one_employee(self, ident, label):
        """-> (employee, error)"""
        emp = self._find_employee(ident)
        if not emp:
            return None, _("No employee with this %(label)s identification or name: '%(ident)s'") % {
                'label': label, 'ident': ident}
        if len(emp) > 1:
            return None, _(
                "More than one employee fits this %(label)s identification or name '%(ident)s': %(names)s"
            ) % {'label': label, 'ident': ident, 'names': ', '.join(emp[:4].mapped('name'))}
        return emp, None

    def _find_loan(self, requester):
        """The requester's request (one per employee; the approved one if there are several)."""
        loans = self._loan_index().get(requester.id, [])
        if not loans:
            return self.env['resl.loan']
        approved = [loan_id for loan_id, status in loans if status == 'approved']
        return self.env['resl.loan'].sudo().browse((approved or [loans[0][0]])[0])

    def _resolve_row(self, row):
        """-> (requester, guarantor, loan, error message) for one valid file row."""
        requester, error = self._find_one_employee(row['requester'], _("requester"))
        if error:
            return None, None, None, error
        guarantor, error = self._find_one_employee(row['guarantor'], _("guarantor"))
        if error:
            return None, None, None, error
        if requester.id == guarantor.id:
            return None, None, None, _("The requester cannot be his/her own guarantor")
        loan = self._find_loan(requester)
        if not loan:
            return None, None, None, _("The requester has no request")
        return requester, guarantor, loan, None

    # -- saving the guarantee line ------------------------------------------
    def _link_guarantor(self, loan, guarantor, state):
        """Save `guarantor` (hr.employee) on `loan` with `state`.
        -> 'added', 'updated' (state changed) or 'unchanged'."""
        guarantee_model = self.env[_GUARANTEE].sudo().with_context(
            resl_guarantor_import=True, tracking_disable=True,
            mail_create_nolog=True, mail_notrack=True)
        lines = loan.guarantor_line_ids.filtered(lambda rec: rec.active)
        line = lines.filtered(lambda rec: rec.guarantor_id.id == guarantor.id)[:1]
        if line:
            if line.state == state:
                return 'unchanged'
            guarantee_model.browse(line.ids).write({'state': state})
            return 'updated'
        live = lines.filtered(lambda rec: rec.state in _LIVE_STATES)
        if state in _LIVE_STATES and len(live) >= self.env['resl.validations'].guarantor_max():
            raise UserError(_("The request already has the maximum number of guarantors"))
        guarantee_model.create({
            'loan_id': loan.id,
            'guarantor_id': guarantor.id,
            'state': state,
        })
        return 'added'

    def _log_on_loans(self, entries):
        """One chatter note per request listing every imported guarantor by
        name with his/her state, created in bulk (no followers / e-mails).
        `entries` = [(loan id, [(guarantor name, state label, outcome)])]."""
        outcome_titles = {
            'added': _("added"), 'updated': _("state updated"), 'unchanged': _("already there"),
        }
        title = _("Guarantors imported (Import Guarantors):")
        note_id = self.env['ir.model.data']._xmlid_to_res_id('mail.mt_note', raise_if_not_found=False)
        author = self.env.user.partner_id.id
        vals_list = []
        for loan_id, items in entries:
            lines = Markup('').join(
                Markup('<li>%s - <b>%s</b> (%s)</li>') % (name, state_label, outcome_titles[outcome])
                for name, state_label, outcome in items)
            vals_list.append({
                'model': 'resl.loan', 'res_id': loan_id, 'message_type': 'notification',
                'subtype_id': note_id, 'author_id': author,
                'body': Markup('<p>%s</p><ul>%s</ul>') % (title, lines),
            })
        if not vals_list:
            return
        try:
            with self.env.cr.savepoint():
                self.env['mail.message'].sudo().create(vals_list)
        except Exception:
            _logger.exception("Guarantor import: could not post the log on %s requests", len(vals_list))

    # -- import --------------------------------------------------------------
    def _import_row(self, row):
        """-> dict(outcome, note, loan, requester, guarantor, state, touched)"""
        result = dict(outcome='skipped', note='', loan=None, requester=None,
                      guarantor=None, state=None, touched=())
        empty = self._empty_columns(row)
        if empty:
            result['note'] = _("Empty value in: %s") % ', '.join(empty)
            return result
        if row['status'].lower() != 'approved':
            result['note'] = _("Request status is not approved")
            return result
        state = self._normalize_state(row['state'])
        if not state:
            return dict(result, outcome='error', note=_("Unknown state '%s'") % row['state'])
        result['state'] = state
        requester, guarantor, loan, error = self._resolve_row(row)
        if error:
            return dict(result, outcome='error', note=error)
        result.update(requester=requester, guarantor=guarantor, loan=loan)
        try:
            with self.env.cr.savepoint():
                outcome = self._link_guarantor(loan, guarantor, state)
        except Exception as e:  # report the row, keep going
            _logger.exception("Guarantor import: row %s failed", row['line'])
            return dict(result, outcome='error', note=(e.args[0] if e.args else str(e)))
        result['outcome'] = outcome
        if outcome != 'unchanged':
            result['touched'] = (requester.id, guarantor.id)
        return result

    @staticmethod
    def _shown_name(file_value, employee):
        """The HR name; when it differs from the file, the file's text too."""
        if not employee:
            return file_value
        if ' '.join(file_value.lower().split()) == ' '.join((employee.name or '').lower().split()):
            return employee.name
        return _("%(hr)s (file: %(file)s)") % {'hr': employee.name, 'file': file_value}

    @staticmethod
    def _time_budget():
        """Seconds we may work before stopping cleanly (None = no server limit)."""
        limit = tools.config['limit_time_real'] or 0
        return limit * _TIME_SHARE if limit else None

    def _commit_batch(self):
        """Make what was saved permanent, so a later problem or timeout
        cannot undo it."""
        if tools.config['test_enable']:
            return
        self.env.cr.commit()
        self.env.invalidate_all()

    def _import_batch(self, rows, log, per_loan):
        """Import `rows`; fills `log` / `per_loan`; -> employee ids touched."""
        touched, batch_loans = set(), {}
        for row in rows:
            res = self._import_row(row)
            touched.update(res['touched'])
            state_label = self._state_label(res['state']) if res['state'] else row['state']
            requester_name = self._shown_name(row['requester'], res['requester'])
            guarantor_name = self._shown_name(row['guarantor'], res['guarantor'])
            log.append(dict(
                row, outcome=res['outcome'], note=res['note'],
                loan=res['loan'].name if res['loan'] else '',
                state_label=state_label,
                requester_name=requester_name, guarantor_name=guarantor_name))
            if not (res['loan'] and res['guarantor'] and res['outcome'] in _DONE_OUTCOMES):
                continue
            item = (res['guarantor'].name, state_label, res['outcome'])
            batch_loans.setdefault(res['loan'].id, []).append(item)
            entry = per_loan.setdefault(res['loan'].id, {
                'loan': res['loan'].name, 'requester': res['requester'].name, 'items': []})
            entry['items'].append(item)
        # nothing to tell in a request's history if nothing changed on it
        self._log_on_loans([
            (loan_id, items) for loan_id, items in batch_loans.items()
            if any(outcome != 'unchanged' for _n, _l, outcome in items)])
        return touched

    def action_import(self):
        self.ensure_one()
        self = self.with_context(resl_import_cache=_ImportCache())
        rows = self._read_rows()
        log, per_loan, stopped_at = [], {}, None
        started, budget = time.time(), self._time_budget()
        for start in range(0, len(rows), _BATCH_SIZE):
            if budget and time.time() - started > budget:
                stopped_at = rows[start]['line']
                break
            batch = rows[start:start + _BATCH_SIZE]
            mark, loan_mark = len(log), dict(per_loan)
            try:
                with self.env.cr.savepoint():       # flushes here, so a failure is caught here
                    touched = self._import_batch(batch, log, per_loan)
                self._refresh_guarantee_counts(touched)
                self._commit_batch()
            except Exception as e:
                # this batch is undone; report its rows and go on with the next one
                _logger.exception("Guarantor import: batch starting at row %s failed", batch[0]['line'])
                del log[mark:]
                per_loan.clear()
                per_loan.update(loan_mark)
                note = e.args[0] if e.args else str(e)
                log.extend(dict(
                    row, outcome='error', note=_("Batch not saved: %s") % note, loan='',
                    state_label=row['state'], requester_name=row['requester'],
                    guarantor_name=row['guarantor']) for row in batch)
        result = self._render(log, per_loan)
        if stopped_at:
            result = ('<div class="alert alert-warning">%s</div>' % escape(_(
                "Stopped before row %(row)s to stay within the server time limit. "
                "What was imported is saved. Import the same file again to continue: "
                "the rows already imported show as 'Already there'.") % {'row': stopped_at})) + result
        self.write({'result': result, 'done': True})
        self._commit_batch()
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
        }

    def _refresh_guarantee_counts(self, employee_ids):
        if not employee_ids:
            return
        try:
            with self.env.cr.savepoint():   # a SQL error must not poison the transaction
                self.env[_EMPLOYEE].sudo().recompute_all_guarantee_counts(list(employee_ids))
        except Exception:
            _logger.exception("Guarantor import: could not refresh the guarantee counts")

    @staticmethod
    def _render(log, per_loan):
        titles = {
            'added': _("Added"), 'updated': _("State updated"), 'unchanged': _("Already there"),
            'skipped': _("Not imported"), 'error': _("Error"),
        }
        counts = Counter(item['outcome'] for item in log)
        out = ['<p>%s</p>' % ' &nbsp; '.join(
            '<b>%s</b>: %d' % (escape(title), counts.get(key, 0)) for key, title in titles.items())]

        # guarantors of each request, by name, with their state
        if per_loan:
            out.append('<h5>%s</h5>' % escape(_("Guarantors by request")))
            out.append('<table class="table table-sm"><thead><tr>%s</tr></thead><tbody>' % ''.join(
                '<th>%s</th>' % escape(head) for head in (
                    _("Requester"), _("Request"), _("Guarantor"), _("State"), _("Result"))))
            for entry in list(per_loan.values())[:_MAX_LOG_ROWS]:
                for name, state_label, outcome in entry['items']:
                    out.append('<tr>%s</tr>' % ''.join('<td>%s</td>' % escape(cell) for cell in (
                        entry['requester'], entry['loan'], name, state_label, titles[outcome])))
            out.append('</tbody></table>')

        # every row of the file
        out.append('<h5>%s</h5>' % escape(_("All rows of the file")))
        out.append('<table class="table table-sm"><thead><tr>%s</tr></thead><tbody>' % ''.join(
            '<th>%s</th>' % escape(head) for head in (
                _("Row"), _("Requester"), _("Guarantor"), _("State"), _("Request"), _("Result"))))
        for item in log[:_MAX_LOG_ROWS]:
            result = titles[item['outcome']] + (': %s' % item['note'] if item['note'] else '')
            out.append('<tr>%s</tr>' % ''.join('<td>%s</td>' % escape(cell) for cell in (
                item['line'], item['requester_name'], item['guarantor_name'], item['state_label'],
                item['loan'], result)))
        out.append('</tbody></table>')
        if len(log) > _MAX_LOG_ROWS:
            out.append('<p>%s</p>' % escape(_("Only the first %s rows are listed.") % _MAX_LOG_ROWS))
        return ''.join(out)