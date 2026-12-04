# -*- coding: utf-8 -*-
from odoo import api, fields, models
from collections import Counter
import re
import logging

_logger = logging.getLogger(__name__)


class HrExitInterviewDashboard(models.AbstractModel):
    _name = 'hr.exit.interview.dashboard'
    _description = 'Exit Interview Dashboard Data'

    # ─── DOMAIN BUILDERS ─────────────────────────────────────────────────────

    @api.model
    def _get_work_unit_domain(self, ou_val, prefix=''):
        """
        Build a robust domain to match an interview or line by work unit / operating unit.
        prefix: '' for hr.exit.interview, 'interview_id.' for hr.exit.interview.line.
        """
        if not ou_val or ou_val == 'all':
            return []

        clauses = [
            (f"{prefix}employee_id.department_id.name", "=", ou_val),
            (f"{prefix}employee_id.default_operating_unit_id.name", "=", ou_val),
            (f"{prefix}employee_id.department_id.operating_unit_id.name", "=", ou_val),
            (f"{prefix}employee_id.operating_unit_ids.name", "=", ou_val),
            (f"{prefix}resignation_id.operating_unit_id.name", "=", ou_val),
            (f"{prefix}resignation_id.department_id.name", "=", ou_val),
        ]
        if 'operating_unit_id' in self.env['hr.employee']._fields:
            clauses.append((f"{prefix}employee_id.operating_unit_id.name", "=", ou_val))

        domain = ['|'] * (len(clauses) - 1)
        domain.extend(clauses)
        return domain

    @api.model
    def _get_position_domain(self, pos_val, prefix=''):
        """
        Build a domain matching an employee's job position.
        prefix: '' for hr.exit.interview, 'interview_id.' for hr.exit.interview.line.
        """
        if not pos_val or pos_val == 'all':
            return []

        clauses = [
            (f"{prefix}employee_id.job_id.name", "=", pos_val),
            (f"{prefix}employee_id.job_position.name", "=", pos_val),
        ]
        domain = ['|'] * (len(clauses) - 1)
        domain.extend(clauses)
        return domain

    # ─── FILTER OPTIONS ──────────────────────────────────────────────────────

    @api.model
    def get_filter_options(self):
        """Return distinct values for the filter dropdowns."""
        ou_names = set()

        # 1. Operating units (Work Units)
        if 'operating.unit' in self.env:
            ous = self.env['operating.unit'].search([])
            ou_names.update(ou.name for ou in ous if ou.name)

        # 2. Departments (Work Units / Directorates / Divisions)
        if 'hr.department' in self.env:
            depts = self.env['hr.department'].search([])
            ou_names.update(d.name for d in depts if d.name)

        # 3. Work units from interviews and resignations
        interviews = self.env['hr.exit.interview'].search([])
        for iv in interviews:
            emp = iv.employee_id
            if emp:
                if emp.department_id and emp.department_id.name:
                    ou_names.add(emp.department_id.name)
                if hasattr(emp, 'default_operating_unit_id') and emp.default_operating_unit_id and emp.default_operating_unit_id.name:
                    ou_names.add(emp.default_operating_unit_id.name)
                if hasattr(emp, 'operating_unit_ids') and emp.operating_unit_ids:
                    ou_names.update(ou.name for ou in emp.operating_unit_ids if ou.name)
            resig = iv.resignation_id
            if resig:
                if hasattr(resig, 'operating_unit_id') and resig.operating_unit_id and resig.operating_unit_id.name:
                    ou_names.add(resig.operating_unit_id.name)
                if hasattr(resig, 'department_id') and resig.department_id and resig.department_id.name:
                    ou_names.add(resig.department_id.name)

        ou_opts = [{'value': d, 'label': d} for d in sorted(ou_names)]

        # Separation types (All active ones)
        sep_types = set()
        if 'hr.separation.type' in self.env:
            stypes = self.env['hr.separation.type'].search([])
            sep_types.update(s.name for s in stypes if s.name)
        for iv in interviews:
            if iv.resignation_id and iv.resignation_id.resignation_type_id and iv.resignation_id.resignation_type_id.name:
                sep_types.add(iv.resignation_id.resignation_type_id.name)
        sep_opts = [{'value': s, 'label': s} for s in sorted(sep_types)]

        # Job positions
        positions = set()
        all_jobs = self.env['hr.job'].search([])
        positions.update(j.name for j in all_jobs if j.name)
        for iv in interviews:
            emp = iv.employee_id
            if emp:
                if emp.job_id and emp.job_id.name:
                    positions.add(emp.job_id.name)
                elif hasattr(emp, 'job_position') and emp.job_position and emp.job_position.name:
                    positions.add(emp.job_position.name)
        pos_opts = [{'value': p, 'label': p} for p in sorted(positions)]

        return {
            'operating_units': ou_opts,
            'separation_types': sep_opts,
            'positions': pos_opts,
        }

    # ─── MAIN ANALYTICS ──────────────────────────────────────────────────────

    @api.model
    def get_analytics_data(self, filters=None):
        """
        Compute all analytics for the dashboard.
        filters: dict with optional keys:
            operating_unit - work unit or operating unit name
            position     - job position name
            sep_type     - separation type name
            period       - all | today | this_week | this_month | custom
            date_from    - ISO date string (YYYY-MM-DD) for custom period
            date_to      - ISO date string (YYYY-MM-DD) for custom period
        """
        if filters is None:
            filters = {}

        # ── Build domain ────────────────────────────────────────────────────
        domain = [('state', '=', 'completed')]
        all_domain = [('resignation_id', '!=', False)]

        ou_val = filters.get('operating_unit', '')
        if ou_val and ou_val != 'all':
            ou_domain = self._get_work_unit_domain(ou_val)
            domain.extend(ou_domain)
            all_domain.extend(ou_domain)

        pos_val = filters.get('position', '')
        if pos_val and pos_val != 'all':
            pos_domain = self._get_position_domain(pos_val)
            domain.extend(pos_domain)
            all_domain.extend(pos_domain)

        sep_val = filters.get('sep_type', '')
        if sep_val and sep_val != 'all':
            sep_clause = ('resignation_id.resignation_type_id.name', '=', sep_val)
            domain.append(sep_clause)
            all_domain.append(sep_clause)

        period = (filters.get('period') or 'all').strip().lower()
        d_from, d_to, period_label = self.env['hr.resignation.dashboard']._resolve_period_dates(
            period=period,
            date_from=filters.get('date_from'),
            date_to=filters.get('date_to'),
        )
        if d_from:
            domain.append(('interview_date', '>=', d_from))
            all_domain.append(('interview_date', '>=', d_from))
        if d_to:
            domain.append(('interview_date', '<=', d_to))
            all_domain.append(('interview_date', '<=', d_to))

        period_info = {
            'key': period,
            'date_from': d_from.isoformat() if d_from else '',
            'date_to': d_to.isoformat() if d_to else '',
            'label': period_label,
        }

        interviews = self.env['hr.exit.interview'].search(domain)
        total = len(interviews)

        if total == 0:
            return {
                'kpis': {
                    'total': 0,
                },
                'period': period_info,
                'sections': [],
                'interviews': [],
            }

        lines = self.env['hr.exit.interview.line'].search(
            [('interview_id', 'in', interviews.ids)],
            order='sequence, id',
        )

        # ── Dynamic Section Helpers ──────────────────────────────────────────
        minor_words = {'for', 'and', 'of', 'the', 'in', 'on', 'at', 'to', 'with', 'a', 'an', 'or', 'vs'}

        def _clean_section_title(raw_sec):
            sec = (raw_sec or '').strip()
            if not sec:
                return 'General Questions'
            sec = re.sub(r'^section\s+[a-z0-9]+\s*[:\-–.]\s*', '', sec, flags=re.IGNORECASE).strip()
            if not sec:
                return 'General Questions'
            if sec.isupper():
                words = sec.split()
                titled = []
                for idx, w in enumerate(words):
                    if w in ('&', '/', '-', '–'):
                        titled.append(w)
                    elif idx > 0 and w.lower() in minor_words:
                        titled.append(w.lower())
                    else:
                        titled.append(w.capitalize())
                sec = ' '.join(titled)
            return sec

        def _is_likert_custom(question, q_lines):
            opt_texts = []
            if question and question.option_ids:
                opt_texts.extend(o.name or '' for o in question.option_ids)
            opt_texts.extend(l.answer or '' for l in q_lines if l.answer)
            for t in opt_texts:
                ts = t.strip().lower()
                if re.match(r'^[1-5]\s*[-:]', ts) or 'strongly disagree' in ts or 'strongly agree' in ts:
                    return True
            return False

        def _classify_sentiment(l):
            qt = l.question_type
            if qt == 'rating':
                v = (l.rating_value or '').lower()
                if v in ('excellent', 'good'):
                    return 'pos'
                if v == 'fair':
                    return 'neu'
                if v == 'poor':
                    return 'neg'
                return None
            if qt == 'satisfaction':
                v = (l.satisfaction_value or '').lower()
                if v in ('very_satisfied', 'satisfied'):
                    return 'pos'
                if v == 'neutral':
                    return 'neu'
                if v in ('dissatisfied', 'very_dissatisfied'):
                    return 'neg'
                return None
            if qt == 'agreement':
                v = (l.agreement_value or '').lower()
                if v in ('strongly_agree', 'agree'):
                    return 'pos'
                if v in ('disagree', 'strongly_disagree'):
                    return 'neg'
                return None
            # Custom 1-5 Likert
            ans = (l.answer or (l.choice_id.name if l.choice_id else '') or '').strip().lower()
            if not ans:
                return None
            m = re.match(r'^([1-5])\b', ans)
            if m:
                num = int(m.group(1))
                if num >= 4:
                    return 'pos'
                if num == 3:
                    return 'neu'
                return 'neg'
            if 'disagree' in ans or 'poor' in ans or 'never' in ans:
                return 'neg'
            if 'neutral' in ans or 'fair' in ans:
                return 'neu'
            if 'agree' in ans or 'excellent' in ans or 'good' in ans:
                return 'pos'
            return None

        def _sentiment_summary(qt, pos, neu, neg):
            pos_lbl = 'Positive' if qt == 'rating' else 'Agree'
            neg_lbl = 'Poor' if qt == 'rating' else 'Disagree'
            parts = []
            if pos:
                parts.append(f"{pos} {pos_lbl}")
            if neu:
                parts.append(f"{neu} Neutral")
            if neg:
                parts.append(f"{neg} {neg_lbl}")
            return ' · '.join(parts) if parts else 'No responses'

        # ── Group Lines by Question (preserving sequence order) ──────────────
        q_buckets = {}
        q_order = []
        for l in lines:
            qn = l.question_name or ''
            if isinstance(qn, dict):
                qn = qn.get('en_US', str(qn))
            qn = str(qn).strip()
            if not qn:
                continue
            qkey = f"id:{l.question_id.id}" if l.question_id else f"name:{qn}"
            if qkey not in q_buckets:
                raw_sec = l.section or (l.question_id.section if l.question_id else '') or ''
                q_buckets[qkey] = {
                    'key': qkey,
                    'question': l.question_id,
                    'name': qn,
                    'type': l.question_type,
                    'sequence': l.sequence if l.sequence is not None else (l.question_id.sequence if l.question_id else 999),
                    'section_key': _clean_section_title(raw_sec),
                    'lines': [],
                }
                q_order.append(qkey)
            q_buckets[qkey]['lines'].append(l)

        q_order.sort(key=lambda k: (q_buckets[k]['sequence'], q_buckets[k]['name']))

        # ── Build Per-Section Widgets ────────────────────────────────────────
        donut_colors = ['#425727', '#c17540', '#726732', '#1d2b32', '#541718', '#1e2917']
        sections_map = {}
        section_order = []

        for qkey in q_order:
            qb = q_buckets[qkey]
            sec_title = qb['section_key']
            if sec_title not in sections_map:
                sections_map[sec_title] = {
                    'key': sec_title,
                    'title': sec_title,
                    'q_count': 0,
                    'widgets': [],
                    '_sentiment_rows': [],
                    '_yes_no_rows': [],
                }
                section_order.append(sec_title)

            sec = sections_map[sec_title]
            sec['q_count'] += 1
            qn = qb['name']
            qt = qb['type']
            qls = qb['lines']
            q_rec = qb['question']
            qn_low = qn.lower()

            if qt == 'text':
                texts = []
                for l in qls:
                    txt = (l.text_value or l.answer or '').strip()
                    if txt:
                        texts.append(txt[:180])
                sec['widgets'].append({
                    'kind': 'text_card',
                    'id': qkey,
                    'question': qn,
                    'count': len(texts),
                })

            elif qt in ('boolean', 'boolean_agree'):
                yes_cnt = 0
                no_cnt = 0
                for l in qls:
                    if qt == 'boolean':
                        v = (l.boolean_value or l.answer or '').strip().lower()
                        if v in ('yes', 'true', '1'):
                            yes_cnt += 1
                        elif v in ('no', 'false', '0'):
                            no_cnt += 1
                    else:
                        v = (l.boolean_agree_value or l.answer or '').strip().lower()
                        if v == 'agree':
                            yes_cnt += 1
                        elif v == 'disagree':
                            no_cnt += 1
                tot_yn = yes_cnt + no_cnt
                yes_pct = round(yes_cnt / tot_yn * 100) if tot_yn else 0
                no_pct = 100 - yes_pct if tot_yn else 0
                sec['_yes_no_rows'].append({
                    'id': qkey,
                    'question': qn,
                    'yes_count': yes_cnt,
                    'no_count': no_cnt,
                    'total': tot_yn or total,
                    'yes_pct': yes_pct,
                    'no_pct': no_pct,
                    'summary': f"{yes_cnt} of {tot_yn or total} {'Agree' if qt == 'boolean_agree' else 'Yes'}",
                    'is_agree': (qt == 'boolean_agree'),
                })

            elif qt in ('rating', 'satisfaction', 'agreement') or (qt == 'custom' and _is_likert_custom(q_rec, qls)):
                pos = neu = neg = 0
                for l in qls:
                    bucket = _classify_sentiment(l)
                    if bucket == 'pos':
                        pos += 1
                    elif bucket == 'neu':
                        neu += 1
                    elif bucket == 'neg':
                        neg += 1
                tot_s = pos + neu + neg
                neg_pct = round(neg / tot_s * 100) if tot_s else 0
                neu_pct = round(neu / tot_s * 100) if tot_s else 0
                pos_pct = max(0, 100 - neg_pct - neu_pct) if tot_s else 0
                sec['_sentiment_rows'].append({
                    'id': qkey,
                    'question': qn,
                    'pos': pos,
                    'neu': neu,
                    'neg': neg,
                    'total': tot_s,
                    'neg_pct': neg_pct,
                    'neu_pct': neu_pct,
                    'pos_pct': pos_pct,
                    'summary': _sentiment_summary(qt, pos, neu, neg),
                })

            elif qt == 'custom' and any(k in qn_low for k in ('sector', 'going next', 'joining next', 'destination')):
                counts = {}
                for l in qls:
                    ans = (l.choice_id.name if l.choice_id else l.answer or '').strip()
                    if ans:
                        counts[ans] = counts.get(ans, 0) + 1
                total_dest = sum(counts.values()) or 1
                donuts = []
                for idx, (lbl, cnt) in enumerate(sorted(counts.items(), key=lambda x: x[1], reverse=True)[:6]):
                    donuts.append({
                        'l': lbl,
                        'count': cnt,
                        'total': total_dest,
                        'pct': round(cnt / total_dest * 100),
                        'c': donut_colors[idx % len(donut_colors)],
                    })
                cg_parts = []
                acc = 0
                for idx, d in enumerate(donuts):
                    end = 100 if idx == len(donuts) - 1 else acc + d['pct']
                    cg_parts.append(f"{d['c']} {acc}% {end}%")
                    acc = end
                cg = ','.join(cg_parts) if cg_parts else '#e5e7eb 0% 100%'
                sec['widgets'].append({
                    'kind': 'donut',
                    'id': qkey,
                    'kicker': 'DROPDOWN',
                    'question': qn,
                    'subtitle': 'Destination sector',
                    'donuts': donuts,
                    'cg': cg,
                })

            else:
                # Checkbox (multi-select) or Custom single-choice
                counts = {}
                opt_seq = {}
                if qt == 'custom' and q_rec and q_rec.option_ids:
                    for idx, opt in enumerate(q_rec.option_ids):
                        oname = (opt.name or '').strip()
                        if oname:
                            counts.setdefault(oname, 0)
                            opt_seq[oname] = idx
                for l in qls:
                    if qt == 'checkbox':
                        if l.choice_ids:
                            chosen = [o.name.strip() for o in l.choice_ids if o.name and o.name.strip()]
                        elif l.answer:
                            chosen = [x.strip() for x in l.answer.split(',') if x.strip()]
                        else:
                            chosen = []
                        for ch in set(chosen):
                            counts[ch] = counts.get(ch, 0) + 1
                    else:
                        ans = (l.choice_id.name if l.choice_id else l.answer or '').strip()
                        if ans:
                            counts[ans] = counts.get(ans, 0) + 1
                sorted_opts = sorted(
                    counts.items(),
                    key=lambda item: (-item[1], opt_seq.get(item[0], 999), item[0]),
                )
                bars = [
                    {
                        'l': lbl,
                        'count': cnt,
                        'total': total,
                        'pct': round(cnt / total * 100) if total else 0,
                    }
                    for lbl, cnt in sorted_opts
                ]
                sec['widgets'].append({
                    'kind': 'choice_bars',
                    'id': qkey,
                    'kicker': 'MULTIPLE CHOICE · SELECT ALL THAT APPLY' if qt == 'checkbox' else 'SINGLE CHOICE',
                    'question': qn,
                    'subtitle': f"Share of {total} respondents",
                    'bars': bars,
                    'collapsible': (qt == 'checkbox' and len(bars) > 4),
                })

        # ── Assemble Grouped Section Cards + Responsive 6-Column Spans ───────
        sections = []
        for s_title in section_order:
            sec = sections_map[s_title]
            cards = list(sec['widgets'])

            if sec['_yes_no_rows']:
                is_agree_only = all(r['is_agree'] for r in sec['_yes_no_rows'])
                cards.append({
                    'kind': 'yes_no_card',
                    'id': f"yn_{s_title}",
                    'kicker': 'AGREE / DISAGREE' if is_agree_only else 'YES / NO',
                    'question': 'Response summary' if is_agree_only else 'Would you…',
                    'subtitle': 'Green = Agree · Red = Disagree' if is_agree_only else 'Green = Yes · Red = No',
                    'rows': sec['_yes_no_rows'],
                })

            if sec['_sentiment_rows']:
                has_rating = any('Positive' in r['summary'] or 'Poor' in r['summary'] for r in sec['_sentiment_rows'])
                has_neu = any(r['neu'] > 0 for r in sec['_sentiment_rows'])
                sub_parts = ['Red = Disagree / Poor' if has_rating else 'Red = Disagree']
                if has_neu or has_rating:
                    sub_parts.append('Amber = Neutral')
                sub_parts.append('Green = Agree / Good' if has_rating else 'Green = Agree')
                cards.append({
                    'kind': 'sentiment_card',
                    'id': f"sent_{s_title}",
                    'kicker': 'RESPONSE BREAKDOWN · COUNTS',
                    'question': f"{s_title} ratings",
                    'subtitle': ' · '.join(sub_parts),
                    'rows': sec['_sentiment_rows'],
                })

            # Order cards cleanly inside each section and assign 6-column spans
            sent_cards = [c for c in cards if c['kind'] == 'sentiment_card']
            text_cards = [c for c in cards if c['kind'] == 'text_card']
            yn_cards = [c for c in cards if c['kind'] == 'yes_no_card']
            donut_cards = [c for c in cards if c['kind'] == 'donut']
            choice_cards = [c for c in cards if c['kind'] == 'choice_bars']

            items = []

            # Case 1: Large checkbox/choice on left spanning rows beside stacked Yes/No + text cards
            if len(choice_cards) == 1 and not donut_cards and not sent_cards and yn_cards and text_cards:
                right_cards = yn_cards + text_cards
                items.append(dict(choice_cards[0], span=3, row_span=len(right_cards)))
                for rc in right_cards:
                    items.append(dict(rc, span=3))
            else:
                # Pair donuts + choice_bars cleanly (3+3 for 2 cards, 2+2+2 for 3 choice cards)
                non_sent = donut_cards + choice_cards + yn_cards
                if len(non_sent) == 3 and all(c['kind'] in ('choice_bars', 'donut', 'yes_no_card') for c in non_sent):
                    for c in non_sent:
                        items.append(dict(c, span=2))
                else:
                    idx = 0
                    while idx < len(non_sent):
                        if idx + 1 < len(non_sent):
                            items.append(dict(non_sent[idx], span=3))
                            items.append(dict(non_sent[idx + 1], span=3))
                            idx += 2
                        else:
                            # Pair single leftover choice/yn with text_card if available and no sentiment card
                            if not sent_cards and text_cards:
                                items.append(dict(non_sent[idx], span=4))
                                items.append(dict(text_cards.pop(0), span=2))
                            else:
                                items.append(dict(non_sent[idx], span=6))
                            idx += 1

                # Pair sentiment_card (span 4) with text_card (span 2)
                for sc in sent_cards:
                    if text_cards:
                        items.append(dict(sc, span=4))
                        items.append(dict(text_cards.pop(0), span=2))
                    else:
                        items.append(dict(sc, span=6))

                # Any remaining text cards
                if text_cards:
                    span_val = 2 if len(text_cards) == 3 else (3 if len(text_cards) in (2, 4) else 6)
                    for tc in text_cards:
                        items.append(dict(tc, span=span_val))

            sections.append({
                'key': sec['key'],
                'title': sec['title'],
                'q_count': sec['q_count'],
                'items': items,
            })

        # ── Interview list for Employee Report / List tab ────────────────────
        interview_list = []
        for i in interviews:
            emp = i.employee_id
            pos_name = (emp.job_id.name if emp.job_id else False) or (emp.job_position.name if hasattr(emp, 'job_position') and emp.job_position else False) or '—'
            dept_name = emp.department_id.name if emp.department_id else ''
            ou_name = (
                (emp.default_operating_unit_id.name if hasattr(emp, 'default_operating_unit_id') and emp.default_operating_unit_id else False)
                or (emp.department_id.operating_unit_id.name if emp.department_id and hasattr(emp.department_id, 'operating_unit_id') and emp.department_id.operating_unit_id else False)
                or (i.resignation_id.operating_unit_id.name if i.resignation_id and hasattr(i.resignation_id, 'operating_unit_id') and i.resignation_id.operating_unit_id else False)
                or ''
            )
            interview_list.append({
                'id': i.id,
                'name': emp.name or '—',
                'emp_id': str(emp.barcode or i.id),
                'position': pos_name,
                'department': dept_name or ou_name or '—',
                'work_unit': ou_name or dept_name or '—',
                'date': i.interview_date.strftime('%d %b %Y') if i.interview_date else '—',
                'state': i.state,
                'resignation_id': i.resignation_id.id if i.resignation_id else False,
            })

        return {
            'kpis': {
                'total': total,
            },
            'period': period_info,
            'sections': sections,
            'interviews': interview_list,
        }
    @api.model
    def get_employee_report(self, interview_id=False):
        def _build_question_item(q_id, question, q_type, q_type_label, answer='', options=None, rating_val=0):
            return {
                'id': q_id,
                'question': question,
                'answer': answer or '',
                'type': q_type,
                'type_label': q_type_label,
                'options': options or [],
                'rating_val': rating_val,
            }

        rating_types = ('rating', 'satisfaction', 'agreement')
        if not interview_id:
            template = self.env['hr.exit.interview.template'].sudo().search([('active', '=', True)], order='sequence, name, id', limit=1)
            q_reason = []
            q_rating = []
            if template:
                q_type_sel = dict(self.env['hr.exit.interview.question']._fields['question_type'].selection)
                for q in template.question_ids.filtered('active'):
                    item = _build_question_item(
                        f'tpl_{q.id}', q.name, q.question_type,
                        q_type_sel.get(q.question_type, ''),
                    )
                    if q.question_type in rating_types:
                        q_rating.append(item)
                    else:
                        q_reason.append(item)
            return {
                'id': False, 'emp_name': '',
                'emp_id': '',
                'job': '',
                'dept': '',
                'branch': '',
                'sep_type': '',
                'tenure': '',
                'last_day': '',
                'questions_reason': q_reason,
                'questions_rating': q_rating,
            }

        interview = self.env['hr.exit.interview'].browse(interview_id)
        if not interview.exists():
            return self.get_employee_report(False)

        emp = interview.employee_id
        resig = interview.resignation_id

        # Group lines
        q_reason = []
        q_rating = []
        map_val = {'excellent': 5, 'good': 4, 'fair': 3, 'poor': 1}
        sat_map = {'very_satisfied': 5, 'satisfied': 4, 'neutral': 3, 'dissatisfied': 2, 'very_dissatisfied': 1}
        ag_map = {'strongly_agree': 5, 'agree': 4, 'neutral': 3, 'disagree': 2, 'strongly_disagree': 1}
        q_type_sel = dict(self.env['hr.exit.interview.line']._fields['question_type'].selection)

        for line in interview.line_ids:
            opts = []
            r_val = 0
            if line.question_type == 'rating':
                r_val = map_val.get(line.rating_value, 0)
            elif line.question_type == 'satisfaction':
                r_val = sat_map.get(line.satisfaction_value, 0)
            elif line.question_type == 'agreement':
                r_val = ag_map.get(line.agreement_value, 0)
            elif line.question_type in ('custom', 'checkbox') and line.answer:
                opts = [{'name': line.answer, 'selected': True}]

            item = _build_question_item(
                line.id, line.question_name, line.question_type,
                q_type_sel.get(line.question_type, ''),
                answer=line.answer or '', options=opts, rating_val=r_val,
            )
            if line.question_type in rating_types:
                q_rating.append(item)
            else:
                q_reason.append(item)

        pos_name = (emp.job_id.name if emp.job_id else False) or (emp.job_position.name if hasattr(emp, 'job_position') and emp.job_position else False) or 'N/A'
        dept_name = emp.department_id.name if emp.department_id else 'N/A'
        branch_name = (
            (emp.department_id.operating_unit_id.name if emp.department_id and hasattr(emp.department_id, 'operating_unit_id') and emp.department_id.operating_unit_id else False)
            or (emp.default_operating_unit_id.name if hasattr(emp, 'default_operating_unit_id') and emp.default_operating_unit_id else False)
            or (resig.operating_unit_id.name if resig and hasattr(resig, 'operating_unit_id') and resig.operating_unit_id else False)
            or dept_name
        )

        return {
            'id': interview.id, 'emp_name': emp.name,
            'emp_id': emp.barcode or 'N/A',
            'job': pos_name,
            'dept': dept_name,
            'branch': branch_name,
            'sep_type': resig.resignation_type_id.name if resig and resig.resignation_type_id else 'N/A',
            'tenure': '0 Years' if not getattr(emp, 'first_contract_date', None) and not emp.date_start else 'N/A',
            'last_day': resig.release_date.strftime('%d %b %Y') if resig and resig.release_date else 'N/A',
            'questions_reason': q_reason,
            'questions_rating': q_rating,
        }
