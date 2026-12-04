from datetime import timedelta

from odoo import api, fields, models, tools


class ReslDashboard(models.Model):
    """Read-only reporting view of every saved loan request, one row per loan,
    with the level (Head Office / District / Branch), the district, the branch
    and the amounts split into ongoing / disbursed / rejected. Feeds the
    RESL Dashboard (graph + pivot + list)."""
    _name = 'resl.dashboard'
    _description = 'RESL Dashboard'
    _auto = False
    _order = 'event_date desc, id desc'

    name = fields.Char(string="Reference", readonly=True)
    employee_id = fields.Many2one('hr.employee', string="Requester", readonly=True)
    operating_unit_id = fields.Many2one('operating.unit', string="Branch / Work Unit", readonly=True)
    district_id = fields.Many2one('operating.unit', string="District", readonly=True)
    level = fields.Selection([
        ('head_office', 'Head Office'),
        ('district', 'District'),
        ('branch', 'Branch'),
    ], string="Level", readonly=True)
    stage = fields.Selection([
        ('ongoing', 'Ongoing'),
        ('disbursed', 'Disbursed'),
        ('rejected', 'Rejected'),
    ], string="Stage", readonly=True)
    progress_status = fields.Selection([
        ('requested', 'Requested'),
        ('accepted', 'Accepted'),
        ('submitted', 'Submitted'),
        ('approved', 'Approved'),
        ('disbursed', 'Disbursed'),
        ('rejected', 'Rejected'),
    ], string="Progress", readonly=True)
    request_date = fields.Date(string="Request Date", readonly=True)
    disbursement_date = fields.Date(string="Disbursement Date", readonly=True)
    event_date = fields.Date(
        string="Date", readonly=True,
        help="Disbursement date for disbursed loans, request date for all others.")
    date_from = fields.Date(string="From date", readonly=True)
    date_to = fields.Date(string="To date", readonly=True)
    currency_id = fields.Many2one('res.currency', readonly=True)
    amount = fields.Monetary(string="Amount", readonly=True, currency_field='currency_id',
                             help="Approved amount, or the requested amount while not yet approved.")
    ongoing_count = fields.Integer(string="Ongoing Requests", readonly=True)
    requested_count = fields.Integer(
        string="Not Accepted Yet", readonly=True,
        help="Ongoing requests still waiting for the guarantors to accept.")
    accepted_count = fields.Integer(
        string="Accepted", readonly=True,
        help="Ongoing requests accepted by all guarantors, not yet submitted for approval.")
    submitted_count = fields.Integer(
        string="Submitted", readonly=True,
        help="Ongoing requests submitted and waiting for the approver.")
    approved_count = fields.Integer(
        string="Approved", readonly=True,
        help="Ongoing requests approved and waiting for disbursement.")
    disbursed_count = fields.Integer(string="Disbursed Requests", readonly=True)
    disbursed_amount = fields.Monetary(string="Disbursed Amount", readonly=True, currency_field='currency_id')
    rejected_count = fields.Integer(string="Rejected Requests", readonly=True)
    total_count = fields.Integer(string="Requests", readonly=True)

    def init(self):
        tools.drop_view_if_exists(self.env.cr, self._table)
        self.env.cr.execute("""
            CREATE OR REPLACE VIEW %s AS (
                SELECT
                    l.id AS id,
                    l.name AS name,
                    l.employee_id AS employee_id,
                    l.operating_unit_id AS operating_unit_id,
                    CASE
                        WHEN ou.work_unit_type IN ('district_office', 'regional_office') THEN ou.id
                        WHEN p1.work_unit_type IN ('district_office', 'regional_office') THEN p1.id
                        WHEN p2.work_unit_type IN ('district_office', 'regional_office') THEN p2.id
                    END AS district_id,
                    CASE
                        WHEN ou.work_unit_type = 'head_office' THEN 'head_office'
                        WHEN ou.work_unit_type IN ('district_office', 'regional_office') THEN 'district'
                        ELSE 'branch'
                    END AS level,
                    CASE
                        WHEN l.progress_status = 'disbursed' THEN 'disbursed'
                        WHEN l.progress_status = 'rejected' THEN 'rejected'
                        ELSE 'ongoing'
                    END AS stage,
                    l.progress_status AS progress_status,
                    l.request_date AS request_date,
                    l.disbursement_date AS disbursement_date,
                    CASE WHEN l.progress_status = 'disbursed'
                         THEN COALESCE(l.disbursement_date, l.request_date)
                         ELSE l.request_date END AS event_date,
                    CASE WHEN l.progress_status = 'disbursed'
                         THEN COALESCE(l.disbursement_date, l.request_date)
                         ELSE l.request_date END AS date_from,
                    CASE WHEN l.progress_status = 'disbursed'
                         THEN COALESCE(l.disbursement_date, l.request_date)
                         ELSE l.request_date END AS date_to,
                    l.currency_id AS currency_id,
                    COALESCE(NULLIF(l.approved_amount, 0), l.requested_amount, 0) AS amount,
                    CASE WHEN COALESCE(l.progress_status, '') NOT IN ('disbursed', 'rejected')
                         THEN 1 ELSE 0 END AS ongoing_count,
                    CASE WHEN l.progress_status = 'requested' THEN 1 ELSE 0 END AS requested_count,
                    CASE WHEN l.progress_status = 'accepted' THEN 1 ELSE 0 END AS accepted_count,
                    CASE WHEN l.progress_status = 'submitted' THEN 1 ELSE 0 END AS submitted_count,
                    CASE WHEN l.progress_status = 'approved' THEN 1 ELSE 0 END AS approved_count,
                    CASE WHEN l.progress_status = 'disbursed' THEN 1 ELSE 0 END AS disbursed_count,
                    CASE WHEN l.progress_status = 'disbursed'
                         THEN COALESCE(NULLIF(l.approved_amount, 0), l.requested_amount, 0)
                         ELSE 0 END AS disbursed_amount,
                    CASE WHEN l.progress_status = 'rejected' THEN 1 ELSE 0 END AS rejected_count,
                    1 AS total_count
                FROM resl_loan l
                LEFT JOIN operating_unit ou ON ou.id = l.operating_unit_id
                LEFT JOIN operating_unit p1 ON p1.id = ou.parent_unit
                LEFT JOIN operating_unit p2 ON p2.id = p1.parent_unit
                WHERE l.custom_saved IS TRUE
                  AND l.del_flag IS NOT TRUE
                  AND l.status != 'draft'
            )""" % self._table)

    # ── data for the dashboard screen ──────────────────────────────────────
    @api.model
    def _dash_period(self, f):
        today = fields.Date.context_today(self)
        period = f.get('period') or 'all'
        if period == 'today':
            return today, today
        if period == 'week':
            start = today - timedelta(days=today.weekday())
            return start, start + timedelta(days=6)
        if period == 'month':
            start = today.replace(day=1)
            nxt = (start + timedelta(days=32)).replace(day=1)
            return start, nxt - timedelta(days=1)
        if period == 'year':
            return today.replace(month=1, day=1), today.replace(month=12, day=31)
        if period == 'range':
            return (f.get('date_from') or False), (f.get('date_to') or False)
        return False, False

    @api.model
    def _dash_domain(self, f, skip=()):
        dom = []
        if f.get('level') in ('head_office', 'district', 'branch') and 'level' not in skip:
            dom.append(('level', '=', f['level']))
        d_from, d_to = self._dash_period(f)
        if d_from:
            dom.append(('event_date', '>=', d_from))
        if d_to:
            dom.append(('event_date', '<=', d_to))
        if f.get('district_id') and 'district' not in skip:
            dom.append(('district_id', '=', int(f['district_id'])))
        if f.get('branch_id') and 'branch' not in skip:
            dom.append(('operating_unit_id', '=', int(f['branch_id'])))
        return dom

    @api.model
    def open_loans(self, domain=None, name="Requests", resigning=False):
        """Action that opens the real loan requests (list / kanban / form ...,
        exactly like All Loans) behind a dashboard number, so a request can be
        opened from the dashboard and approved there."""
        self.check_access('read')
        dom = [tuple(t) if isinstance(t, (list, tuple)) else t for t in (domain or [])]
        if resigning:
            dom.append(('id', 'in', self.env['resl.loan']._resigning_loan_ids()))
        ids = self.search(dom).ids
        return {
            'type': 'ir.actions.act_window',
            'name': name,
            'res_model': 'resl.loan',
            'views': [[False, 'list'], [False, 'kanban'], [False, 'form'],
                      [False, 'pivot'], [False, 'graph']],
            'search_view_id': [self.env.ref('resl.view_resl_loan_search').id, 'search'],
            'domain': [('id', 'in', ids)],
            'context': {'resl_check_on_new': True},
            'target': 'current',
        }

    @api.model
    def get_dashboard_data(self, filters=None):
        # only the people selected in HO Setup (group_resl_dashboard) and the
        # Odoo administrator may read the dashboard figures
        self.check_access('read')
        f = filters or {}
        names = ['ongoing_count', 'requested_count', 'accepted_count', 'submitted_count',
                 'approved_count', 'disbursed_count', 'disbursed_amount', 'rejected_count',
                 'total_count']
        aggs = ['%s:sum' % n for n in names]

        def pack(row):
            return {n: (row[i] or 0) for i, n in enumerate(names)}

        dom = self._dash_domain(f)
        rows = self._read_group(dom, [], aggs)
        totals = pack(rows[0]) if rows and rows[0] else pack([0] * len(names))

        # requests with a guarantor who has a release date (leaving the Bank)
        leaving_ids = self.env['resl.loan']._resigning_loan_ids()
        totals['resigning_count'] = (
            self.search_count(dom + [('id', 'in', leaving_ids)]) if leaving_ids else 0)

        # breakdown table
        group = f.get('group') or 'level'
        gfield = {'level': 'level', 'head_office': 'operating_unit_id', 'district': 'district_id',
                  'branch': 'operating_unit_id'}.get(group, 'level')
        bdom_extra = {'head_office': [('level', '=', 'head_office')],
                      'branch': [('level', '=', 'branch')]}.get(group, [])
        level_labels = dict(self._fields['level'].selection)
        breakdown = []
        for res in self._read_group(dom + bdom_extra, [gfield], aggs, order=gfield):
            key = res[0]
            if gfield == 'level':
                label = level_labels.get(key, key or '-')
            else:
                if key:
                    label = key.display_name
                elif group == 'district':
                    label = 'Head Office / no district'
                else:
                    label = 'Not assigned'
            item = pack(res[1:])
            item['label'] = label
            # domain of the row, so a click on a number opens exactly those requests
            item['domain'] = [[gfield, '=', key.id if hasattr(key, 'id') else (key or False)]] + \
                [list(t) for t in bdom_extra]
            breakdown.append(item)

        # trend by day / week / month / year
        bucket = f.get('bucket') or 'month'
        if bucket not in ('day', 'week', 'month', 'year'):
            bucket = 'month'
        fmt = {'day': '%d %b %Y', 'week': 'Week of %d %b %Y',
               'month': '%b %Y', 'year': '%Y'}[bucket]
        trend = []
        spec = 'event_date:%s' % bucket
        for res in self._read_group(dom, [spec], aggs, order='%s asc' % spec):
            item = pack(res[1:])
            item['label'] = res[0].strftime(fmt) if res[0] else '-'
            trend.append(item)

        # drop-down choices (kept independent of the district / branch picked)
        districts = [{'id': r[0].id, 'name': r[0].display_name}
                     for r in self._read_group(
                         self._dash_domain(f, skip=('level', 'district', 'branch')) + [('district_id', '!=', False)],
                         ['district_id'], ['__count'], order='district_id') if r[0]]
        bdom = self._dash_domain(f, skip=('level', 'branch')) + [('level', '=', 'branch')]
        branches = [{'id': r[0].id, 'name': r[0].display_name}
                    for r in self._read_group(bdom, ['operating_unit_id'], ['__count'],
                                              order='operating_unit_id') if r[0]]
        d_from, d_to = self._dash_period(f)
        return {
            'totals': totals,
            'breakdown': breakdown,
            'trend': trend,
            'districts': districts,
            'branches': branches,
            'domain': [list(t) for t in dom],
            'currency': self.env.company.currency_id.symbol or '',
            'date_from': str(d_from) if d_from else '',
            'date_to': str(d_to) if d_to else '',
        }
