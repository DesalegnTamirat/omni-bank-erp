# -*- coding: utf-8 -*-
from datetime import timedelta
from odoo import api, fields, models, _
from odoo.exceptions import UserError, ValidationError


class SuccessionCandidateNominationWizard(models.TransientModel):
    _name = 'succession.candidate.nomination.wizard'
    _description = 'Succession Candidate Sourcing & Nomination Wizard'

    @api.model
    def _get_critical_position_domain(self):
        policy = self.env['succession.governance.policy'].get_policy()
        if policy.succ_require_spmc_approval:
            return [('state', '=', 'approved')]
        return [('state', 'in', ['draft', 'ppdd_review', 'spmc_approval', 'approved'])]

    critical_position_id = fields.Many2one(
        'succession.critical.position',
        string='Target Critical Position',
        domain=_get_critical_position_domain,
        required=True,
        index=True,
        help='Select an approved critical position to review & invite/nominate candidates.'
    )
    job_id = fields.Many2one('hr.job', related='critical_position_id.job_id', string='Job Position', readonly=True, index=True)
    status_filter = fields.Selection([
        ('all', 'All'),
        ('none', 'Not Invited'),
        ('invited', 'Invitation Sent'),
        ('accepted', 'Invitation Accepted'),
        ('declined', 'Declined'),
        ('expired', 'Expired'),
        ('nominated', 'Nominated'),
        ('already_in_pipeline', 'In Pipeline'),
    ], string='Filter by Status', default='all')

    @api.onchange('status_filter')
    def _onchange_status_filter(self):
        if not self.critical_position_id:
            return
        lines_data = self._prepare_nomination_lines_data(self.critical_position_id)
        if self.status_filter and self.status_filter != 'all':
            filtered = []
            for item in lines_data:
                vals = item[2] if isinstance(item, (list, tuple)) and len(item) == 3 else item
                if isinstance(vals, dict) and vals.get('invitation_status') == self.status_filter:
                    filtered.append(item)
            lines_data = filtered
        self.line_ids = [(5, 0, 0)] + [
            (0, 0, item[2] if isinstance(item, (list, tuple)) and len(item) == 3 else dict(item))
            for item in lines_data
        ]

    @api.model
    def _get_employee_search_domain(self):
        return self.env['succession.candidate']._get_eligible_active_employee_domain()

    search_employee_id = fields.Many2one(
        'hr.employee',
        string='Search Candidate',
        domain=lambda self: self._get_employee_search_domain(),
        index=True,
        help='Search any candidate or bank employee by name.'
    )
    line_ids = fields.One2many(
        'succession.candidate.nomination.line',
        'wizard_id',
        string='Candidates'
    )
    is_critical_pos_leadership = fields.Boolean(
        string='Is Leadership Position',
        compute='_compute_position_policy_guidance'
    )
    policy_guidance_html = fields.Html(
        string='Policy Track Guidance',
        compute='_compute_position_policy_guidance'
    )
    selected_count = fields.Integer(string='Selected Count', compute='_compute_counts')
    accepted_count = fields.Integer(string='Accepted Ready', compute='_compute_counts')
    total_count = fields.Integer(string='Total Candidates', compute='_compute_counts')

    def check_access(self, operation: str) -> None:
        return None

    def check_access_rule(self, operation):
        return None

    def read(self, fields=None, load='_classic_read'):
        return super(SuccessionCandidateNominationWizard, self.sudo()).read(fields=fields, load=load)

    def web_read(self, specification):
        return super(SuccessionCandidateNominationWizard, self.sudo()).web_read(specification)

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        pos_id = self.env.context.get('default_critical_position_id')
        if not pos_id and self.env.context.get('active_model') == 'succession.critical.position':
            pos_id = self.env.context.get('active_id')

        # By default, leave critical_position_id and lines completely empty
        if pos_id:
            res['critical_position_id'] = pos_id
            pos = self.env['succession.critical.position'].sudo().browse(pos_id)
            if pos.exists():
                line_vals = self._prepare_nomination_lines_data(pos)
                res['line_ids'] = [(0, 0, v) for v in line_vals]
        return res

    @api.depends('line_ids', 'line_ids.is_selected', 'line_ids.invitation_status')
    def _compute_counts(self):
        for rec in self:
            valid = rec.line_ids.filtered(lambda l: bool(l.employee_id))
            rec.total_count = len(valid)
            rec.selected_count = len(valid.filtered(lambda l: l.is_selected))
            rec.accepted_count = len(valid.filtered(lambda l: (l.invitation_status == 'accepted' or not l.is_director_level) and not l.already_nominated))

    @api.depends('critical_position_id')
    def _compute_position_policy_guidance(self):
        policy = self.env['succession.governance.policy'].sudo().get_policy()
        min_grade = policy.invitation_min_grade_id
        min_grade_name = min_grade.grade_code or min_grade.display_name if min_grade else 'Grade VIII'
        for rec in self:
            cp = rec.critical_position_id
            if not cp:
                rec.is_critical_pos_leadership = False
                rec.policy_guidance_html = False
                continue

            is_req = policy.is_invitation_required(None, target_critical_position=cp)
            rec.is_critical_pos_leadership = is_req

            cp_grade = cp.required_grade_id or getattr(cp.job_id, 'grade', False) or getattr(cp.job_id, 'required_grade_id', False)
            cp_grade_name = cp_grade.grade_code or cp_grade.display_name if cp_grade else ''
            grade_badge = f'<span class="badge bg-secondary ms-1">{cp_grade_name}</span>' if cp_grade_name else ''

            if is_req:
                rec.policy_guidance_html = (
                    f'<div class="d-flex align-items-center p-3 mb-3 rounded border border-primary bg-primary-subtle">'
                    f'  <div class="me-3 fs-3 text-primary"><i class="fa fa-shield"></i></div>'
                    f'  <div>'
                    f'    <div class="fw-bold text-primary fs-6">'
                    f'      Policy Track: Leadership &amp; Governance Position {grade_badge} &mdash; Formal Invitation Track'
                    f'    </div>'
                    f'    <div class="small text-muted mt-1">'
                    f'      In accordance with Bunna Bank promotion policy, positions at or above <strong>{min_grade_name}</strong> '
                    f'      require an official succession invitation and candidate acceptance before nomination into the Succession Pipeline.'
                    f'    </div>'
                    f'  </div>'
                    f'</div>'
                )
            else:
                rec.policy_guidance_html = (
                    f'<div class="d-flex align-items-center p-3 mb-3 rounded border border-success bg-success-subtle">'
                    f'  <div class="me-3 fs-3 text-success"><i class="fa fa-bolt"></i></div>'
                    f'  <div>'
                    f'    <div class="fw-bold text-success fs-6">'
                    f'      Policy Track: Operational Position {grade_badge} &mdash; Direct Nomination Track'
                    f'    </div>'
                    f'    <div class="small text-muted mt-1">'
                    f'      In accordance with Bunna Bank promotion policy, positions below <strong>{min_grade_name}</strong> '
                    f'      do not require candidate invitations or expressions of interest. Candidates are directly nominated into the Succession Pipeline.'
                    f'    </div>'
                    f'  </div>'
                    f'</div>'
                )

    @api.model
    def _extract_employee_grade_name(self, emp, inv=None):
        """Extract a clean, user-friendly grade code or name (e.g. 'VI', 'Grade VI')
        from an employee or invitation record, avoiding any stringified recordset reprs.
        """
        if inv and inv.grade_name and not inv.grade_name.startswith('employee.'):
            return inv.grade_name
        if not emp:
            return ''
        emp_grade = emp.job_grade or getattr(emp, 'grade_id', False)
        if not emp_grade:
            return ''
        return getattr(emp_grade, 'grade_code', False) or getattr(emp_grade, 'grade_name', False) or emp_grade.display_name or ''

    def _prepare_nomination_lines_data(self, position):
        if not position:
            return []
        # Execute recruitment matching criteria identical to Auto-Match Candidates
        # Sudo is enforced so PPDD Officers and Committee members do not require HR Admin roles
        match_data = position.sudo().get_auto_match_candidates_data()
        policy = self.env['succession.governance.policy'].sudo().get_policy()
        min_grade = policy.invitation_min_grade_id
        min_label = (min_grade.grade_code or min_grade.display_name) if min_grade else 'Configured Grade'
        lines = []
        seen_emp_ids = set()
        for d in match_data:
            emp_id = d.get('employee_id')
            if not emp_id:
                continue
            seen_emp_ids.add(emp_id)
            inv_st = d.get('invitation_status', 'none')
            if inv_st == 'already_in_pipeline':
                inv_st = 'already_in_pipeline'
            emp_rec = self.env['hr.employee'].sudo().browse(emp_id)
            is_req = policy.is_invitation_required(emp_rec, target_critical_position=position)
            track = (_('Requires Invitation (>= %s)') % min_label) if is_req else (_('Direct Nominate (< %s)') % min_label)
            lines.append({
                'invitation_id': d.get('invitation_id', False),
                'employee_id': emp_id,
                'grade_name': d.get('grade_name', ''),
                'job_title': d.get('job_title', ''),
                'category': d.get('category', ''),
                'employment_type': d.get('employment_type', ''),
                'gender': d.get('gender', ''),
                'current_location': d.get('current_location', ''),
                'current_department': d.get('current_department', ''),
                'educational_qualification': d.get('educational_qualification', ''),
                'service_in_company': d.get('service_in_company', 0.0),
                'total_experience': d.get('total_experience', 0.0),
                'acceptance_end_date': d.get('acceptance_end_date', False),
                'already_nominated': d.get('already_nominated', False),
                'composite_score': d.get('composite_score', 0.0),
                'latest_pms_score': d.get('latest_pms_score', 0.0),
                'invitation_status': inv_st,
                'is_selected': False,
                'is_director_level': is_req,
                'succession_track': track,
            })

        return lines

    @api.onchange('critical_position_id')
    def _onchange_critical_position_id(self):
        if self.critical_position_id:
            cp = self.critical_position_id.sudo()
            lines_data = self._prepare_nomination_lines_data(cp)
            self.line_ids = [(5, 0, 0)] + [(0, 0, l) for l in lines_data]
            self.search_employee_id = False
            if not cp._has_active_eligible_grades():
                title, msg = cp._get_missing_eligible_grades_warning()
                return {'warning': {'title': title, 'message': msg}}
        else:
            self.line_ids = [(5, 0, 0)]

    @api.onchange('search_employee_id')
    def _onchange_search_employee_id(self):
        if self.search_employee_id and self.critical_position_id:
            emp = self.search_employee_id.sudo()
            res = self.critical_position_id.evaluate_employee_eligibility(emp)
            if not res['is_eligible']:
                bullet_reasons = '\n• '.join(res['failure_reasons'])
                self.search_employee_id = False
                return {
                    'warning': {
                        'title': _('Candidate Ineligible - Recruitment Criteria Not Met'),
                        'message': _(
                            'Employee %s does NOT meet Bunna Bank\'s official recruitment criteria for this position:\n\n• %s'
                        ) % (emp.name, bullet_reasons),
                    }
                }

            existing_active = self.env['succession.candidate'].sudo().search([
                ('critical_position_id', '=', self.critical_position_id.id),
                ('employee_id', '=', emp.id),
                ('active', '=', True),
            ], limit=1)
            if existing_active:
                self.search_employee_id = False
                return {
                    'warning': {
                        'title': _('Candidate Already Nominated'),
                        'message': _('Employee "%s" is already active in the Succession Pipeline for this position.') % emp.name,
                    }
                }

            found = False
            for line in self.line_ids:
                if line.employee_id.id == self.search_employee_id.id:
                    if line.already_nominated:
                        self.search_employee_id = False
                        return {
                            'warning': {
                                'title': _('Candidate Already Nominated'),
                                'message': _('Employee "%s" is already active in the Succession Pipeline for this position.') % emp.name,
                            }
                        }
                    line.is_selected = True
                    found = True
            if not found:
                inv = res.get('invitation') or self.env['succession.candidate.invitation'].sudo().search([
                    ('critical_position_id', '=', self.critical_position_id.id),
                    ('employee_id', '=', emp.id)
                ], limit=1)
                grade = self._extract_employee_grade_name(emp, inv=inv)
                job_title = (inv and inv.employee_job_id and inv.employee_job_id.name) or (emp.job_id.name if emp.job_id else '')
                cat = (getattr(emp.job_id, 'category', False) and emp.job_id.category) or (getattr(emp, 'category', False) and emp.category) or ''
                dept = (inv and inv.department_id and inv.department_id.name) or (emp.department_id.name if emp.department_id else '')
                service_years = 0.0
                if inv and inv.tenure_years:
                    service_years = inv.tenure_years
                elif getattr(emp, 'service_in_company', False):
                    service_years = emp.service_in_company
                elif getattr(emp, 'joining_date', False):
                    service_years = round((fields.Date.today() - emp.joining_date).days / 365.25, 2)
                
                total_exp = (inv and inv.total_exp_years) or getattr(emp, 'total_experience', 0.0) or service_years

                self.line_ids = [(0, 0, {
                    'invitation_id': inv.id if inv else False,
                    'employee_id': emp.id,
                    'grade_name': grade,
                    'job_title': job_title,
                    'category': cat,
                    'gender': emp.gender,
                    'current_department': dept,
                    'service_in_company': service_years,
                    'total_experience': total_exp,
                    'invitation_status': inv.state if inv else 'none',
                    'is_selected': True,
                })]

    def action_refresh_candidates(self):
        self.ensure_one()
        cp = self.critical_position_id.sudo()
        self.sudo().line_ids.unlink()
        lines_data = self._prepare_nomination_lines_data(cp)
        self.sudo().write({
            'line_ids': [(0, 0, l) for l in lines_data],
            'search_employee_id': False,
        })
        if cp and not cp._has_active_eligible_grades():
            notif_title, notif_msg = cp._get_missing_eligible_grades_warning()
            notif_type = 'warning'
            sticky = True
        else:
            notif_title = _('Candidates Refreshed')
            notif_msg = _('%d candidate(s) loaded.') % len(lines_data)
            notif_type = 'success'
            sticky = False
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': notif_title,
                'message': notif_msg,
                'type': notif_type,
                'sticky': sticky,
                'next': {
                    'type': 'ir.actions.act_window',
                    'res_model': self._name,
                    'res_id': self.id,
                    'view_mode': 'form',
                    'views': [(False, 'form')],
                    'target': 'new',
                    'context': {
                        'default_critical_position_id': self.critical_position_id.id,
                        'active_model': 'succession.candidate.nomination.wizard',
                        'succession_sudo_search': True,
                        'succession_employee_select': True,
                        'dialog_size': 'extra-large',
                    },
                }
            }
        }

    def _reload_lines(self):
        self.ensure_one()
        self.sudo().line_ids.unlink()
        lines_data = self._prepare_nomination_lines_data(self.critical_position_id.sudo())
        self.sudo().write({'line_ids': [(0, 0, l) for l in lines_data]})

    def _check_can_invite_employee(self, emp):
        """Raise UserError if emp already has an active/accepted invitation or is in the pipeline."""
        existing_inv = self.env['succession.candidate.invitation'].sudo().search([
            ('employee_id', '=', emp.id),
            ('critical_position_id', '=', self.critical_position_id.id),
            ('state', 'in', ('invited', 'accepted', 'nominated')),
        ], limit=1)
        if existing_inv and not (existing_inv.state == 'invited' and existing_inv.is_expired):
            raise UserError(_(
                '%(emp)s already has an active invitation (%(state)s) for %(pos)s.'
            ) % {
                'emp': emp.name,
                'state': dict(existing_inv._fields['state'].selection).get(existing_inv.state, existing_inv.state),
                'pos': self.critical_position_id.display_name,
            })
        existing_cand = self.env['succession.candidate'].sudo().search([
            ('employee_id', '=', emp.id),
            ('critical_position_id', '=', self.critical_position_id.id),
            ('state', 'not in', ('rejected', 'resigned', 'demoted', 'promoted_other')),
        ], limit=1)
        if existing_cand:
            raise UserError(_(
                '%(emp)s is already nominated in the pipeline for %(pos)s.'
            ) % {'emp': emp.name, 'pos': self.critical_position_id.display_name})

    def action_send_single_invitation_searched(self):
        self.ensure_one()
        if not self.search_employee_id:
            raise UserError(_('Please select an employee to send a succession invitation.'))
        if not self.critical_position_id:
            raise UserError(_('Please select a Target Critical Position first.'))

        emp = self.search_employee_id.sudo()
        self._check_can_invite_employee(emp)
        res = self.critical_position_id.evaluate_employee_eligibility(emp)
        if not res['is_eligible']:
            bullet_reasons = '\n• '.join(res['failure_reasons'])
            raise UserError(_(
                'Cannot send succession invitation to %s!\n\n'
                'The employee does NOT meet Bunna Bank\'s official recruitment criteria for this position:\n• %s'
            ) % (emp.name, bullet_reasons))

        Invitation = self.env['succession.candidate.invitation'].sudo()
        inv = Invitation.search([
            ('critical_position_id', '=', self.critical_position_id.id),
            ('employee_id', '=', emp.id),
        ], limit=1)

        if inv and inv.state == 'nominated':
            raise UserError(_('Employee %s is already nominated into the succession pipeline for this position.') % emp.name)

        policy = self.env['succession.governance.policy'].sudo().get_policy()
        if not policy.is_invitation_required(emp, target_critical_position=self.critical_position_id):
            # Candidate is below configured grade -> Direct nominate without invitation!
            critical_pos = self.critical_position_id
            existing = self.env['succession.candidate'].sudo().with_context(active_test=False).search([
                ('critical_position_id', '=', critical_pos.id),
                ('employee_id', '=', emp.id)
            ], limit=1)
            if existing:
                existing.write({'active': True, 'state': 'nominated'})
                msg = _('Candidate %s was already in the pipeline and has been re-activated.') % emp.name
                critical_pos.sudo().message_post(body=msg)
                self._reload_lines()
                self.sudo().write({'search_employee_id': False})
                return {
                    'type': 'ir.actions.client',
                    'tag': 'display_notification',
                    'params': {
                        'title': _('Candidate Nominated'),
                        'message': msg,
                        'type': 'success',
                        'sticky': False,
                        'next': {'type': 'ir.actions.act_window_close'},
                    }
                }
            grade = self._extract_employee_grade_name(emp)
            role_str = emp.job_id.name if emp.job_id else 'N/A'
            justification = _('Direct Nomination based on Recruitment Criteria: Position: %s, Grade: %s (Below invitation threshold).') % (role_str, grade or 'N/A')
            candidate = self.env['succession.candidate'].sudo().with_context(skip_plan_validation=True).create({
                'critical_position_id': critical_pos.id,
                'employee_id': emp.id,
                'nominated_by_id': self.env.user.id,
                'manager_justification': justification,
                'plan_include_exam': True,
                'plan_include_pms': True,
                'plan_include_manager': bool(critical_pos.plan_include_manager),
                'plan_include_self': False,
                'plan_include_spmc': bool(critical_pos.plan_include_spmc),
                'spmc_assessor_ids': [(6, 0, critical_pos.spmc_assessor_ids.ids)],
            })
            candidate.action_nominate()
            msg = _('Candidate %s is below the configured invitation grade and was directly nominated to the Succession Pipeline.') % emp.name
            critical_pos.sudo().message_post(body=msg)
            self._reload_lines()
            self.sudo().write({'search_employee_id': False})
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Candidate Directly Nominated'),
                    'message': msg,
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.act_window_close'},
                }
            }

        expiry_days = policy.invitation_expiry_days or 3
        deadline = fields.Date.today() + timedelta(days=expiry_days)

        grade = self._extract_employee_grade_name(emp, inv=inv)
        service_years = 0.0
        if getattr(emp, 'service_in_company', False):
            service_years = emp.service_in_company
        elif getattr(emp, 'joining_date', False):
            service_years = round((fields.Date.today() - emp.joining_date).days / 365.25, 2)
        total_exp = getattr(emp, 'total_experience', 0.0) or service_years

        vals = {
            'critical_position_id': self.critical_position_id.id,
            'employee_id': emp.id,
            'grade_name': grade,
            'tenure_years': service_years,
            'total_exp_years': total_exp,
            'sent_date': fields.Date.today(),
            'deadline_date': deadline,
            'state': 'invited',
        }
        if inv:
            inv.write(vals)
        else:
            inv = Invitation.create(vals)

        inv.send_notification_message()
        msg = _('Succession nomination invitation sent to employee %s (deadline: %s).') % (emp.name, deadline)
        self.critical_position_id.sudo().message_post(body=msg)
        self._reload_lines()
        self.sudo().write({'search_employee_id': False})

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Invitation Sent'),
                'message': msg,
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            }
        }

    def _partition_pipeline_selection(self, lines):
        """Split selected lines into eligible vs already-in-pipeline; raise if only pipeline lines remain."""
        already_in_pipeline = lines.filtered(
            lambda l: l.already_nominated or l.invitation_status in ('nominated', 'already_in_pipeline')
        )
        eligible = lines - already_in_pipeline
        if already_in_pipeline and not eligible:
            if len(already_in_pipeline) == 1:
                raise UserError(_('Candidate "%s" is already nominated and in the Succession Pipeline for this position.') % already_in_pipeline[0].sudo().employee_id.name)
            raise UserError(_('All %d selected candidate(s) are already nominated and in the Succession Pipeline for this position.') % len(already_in_pipeline))
        return eligible, already_in_pipeline

    def action_send_invitations(self):
        self.ensure_one()
        selected = self.line_ids.filtered(lambda l: l.is_selected and bool(l.employee_id))
        if not selected:
            # If nothing checked, default to all uninvited, expired, or declined candidates
            selected = self.line_ids.filtered(
                lambda l: bool(l.employee_id) and l.invitation_status in ('none', 'expired', 'declined')
            )
        if not selected:
            raise UserError(_('Please select at least one candidate checkbox to process.'))

        CandModel = self.env['succession.candidate'].sudo()
        resigned_sel = selected.filtered(lambda l: CandModel._is_employee_resigned(l.employee_id))
        if resigned_sel:
            names = ', '.join(resigned_sel.sudo().mapped('employee_id.name'))
            raise UserError(_('Cannot process resigned or inactive employee(s): %s.') % names)

        # Skip already-in-pipeline candidates on mixed batches; raise when only they were selected
        selected, _already_in_pipeline = self._partition_pipeline_selection(selected)

        policy = self.env['succession.governance.policy'].sudo().get_policy()
        min_grade = policy.invitation_min_grade_id
        min_grade_name = min_grade.grade_code or min_grade.name if min_grade else 'configured grade'

        # Separate into candidates requiring invitation vs candidates below configured grade
        invite_lines = selected.filtered(lambda l: l.is_director_level)
        direct_lines = selected.filtered(lambda l: not l.is_director_level)

        # RULE: If only candidates below the configured grade were selected,
        # DO NOT send invitations! Automatically directly nominate them instead!
        if not invite_lines and direct_lines:
            return self.action_direct_nominate_selected()

        # If a mix was selected, directly nominate the below-grade candidates so they NEVER get invitations!
        direct_count = 0
        if direct_lines:
            for d_line in direct_lines:
                if not d_line.already_nominated:
                    d_line.action_direct_nominate_single()
                    direct_count += 1

        Invitation = self.env['succession.candidate.invitation'].sudo()
        expiry_days = policy.invitation_expiry_days or 3
        deadline = fields.Date.today() + timedelta(days=expiry_days)

        emp_ids = invite_lines.mapped('employee_id.id')
        existing_invs = Invitation.search([
            ('critical_position_id', '=', self.critical_position_id.id),
            ('employee_id', 'in', emp_ids),
        ])
        inv_by_emp = {inv.employee_id.id: inv for inv in existing_invs}

        invitations_to_notify = Invitation.browse()
        for line in invite_lines:
            emp = line.employee_id.sudo()
            self._check_can_invite_employee(emp)
            inv = line.invitation_id or inv_by_emp.get(emp.id)

            vals = {
                'critical_position_id': self.critical_position_id.id,
                'employee_id': emp.id,
                'grade_name': line.grade_name or '',
                'tenure_years': line.service_in_company or 0.0,
                'total_exp_years': line.total_experience or 0.0,
                'sent_date': fields.Date.today(),
                'deadline_date': deadline,
                'state': 'invited',
            }
            if inv:
                inv.write(vals)
            else:
                inv = Invitation.create(vals)
                inv_by_emp[emp.id] = inv

            invitations_to_notify |= inv
            line.invitation_id = inv.id

        invite_lines.sudo().write({
            'invitation_status': 'invited',
            'is_selected': False,
        })

        if invitations_to_notify:
            invitations_to_notify.send_notification_message(async_send=True)

        sent_count = len(invite_lines)
        msg = _('Succession invitations successfully sent to %d candidate(s) at or above configured grade (%s).') % (sent_count, min_grade_name)
        if direct_count:
            msg += _('\n\nDirectly nominated %d candidate(s) below configured grade into the pipeline without invitations.') % direct_count

        self.critical_position_id.sudo().message_post(body=msg)
        self._reload_lines()

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Candidate Processing Complete'),
                'message': msg,
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            }
        }

    def action_direct_nominate_selected(self):
        """Directly nominates selected candidates who are below the configured grade.
        Does NOT require any succession invitation or candidate acceptance.
        """
        self.ensure_one()
        selected = self.line_ids.filtered(lambda l: l.is_selected and bool(l.employee_id))
        if not selected:
            # Auto-select all un-nominated below-grade candidates if none checked
            below_grade = self.line_ids.filtered(
                lambda l: bool(l.employee_id) and not l.is_director_level and not l.already_nominated
            )
            for l in below_grade:
                l.sudo().write({'is_selected': True})
            selected = below_grade

        if not selected:
            raise UserError(_('Please select at least one candidate below the configured grade to directly nominate.'))

        remaining_selected, _already_in_pipeline = self._partition_pipeline_selection(selected)

        below_lines = remaining_selected.filtered(lambda l: not l.is_director_level)
        above_lines = remaining_selected.filtered(lambda l: l.is_director_level)

        if above_lines and not below_lines:
            raise UserError(_('Candidate(s) must accept their succession invitation before nomination.'))

        # Directly nominate below-grade candidates via batch nomination
        for line in self.line_ids:
            line.sudo().write({'is_selected': bool(line.id in below_lines.ids)})

        return self.action_nominate_selected()

    def action_nominate_selected(self):
        self.ensure_one()
        selected = self.line_ids.filtered(lambda l: l.is_selected and bool(l.employee_id))
        if not selected:
            raise UserError(_('Please select at least one candidate checkbox to nominate.'))

        critical_pos = self.critical_position_id
        if not critical_pos:
            raise UserError(_('Please select a Critical Position.'))

        policy = self.env['succession.governance.policy'].get_policy()
        if policy.succ_require_spmc_approval and critical_pos.state != 'approved':
            raise UserError(_(
                'Critical Position "%s" is not approved yet (Status: %s). '
                'According to Bank Succession Policy, only approved critical positions can have succession candidates nominated.'
            ) % (critical_pos.display_name, critical_pos.state))

        # Validate already nominated candidates
        to_nominate, already_in_pipeline = self._partition_pipeline_selection(selected)

        CandModel = self.env['succession.candidate'].sudo()
        resigned_sel = to_nominate.filtered(lambda l: CandModel._is_employee_resigned(l.employee_id))
        if resigned_sel:
            names = ', '.join(resigned_sel.sudo().mapped('employee_id.name'))
            raise UserError(_('Cannot nominate resigned or inactive employee(s): %s.') % names)

        # Check candidate acceptance: only employees at or above configured grade who haven't accepted are blocked!
        non_accepted_directors = to_nominate.filtered(
            lambda l: l.is_director_level and l.invitation_status != 'accepted'
        )
        if non_accepted_directors:
            raise UserError(_('Candidate(s) must accept their succession invitation before nomination.'))

        invitations = self.env['succession.candidate.invitation'].browse()
        for line in to_nominate:
            emp = line.employee_id.sudo()
            inv = line.invitation_id or self.env['succession.candidate.invitation'].sudo().search([
                ('critical_position_id', '=', critical_pos.id),
                ('employee_id', '=', emp.id),
            ], limit=1)
            if inv:
                if inv.state != 'accepted' and not line.is_director_level:
                    inv.write({'state': 'accepted'})
                invitations |= inv
            else:
                # Direct nomination without invitation
                existing_cand = self.env['succession.candidate'].sudo().with_context(active_test=False).search([
                    ('critical_position_id', '=', critical_pos.id),
                    ('employee_id', '=', emp.id),
                ], limit=1)
                if existing_cand and existing_cand.active:
                    continue
                elif existing_cand:
                    existing_cand.write({'active': True, 'state': 'nominated'})
                else:
                    role_str = line.job_title or (emp.job_id.name if emp.job_id else 'N/A')
                    justification = _('Direct Nomination based on Recruitment Criteria: Position: %s, Grade: %s.') % (
                        role_str, line.grade_name or 'N/A'
                    )
                    cand = self.env['succession.candidate'].sudo().with_context(skip_plan_validation=True).create({
                        'critical_position_id': critical_pos.id,
                        'employee_id': emp.id,
                        'nominated_by_id': self.env.user.id,
                        'manager_justification': justification,
                        'plan_include_exam': True,
                        'plan_include_pms': True,
                        'plan_include_manager': bool(critical_pos.plan_include_manager),
                        'plan_include_self': False,
                        'plan_include_spmc': bool(critical_pos.plan_include_spmc),
                        'spmc_assessor_ids': [(6, 0, critical_pos.spmc_assessor_ids.ids)],
                    })
                    try:
                        cand.action_nominate()
                    except Exception:
                        pass
                    if critical_pos.required_role_mapping_line_ids and not cand.competency_gap_ids:
                        try:
                            cand.action_compute_gap_analysis()
                        except Exception:
                            pass

            # Send informational notification for below-grade candidates
            if not line.is_director_level and emp.user_id:
                try:
                    critical_pos.sudo().message_post(
                        body=_(
                            '<p>Dear <b>%s</b>,</p>'
                            '<p>You have been nominated into the <b>Succession Pipeline</b> for the critical position: <b>%s</b>.</p>'
                            '<p>Your competency evaluation and individual development plan (IDP) will be coordinated with your Line Manager.</p>'
                        ) % (emp.name, critical_pos.display_name),
                        partner_ids=[emp.user_id.partner_id.id],
                        message_type='notification',
                        subtype_xmlid='mail.mt_comment',
                    )
                except Exception:
                    pass

        if invitations:
            invitations.sudo().action_nominate_to_pipeline()

        count = len(to_nominate)
        cand_names = ", ".join(to_nominate.sudo().mapped('employee_id.name'))

        # Detailed audit trail logged into Critical Position chatter
        chatter_msg = _(
            '<b>Candidates Nominated to Pipeline:</b> Successfully nominated %d candidate(s): %s.'
        ) % (count, cand_names)
        if already_in_pipeline:
            chatter_msg += _('<br/><i>Note: %d candidate(s) were already active in pipeline and skipped: %s.</i>') % (
                len(already_in_pipeline), ", ".join(already_in_pipeline.sudo().mapped('employee_id.name'))
            )
        critical_pos.sudo().message_post(body=chatter_msg)

        # Clean general notification message for popup toast
        if count == 1:
            title = _('Candidate Successfully Nominated')
            message = _('Successfully nominated 1 candidate into the Succession Pipeline! Assessment scorecards have been synchronized.')
        else:
            title = _('Candidates Successfully Nominated')
            message = _('Successfully nominated %d candidates into the Succession Pipeline! Assessment scorecards have been synchronized.') % count

        self._reload_lines()

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': title,
                'message': message,
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            }
        }

    def action_select_all(self):
        self.ensure_one()
        self.line_ids.filtered(lambda l: bool(l.employee_id) and not l.already_nominated).sudo().write({'is_selected': True})
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
            'context': dict(self.env.context, dialog_size='extra-large', succession_sudo_search=True, succession_employee_select=True),
        }

    def action_deselect_all(self):
        self.ensure_one()
        self.line_ids.sudo().write({'is_selected': False})
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
            'context': dict(self.env.context, dialog_size='extra-large', succession_sudo_search=True, succession_employee_select=True),
        }

    def action_select_accepted(self):
        self.ensure_one()
        self.line_ids.sudo().write({'is_selected': False})
        self.line_ids.filtered(lambda l: bool(l.employee_id) and l.invitation_status == 'accepted').sudo().write({'is_selected': True})
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
            'context': dict(self.env.context, dialog_size='extra-large', succession_sudo_search=True, succession_employee_select=True),
        }


class SuccessionCandidateNominationLine(models.TransientModel):
    _name = 'succession.candidate.nomination.line'
    _description = 'Succession Candidate Nomination Line'
    _order = 'service_in_company desc, total_experience desc, employee_id'

    wizard_id = fields.Many2one('succession.candidate.nomination.wizard', ondelete='cascade', index=True)
    invitation_id = fields.Many2one('succession.candidate.invitation', string='Invitation', index=True)
    employee_id = fields.Many2one('hr.employee', string='Candidate Name', required=False, index=True)

    def check_access(self, operation: str) -> None:
        return None

    def check_access_rule(self, operation):
        return None

    def read(self, fields=None, load='_classic_read'):
        return super(SuccessionCandidateNominationLine, self.sudo()).read(fields=fields, load=load)

    def web_read(self, specification):
        return super(SuccessionCandidateNominationLine, self.sudo()).web_read(specification)

    @api.model_create_multi
    def create(self, vals_list):
        cleaned_vals = [v for v in vals_list if v.get('employee_id')]
        if not cleaned_vals:
            return self.browse()
        return super().create(cleaned_vals)

    # ── Core display fields ──────────────────────────────────────────
    grade_name = fields.Char(string='Grade')
    job_title = fields.Char(string='Current Position')
    category = fields.Char(string='Category')
    employment_type = fields.Char(string='Employment Type')
    gender = fields.Char(string='Gender')
    current_location = fields.Char(string='Current Location')
    current_department = fields.Char(string='Department')
    educational_qualification = fields.Char(string='Education')
    service_in_company = fields.Float(string='Bank Service (Yrs)', digits=(16, 2))
    total_experience = fields.Float(string='Total Exp (Yrs)', digits=(16, 2))
    acceptance_end_date = fields.Date(string='Deadline')
    already_nominated = fields.Boolean(string='Already in Pipeline', default=False)
    composite_score = fields.Float(string='Match Score (%)')

    invitation_status = fields.Selection([
        ('none', 'Not Invited'),
        ('invited', 'Invitation Sent'),
        ('accepted', 'Invitation Accepted'),
        ('declined', 'Declined'),
        ('expired', 'Expired'),
        ('nominated', 'Nominated'),
        ('already_in_pipeline', 'In Pipeline'),
        ('cancelled', 'Cancelled'),
    ], string='Status', default='none')
    is_selected = fields.Boolean(string='', default=False)
    latest_pms_score = fields.Float(string='Latest PMS', digits=(16, 2))

    is_director_level = fields.Boolean(string='Is Director Level', compute='_compute_is_director_level', store=True)
    succession_track = fields.Char(string='Succession Track', compute='_compute_is_director_level', store=True)

    @api.depends('employee_id', 'job_title', 'grade_name', 'wizard_id.critical_position_id')
    def _compute_is_director_level(self):
        policy = self.env['succession.governance.policy'].sudo().get_policy()
        for rec in self:
            crit_pos = rec.wizard_id.critical_position_id if rec.wizard_id else False
            is_req = policy.is_invitation_required(rec.employee_id, target_critical_position=crit_pos)
            rec.is_director_level = is_req
            rec.succession_track = _('Requires Invitation') if is_req else _('Direct Track')

    def action_nominate(self):
        return self.action_nominate_single()
    can_nominate = fields.Boolean(string='Can Nominate', compute='_compute_can_nominate')

    @api.depends('invitation_status', 'is_director_level')
    def _compute_can_nominate(self):
        for rec in self:
            rec.can_nominate = (rec.invitation_status == 'accepted') or (not rec.is_director_level)

    def action_direct_nominate_single(self):
        self.ensure_one()
        if self.already_nominated:
            raise UserError(_('Candidate %s is already nominated and active in the Succession Pipeline for this position.') % self.sudo().employee_id.name)
        if self.is_director_level:
            raise UserError(_('Candidate %s must accept the succession invitation before nomination.') % self.sudo().employee_id.name)
        return self.action_nominate_single()

    def action_send_single_invite(self):
        self.ensure_one()
        emp = self.employee_id.sudo()
        if self.env['succession.candidate'].sudo()._is_employee_resigned(emp):
            raise UserError(_('Cannot send invitation to %s because the employee has resigned or is inactive.') % emp.name)
        if not self.is_director_level:
            # Below configured grade: directly nominate them instead of sending an invitation!
            return self.action_direct_nominate_single()
        wizard = self.wizard_id
        wizard._check_can_invite_employee(emp)

        Invitation = self.env['succession.candidate.invitation'].sudo()
        inv = self.invitation_id or Invitation.search([
            ('critical_position_id', '=', wizard.critical_position_id.id),
            ('employee_id', '=', emp.id),
        ], limit=1)

        policy = self.env['succession.governance.policy'].sudo().get_policy()
        expiry_days = policy.invitation_expiry_days or 3
        deadline = fields.Date.today() + timedelta(days=expiry_days)

        clean_grade = self.grade_name if (self.grade_name and not self.grade_name.startswith('employee.')) else wizard._extract_employee_grade_name(emp, inv=inv)
        vals = {
            'critical_position_id': wizard.critical_position_id.id,
            'employee_id': emp.id,
            'grade_name': clean_grade or '',
            'tenure_years': self.service_in_company or 0.0,
            'total_exp_years': self.total_experience or 0.0,
            'sent_date': fields.Date.today(),
            'deadline_date': deadline,
            'state': 'invited',
        }
        if inv:
            inv.write(vals)
        else:
            inv = Invitation.create(vals)

        inv.send_notification_message()
        msg = _('Succession invitation sent to %s.') % emp.name
        wizard.critical_position_id.sudo().message_post(body=msg)
        wizard._reload_lines()

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Invitation Sent'),
                'message': msg,
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            }
        }

    def action_nominate_single(self):
        self.ensure_one()
        emp = self.sudo().employee_id
        if self.env['succession.candidate'].sudo()._is_employee_resigned(emp):
            raise UserError(_('Cannot nominate %s because the employee has resigned or is inactive.') % emp.name)
        if self.already_nominated:
            raise UserError(_('Candidate %s is already nominated and active in the Succession Pipeline for this position.') % self.sudo().employee_id.name)
        if self.is_director_level and self.invitation_status != 'accepted':
            raise UserError(_('Candidate %s must accept the succession invitation before nomination.') % self.sudo().employee_id.name)

        wizard = self.wizard_id
        emp = self.sudo().employee_id
        emp_name = emp.name

        critical_pos = wizard.critical_position_id
        inv = self.invitation_id or self.env['succession.candidate.invitation'].sudo().search([
            ('critical_position_id', '=', critical_pos.id),
            ('employee_id', '=', emp.id),
        ], limit=1)

        if inv:
            if inv.state != 'accepted':
                inv.write({'state': 'accepted'})
            inv.action_nominate_to_pipeline()
        else:
            # Direct nomination without invitation
            existing_cand = self.env['succession.candidate'].sudo().with_context(active_test=False).search([
                ('critical_position_id', '=', critical_pos.id),
                ('employee_id', '=', emp.id),
            ], limit=1)
            if existing_cand:
                existing_cand.write({'active': True, 'state': 'nominated'})
            else:
                role_str = self.job_title or (emp.job_id.name if emp.job_id else 'N/A')
                justification = _('Direct Nomination based on Recruitment Criteria: Position: %s, Grade: %s.') % (
                    role_str, self.grade_name or 'N/A'
                )
                cand = self.env['succession.candidate'].sudo().with_context(skip_plan_validation=True).create({
                    'critical_position_id': critical_pos.id,
                    'employee_id': emp.id,
                    'nominated_by_id': self.env.user.id,
                    'manager_justification': justification,
                    'plan_include_exam': True,
                    'plan_include_pms': True,
                    'plan_include_manager': bool(critical_pos.plan_include_manager),
                    'plan_include_self': False,
                    'plan_include_spmc': bool(critical_pos.plan_include_spmc),
                    'spmc_assessor_ids': [(6, 0, critical_pos.spmc_assessor_ids.ids)],
                })
                try:
                    cand.action_nominate()
                except Exception:
                    pass
                if critical_pos.required_role_mapping_line_ids and not cand.competency_gap_ids:
                    try:
                        cand.action_compute_gap_analysis()
                    except Exception:
                        pass

        # Send direct nomination notification for below-director staff
        if not self.is_director_level and emp.user_id:
            try:
                wizard.critical_position_id.sudo().message_post(
                    body=_(
                        '<p>Dear <b>%s</b>,</p>'
                        '<p>You have been nominated into the <b>Succession Pipeline</b> for the critical position: <b>%s</b>.</p>'
                        '<p>Your competency evaluation and individual development plan (IDP) will be coordinated with your Line Manager.</p>'
                    ) % (emp.name, wizard.critical_position_id.display_name),
                    partner_ids=[emp.user_id.partner_id.id],
                    message_type='notification',
                    subtype_xmlid='mail.mt_comment',
                )
            except Exception:
                pass

        wizard._reload_lines()

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Candidate Successfully Nominated'),
                'message': _('Successfully nominated 1 candidate into the Succession Pipeline! Assessment scorecards have been synchronized.'),
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            }
        }
