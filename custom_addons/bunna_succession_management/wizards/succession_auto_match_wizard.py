# -*- coding: utf-8 -*-
from datetime import timedelta
from odoo import api, fields, models, _
from odoo.exceptions import ValidationError

class SuccessionAutoMatchWizard(models.TransientModel):
    _name = 'succession.auto.match.wizard'
    _description = 'Succession Auto-Match Candidates Wizard'

    @api.model
    def _get_critical_position_domain(self):
        policy = self.env['succession.governance.policy'].get_policy()
        if policy.succ_require_spmc_approval:
            return [('state', '=', 'approved')]
        return [('state', 'in', ['draft', 'ppdd_review', 'spmc_approval', 'approved'])]

    critical_position_id = fields.Many2one(
        'succession.critical.position',
        string='Critical Position',
        domain=_get_critical_position_domain,
        required=True,
        index=True
    )
    job_id = fields.Many2one('hr.job', related='critical_position_id.job_id', string='Job Position', readonly=True, index=True)
    @api.model
    def _get_employee_search_domain(self):
        return self.env['succession.candidate']._get_eligible_active_employee_domain()

    search_employee_id = fields.Many2one(
        'hr.employee',
        string='Search Employee to Invite',
        domain=lambda self: self._get_employee_search_domain(),
        index=True,
        help='Search any bank employee to verify recruitment promotion criteria and send succession invitation.'
    )
    manual_employee_id = fields.Many2one(
        'hr.employee',
        string='Select Employee to Send Succession Invitation',
        domain=lambda self: self._get_employee_search_domain(),
        index=True
    )
    eligibility_feedback_html = fields.Html(
        string='Eligibility Evaluation Feedback',
        readonly=True
    )
    eligibility_is_eligible = fields.Boolean(
        string='Is Eligible',
        default=False
    )
    match_line_ids = fields.One2many('succession.auto.match.line', 'wizard_id', string='Matched Candidates')
    is_critical_pos_leadership = fields.Boolean(
        string='Is Leadership Position',
        compute='_compute_position_policy_guidance'
    )
    policy_guidance_html = fields.Html(
        string='Policy Track Guidance',
        compute='_compute_position_policy_guidance'
    )
    selected_count = fields.Integer(string='Selected Count', compute='_compute_selected_count')
    total_eligible_count = fields.Integer(string='Total Matched', compute='_compute_counts')
    not_invited_count = fields.Integer(string='Not Invited', compute='_compute_counts')
    invited_count = fields.Integer(string='Invited (Pending)', compute='_compute_counts')
    accepted_count = fields.Integer(string='Accepted / Applied', compute='_compute_counts')
    declined_count = fields.Integer(string='Declined', compute='_compute_counts')
    expired_count = fields.Integer(string='Expired', compute='_compute_counts')

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if 'match_line_ids' in vals:
                cleaned = []
                for cmd in vals['match_line_ids']:
                    if isinstance(cmd, (list, tuple)) and len(cmd) == 3 and cmd[0] == 0:
                        if cmd[2] and cmd[2].get('employee_id'):
                            cleaned.append(cmd)
                    else:
                        cleaned.append(cmd)
                vals['match_line_ids'] = cleaned
        return super().create(vals_list)

    def write(self, vals):
        if 'match_line_ids' in vals:
            cleaned = []
            for cmd in vals['match_line_ids']:
                if isinstance(cmd, (list, tuple)) and len(cmd) == 3 and cmd[0] == 0:
                    if cmd[2] and cmd[2].get('employee_id'):
                        cleaned.append(cmd)
                else:
                    cleaned.append(cmd)
            vals['match_line_ids'] = cleaned
        return super().write(vals)

    @api.depends('match_line_ids.is_selected', 'match_line_ids.employee_id')
    def _compute_selected_count(self):
        for rec in self:
            rec.selected_count = len(rec.match_line_ids.filtered(lambda l: l.is_selected and bool(l.employee_id)))

    @api.depends('match_line_ids.invitation_status', 'match_line_ids.already_nominated', 'match_line_ids.employee_id')
    def _compute_counts(self):
        for rec in self:
            valid_lines = rec.match_line_ids.filtered(lambda l: bool(l.employee_id))
            rec.total_eligible_count = len(valid_lines)
            rec.not_invited_count = len(valid_lines.filtered(lambda l: l.invitation_status == 'none' and not l.already_nominated))
            rec.invited_count = len(valid_lines.filtered(lambda l: l.invitation_status == 'invited' and not l.already_nominated))
            rec.accepted_count = len(valid_lines.filtered(lambda l: (l.invitation_status == 'accepted' or not l.is_director_level) and not l.already_nominated))
            rec.declined_count = len(valid_lines.filtered(lambda l: l.invitation_status == 'declined' and not l.already_nominated))
            rec.expired_count = len(valid_lines.filtered(lambda l: l.invitation_status == 'expired' and not l.already_nominated))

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

    def action_open_accepted_nominations(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Nominate Accepted Candidates'),
            'res_model': 'succession.candidate.invitation',
            'view_mode': 'list,form',
            'views': [(False, 'list'), (False, 'form')],
            'domain': [('critical_position_id', '=', self.critical_position_id.id), ('state', '=', 'accepted')],
            'context': {'default_critical_position_id': self.critical_position_id.id, 'search_default_filter_accepted': 1},
            'target': 'current',
        }

    @api.onchange('critical_position_id')
    def _onchange_critical_position_id(self):
        if self.critical_position_id:
            # If match lines are already loaded (e.g. populated when opening action), avoid redundant expensive re-scan
            origin_cp = getattr(self, '_origin', False) and getattr(self._origin, 'critical_position_id', False)
            if self.match_line_ids and (not origin_cp or origin_cp == self.critical_position_id):
                return
            match_lines_data = self.critical_position_id.get_auto_match_candidates_data()
            policy = self.env['succession.governance.policy'].sudo().get_policy()
            for line in match_lines_data:
                emp = self.env['hr.employee'].sudo().browse(line.get('employee_id'))
                is_req = policy.is_invitation_required(emp, target_critical_position=self.critical_position_id)
                line['is_director_level'] = is_req
                line['succession_track'] = _('Requires Invitation') if is_req else _('Direct Track')
            valid_lines = [l for l in match_lines_data if l.get('employee_id')]
            self.match_line_ids = [(5, 0, 0)] + [(0, 0, line) for line in valid_lines]
            if not self.critical_position_id.sudo()._has_active_eligible_grades():
                title, msg = self.critical_position_id.sudo()._get_missing_eligible_grades_warning()
                return {'warning': {'title': title, 'message': msg}}
            if not valid_lines:
                return {
                    'warning': {
                        'title': _('No Matching Candidates'),
                        'message': _('No eligible candidates met the matching criteria for %s.') % self.critical_position_id.display_name,
                    }
                }
        else:
            self.match_line_ids = [(5, 0, 0)]

    def action_run_auto_match(self):
        """Manually trigger or refresh the auto-match candidate pool."""
        self.ensure_one()
        if not self.critical_position_id:
            raise ValidationError(_('Please select an approved Critical Position first.'))
        self.match_line_ids.unlink()
        match_lines_data = self.critical_position_id.get_auto_match_candidates_data()
        policy = self.env['succession.governance.policy'].sudo().get_policy()
        for line in match_lines_data:
            emp = self.env['hr.employee'].sudo().browse(line.get('employee_id'))
            is_req = policy.is_invitation_required(emp, target_critical_position=self.critical_position_id)
            line['is_director_level'] = is_req
            line['succession_track'] = _('Requires Invitation') if is_req else _('Direct Track')
        valid_lines = [l for l in match_lines_data if l.get('employee_id')]
        self.write({'match_line_ids': [(0, 0, line) for line in valid_lines]})
        if not self.critical_position_id.sudo()._has_active_eligible_grades():
            notif_title, notif_msg = self.critical_position_id.sudo()._get_missing_eligible_grades_warning()
            notif_type = 'warning'
            sticky = True
        else:
            notif_title = _('Auto-Match Scan Complete')
            notif_msg = _('Scan completed: %d eligible candidate(s) found.') % len(valid_lines)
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
                }
            }
        }

    def action_select_all(self):
        self.ensure_one()
        phantom = self.match_line_ids.filtered(lambda l: not l.employee_id)
        if phantom:
            phantom.unlink()
        available = self.match_line_ids.filtered(lambda l: bool(l.employee_id) and not l.already_nominated)
        available.write({'is_selected': True})
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
        }

    def action_deselect_all(self):
        self.ensure_one()
        self.match_line_ids.write({'is_selected': False})
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
        }

    def action_select_top_3(self):
        self.ensure_one()
        phantom = self.match_line_ids.filtered(lambda l: not l.employee_id)
        if phantom:
            phantom.unlink()
        self.match_line_ids.write({'is_selected': False})
        available = self.match_line_ids.filtered(lambda l: bool(l.employee_id) and not l.already_nominated)
        top_lines = available.sorted(lambda l: (l.service_in_company, l.total_experience), reverse=True)[:3]
        top_lines.write({'is_selected': True})
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
        }

    def action_select_top_5(self):
        self.ensure_one()
        phantom = self.match_line_ids.filtered(lambda l: not l.employee_id)
        if phantom:
            phantom.unlink()
        self.match_line_ids.write({'is_selected': False})
        available = self.match_line_ids.filtered(lambda l: bool(l.employee_id) and not l.already_nominated)
        top_lines = available.sorted(lambda l: (l.service_in_company, l.total_experience), reverse=True)[:5]
        top_lines.write({'is_selected': True})
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
        }

    def action_select_accepted(self):
        self.ensure_one()
        phantom = self.match_line_ids.filtered(lambda l: not l.employee_id)
        if phantom:
            phantom.unlink()
        self.match_line_ids.write({'is_selected': False})
        accepted_lines = self.match_line_ids.filtered(
            lambda l: bool(l.employee_id) and not l.already_nominated and l.invitation_status == 'accepted'
        )
        if not accepted_lines:
            raise ValidationError(_('No candidates with "Accepted" status found. Candidates must first accept the succession invitation before they can be checked and nominated.'))
        accepted_lines.write({'is_selected': True})
        msg = _('Successfully checked %d candidate(s) who accepted/applied the succession invitation.') % len(accepted_lines)
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Accepted Candidates Checked'),
                'message': msg,
                'type': 'success',
                'sticky': False,
                'next': {
                    'type': 'ir.actions.act_window',
                    'res_model': self._name,
                    'res_id': self.id,
                    'view_mode': 'form',
                    'views': [(False, 'form')],
                    'target': 'new',
                }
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
                raise ValidationError(_('Candidate "%s" is already nominated and in the Succession Pipeline for this position.') % already_in_pipeline[0].sudo().employee_id.name)
            raise ValidationError(_('All %d selected candidate(s) are already nominated and in the Succession Pipeline for this position.') % len(already_in_pipeline))
        return eligible, already_in_pipeline

    def action_send_invitations(self):
        self.ensure_one()
        phantom = self.match_line_ids.filtered(lambda l: not l.employee_id)
        if phantom:
            phantom.unlink()

        explicit_selected = self.match_line_ids.filtered(lambda l: l.is_selected and bool(l.employee_id))
        if explicit_selected:
            self._partition_pipeline_selection(explicit_selected)

        # If user checked specific lines, invite those lines; otherwise invite ALL eligible uninvited candidates directly!
        selected_lines = self.match_line_ids.filtered(
            lambda l: l.is_selected and bool(l.employee_id) and not l.already_nominated and l.invitation_status in ('none', 'declined', 'expired')
        )
        if not selected_lines and not explicit_selected:
            selected_lines = self.match_line_ids.filtered(
                lambda l: bool(l.employee_id) and not l.already_nominated and l.invitation_status in ('none', 'declined', 'expired')
            )
        elif not selected_lines and explicit_selected:
            # User checked specific rows that aren't uninvited (e.g. already invited / accepted)
            raise ValidationError(_('Selected candidate(s) have already been invited or accepted. Use "Nominate Selected Candidates" to nominate accepted candidates.'))
        if not selected_lines:
            raise ValidationError(_('No uninvited candidates found to send invitations to. All eligible candidates have either already been invited or nominated.'))

        policy = self.env['succession.governance.policy'].sudo().get_policy()
        min_grade = policy.invitation_min_grade_id
        min_grade_name = min_grade.grade_code or min_grade.display_name if min_grade else 'Configured Grade'

        # Separate candidates into invitation track (>= configured grade) vs direct nomination track (< configured grade)
        CandModel = self.env['succession.candidate'].sudo()
        resigned_selected = selected_lines.filtered(lambda l: CandModel._is_employee_resigned(l.employee_id))
        if resigned_selected:
            names = ', '.join(resigned_selected.mapped('employee_id.name'))
            raise ValidationError(_('Cannot process resigned or inactive employee(s): %s.') % names)

        invite_lines = selected_lines.filtered(lambda l: l.is_director_level)
        direct_lines = selected_lines.filtered(lambda l: not l.is_director_level)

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

        if not invite_lines:
            msg = _('Direct nomination completed for %d candidate(s) below %s.') % (direct_count, min_grade_name)
            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': _('Candidates Directly Nominated'),
                    'message': msg,
                    'type': 'success',
                    'sticky': False,
                    'next': {'type': 'ir.actions.act_window_close'},
                }
            }

        selected_lines = invite_lines
        Invitation = self.env['succession.candidate.invitation']
        expiry_days = policy.invitation_expiry_days or 3
        deadline = fields.Date.today() + timedelta(days=expiry_days)

        # Prefetch existing invitations in a single batch query for instant performance
        candidate_emp_ids = selected_lines.mapped('employee_id.id')
        existing_invs = Invitation.search([
            ('critical_position_id', '=', self.critical_position_id.id),
            ('employee_id', 'in', candidate_emp_ids),
        ])
        inv_by_emp = {inv.employee_id.id: inv for inv in existing_invs}

        invitations_to_notify = Invitation.browse()
        for line in selected_lines:
            emp = line.employee_id
            vals = {
                'critical_position_id': self.critical_position_id.id,
                'employee_id': emp.id,
                'grade_name': line.grade_name,
                'tenure_years': line.service_in_company or line.tenure_years,
                'last_promotion_months': line.last_promotion_months,
                'total_exp_years': line.total_experience or line.total_exp_years,
                'qualification_desc': line.educational_qualification or line.qualification_desc,
                'sent_date': fields.Date.today(),
                'deadline_date': deadline,
                'state': 'invited',
            }
            inv = inv_by_emp.get(emp.id)
            if inv:
                inv.write(vals)
            else:
                inv = Invitation.create(vals)
                inv_by_emp[emp.id] = inv
            invitations_to_notify |= inv
            line.invitation_id = inv.id

        # Batch update all selected lines at once
        selected_lines.write({
            'invitation_status': 'invited',
            'acceptance_end_date': deadline,
            'app_date': deadline,
            'is_selected': False,
        })

        # Asynchronously dispatch notifications (Discuss, activity, email) without blocking web UI
        invitations_to_notify.send_notification_message(async_send=True)

        sent_count = len(selected_lines)
        msg = _('Succession invitations successfully sent to %d candidate(s).') % sent_count
        if direct_count:
            msg += _(' (%d candidate(s) below %s were directly nominated into the pipeline.)') % (direct_count, min_grade_name)
        self.critical_position_id.message_post(body=msg)

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Invitations Sent Successfully'),
                'message': msg,
                'type': 'success',
                'sticky': False,
                'next': {
                    'type': 'ir.actions.act_window',
                    'res_model': self._name,
                    'res_id': self.id,
                    'view_mode': 'form',
                    'views': [(False, 'form')],
                    'target': 'new',
                },
            }
        }

    def action_direct_nominate_selected(self):
        """Directly nominates selected candidates who are below the configured grade.
        Does NOT require any succession invitation or candidate acceptance.
        """
        self.ensure_one()
        phantom = self.match_line_ids.filtered(lambda l: not l.employee_id)
        if phantom:
            phantom.unlink()

        selected_lines = self.match_line_ids.filtered(lambda l: l.is_selected and bool(l.employee_id))
        if not selected_lines:
            # If nothing explicitly checked, default to all un-nominated below-grade candidates
            selected_lines = self.match_line_ids.filtered(
                lambda l: bool(l.employee_id) and not l.is_director_level and not l.already_nominated
            )
            for line in selected_lines:
                line.is_selected = True

        if not selected_lines:
            raise ValidationError(_('Please check at least one candidate below the configured grade to directly nominate.'))

        eligible_selected, _already_in_pipeline = self._partition_pipeline_selection(selected_lines)
        higher_lines = eligible_selected.filtered(lambda l: l.is_director_level)
        if higher_lines:
            raise ValidationError(_('Candidate(s) must accept their succession invitation before nomination.'))

        return self.action_nominate_selected()

    def action_nominate_accepted(self):
        self.ensure_one()
        accepted_lines = self.match_line_ids.filtered(
            lambda l: bool(l.employee_id) and not l.already_nominated and l.invitation_status == 'accepted'
        )
        if not accepted_lines:
            raise ValidationError(_('No candidates with "Accepted" status found. Candidates must first accept their invitation before nomination.'))
        self.match_line_ids.write({'is_selected': False})
        accepted_lines.write({'is_selected': True})
        return self.action_nominate_selected()

    def action_nominate_selected(self):
        self.ensure_one()
        phantom = self.match_line_ids.filtered(lambda l: not l.employee_id)
        if phantom:
            phantom.unlink()

        selected_lines = self.match_line_ids.filtered(lambda l: l.is_selected and bool(l.employee_id))
        if not selected_lines:
            raise ValidationError(_('Please select at least one candidate to nominate.'))

        critical_pos = self.critical_position_id
        if not critical_pos:
            raise ValidationError(_('Please select a Critical Position.'))

        policy = self.env['succession.governance.policy'].get_policy()
        if policy.succ_require_spmc_approval and critical_pos.state != 'approved':
            raise ValidationError(_(
                'Critical Position "%s" is not approved yet (Status: %s). '
                'According to Bank Succession Policy, only approved critical positions can have succession candidates nominated.'
            ) % (critical_pos.display_name, critical_pos.state))

        # Validate already nominated candidates
        to_nominate, already_in_pipeline = self._partition_pipeline_selection(selected_lines)

        CandModel = self.env['succession.candidate'].sudo()
        resigned_to_nom = to_nominate.filtered(lambda l: CandModel._is_employee_resigned(l.employee_id))
        if resigned_to_nom:
            names = ', '.join(resigned_to_nom.mapped('employee_id.name'))
            raise ValidationError(_('Cannot nominate resigned or inactive employee(s): %s.') % names)

        # Check candidate acceptance: candidates requiring invitation must accept before nomination
        unaccepted_lines = to_nominate.filtered(
            lambda l: l.is_director_level and l.invitation_status != 'accepted' and l.career_proximity != 'Manual Nomination'
        )
        if unaccepted_lines:
            raise ValidationError(_('Candidate(s) must accept their succession invitation before nomination.'))

        existing_cands = self.env['succession.candidate'].with_context(active_test=False).search([
            ('critical_position_id', '=', critical_pos.id),
            ('employee_id', 'in', to_nominate.mapped('employee_id').ids)
        ])
        existing_emp_by_id = {c.employee_id.id: c for c in existing_cands}

        created_candidates = self.env['succession.candidate']
        skipped_names = []

        for line in to_nominate:
            emp = line.employee_id
            if not emp:
                continue

            if emp.id in existing_emp_by_id:
                cand = existing_emp_by_id[emp.id]
                if cand.active:
                    continue
                cand.write({'active': True, 'state': 'nominated'})
                created_candidates |= cand
                continue

            role_str = line.job_title or (line.job_id.name if line.job_id else (emp.job_id.name if emp.job_id else 'N/A'))
            justification = (
                _('Discretionary nomination added manually.')
                if line.career_proximity == 'Manual Nomination'
                else _('Auto-Nominated based on Recruitment Promotion Criteria: Position: %s, Grade: %s, Bank Service: %.2f yrs, Total Exp: %.2f yrs.') % (
                    role_str,
                    line.grade_name or 'N/A',
                    line.service_in_company or line.tenure_years or 0.0,
                    line.total_experience or line.total_exp_years or 0.0)
            )
            cfg = self.env['succession.assessment.config'].get_config()
            candidate = self.env['succession.candidate'].with_context(skip_plan_validation=True).create({
                'critical_position_id': critical_pos.id,
                'employee_id': emp.id,
                'nominated_by_id': self.env.user.id,
                'manager_justification': justification,
                'plan_include_exam': True,
                'plan_include_pms': True,
                'plan_include_manager': bool(critical_pos.plan_include_manager),
                'plan_include_self': False,  # Self-assessment disabled
                'plan_include_spmc': bool(critical_pos.plan_include_spmc),
                'spmc_assessor_ids': [(6, 0, critical_pos.spmc_assessor_ids.ids)],
            })
            try:
                candidate.action_nominate()
            except Exception:
                pass
            if candidate.critical_position_id.sudo().required_role_mapping_line_ids and not candidate.competency_gap_ids:
                try:
                    candidate.action_compute_gap_analysis()
                except Exception:
                    pass

            # Sync invitation state only if an invitation record already exists
            inv = line.invitation_id or self.env['succession.candidate.invitation'].search([
                ('critical_position_id', '=', critical_pos.id),
                ('employee_id', '=', emp.id),
            ], limit=1)
            if inv:
                inv.write({
                    'state': 'nominated',
                    'nominated_candidate_id': candidate.id,
                })

            # Send informational direct-nomination notification for Below-Director staff
            if not line.is_director_level and emp.user_id:
                try:
                    critical_pos.message_post(
                        body=_(
                            '<p>Dear <b>%s</b>,</p>'
                            '<p>You have been nominated to the <b>Succession Pipeline</b> for the critical position: <b>%s</b>.</p>'
                            '<p>Your competency evaluation and individual development plan (IDP) will be coordinated with your Line Manager.</p>'
                        ) % (emp.name, critical_pos.display_name),
                        partner_ids=[emp.user_id.partner_id.id],
                        message_type='notification',
                        subtype_xmlid='mail.mt_comment',
                    )
                except Exception:
                    pass

            created_candidates |= candidate

        # Keep nominated lines visible in wizard with updated pipeline status
        selected_lines.write({
            'already_nominated': True,
            'invitation_status': 'already_in_pipeline',
            'is_selected': False,
        })

        count = len(created_candidates)
        cand_names = ", ".join(created_candidates.mapped('employee_id.name'))
        chatter_msg = _('<b>Candidates Nominated to Pipeline:</b> Successfully nominated %d candidate(s): %s.') % (
            count, cand_names
        )
        if skipped_names:
            chatter_msg += _('<br/><i>Note: %d candidate(s) were already active in pipeline and skipped: %s.</i>') % (len(skipped_names), ', '.join(skipped_names))

        critical_pos.message_post(body=chatter_msg)

        if count == 1:
            title = _('Candidate Successfully Nominated')
            msg = _('Successfully nominated 1 candidate to the Succession Pipeline! Assessment scorecards have been initialized.')
        else:
            title = _('Candidates Successfully Nominated')
            msg = _('Successfully nominated %d candidates to the Succession Pipeline! Assessment scorecards have been initialized.') % count

        remaining = self.match_line_ids.filtered(lambda l: bool(l.employee_id))
        next_act = {'type': 'ir.actions.act_window_close'} if not remaining else {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
        }

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Candidate(s) Successfully Nominated'),
                'message': msg,
                'type': 'success',
                'sticky': False,
                'next': next_act,
            }
        }

    @api.onchange('search_employee_id', 'manual_employee_id')
    def _onchange_search_employee_id(self):
        emp = self.search_employee_id or self.manual_employee_id
        if not emp or not self.critical_position_id:
            self.eligibility_feedback_html = False
            self.eligibility_is_eligible = False
            return

        res = self.critical_position_id.evaluate_employee_eligibility(emp)
        emp_name = emp.name
        pos_title = self.critical_position_id.job_id.name if self.critical_position_id.job_id else self.critical_position_id.display_name

        if not res['is_eligible']:
            self.eligibility_is_eligible = False
            reasons_html = ''.join([f'<li style="margin-bottom: 5px;">{reason}</li>' for reason in res['failure_reasons']])
            self.eligibility_feedback_html = f"""
                <div class="alert alert-danger d-flex align-items-start mt-2 mb-0 shadow-sm border border-danger" role="alert" style="background-color: #f8d7da; border-color: #f5c2c7; color: #842029; padding: 12px; border-radius: 6px;">
                    <i class="fa fa-times-circle fa-2x me-3 text-danger mt-1" style="font-size: 1.8rem; margin-right: 12px;"></i>
                    <div class="flex-grow-1">
                        <strong class="fs-6 text-danger d-block mb-1">Employee Does NOT Meet Recruitment &amp; Promotion Criteria</strong>
                        <p class="mb-1 small" style="color: #495057;">
                            <strong>{emp_name}</strong> cannot be invited or nominated for <strong>{pos_title}</strong> because the employee does not meet the following criteria:
                        </p>
                        <ul class="mb-0 small ps-3" style="color: #b02a37;">
                            {reasons_html}
                        </ul>
                    </div>
                </div>
            """
        else:
            self.eligibility_is_eligible = True
            if res['is_already_nominated']:
                self.eligibility_feedback_html = f"""
                    <div class="alert alert-primary d-flex align-items-start mt-2 mb-0 shadow-sm" role="alert" style="background-color: #cff4fc; border-color: #b6effb; color: #055160; padding: 12px; border-radius: 6px;">
                        <i class="fa fa-info-circle fa-2x me-3 text-primary mt-1" style="font-size: 1.8rem; margin-right: 12px;"></i>
                        <div>
                            <strong class="fs-6 text-primary d-block mb-1">Already Nominated into Pipeline</strong>
                            <p class="mb-0 small text-dark">
                                <strong>{emp_name}</strong> meets all promotion criteria and is <strong>already nominated</strong> in the succession pipeline for <strong>{pos_title}</strong>.
                            </p>
                        </div>
                    </div>
                """
            elif res['invitation']:
                inv = res['invitation']
                status_label = dict(inv._fields['state'].selection).get(inv.state, inv.state)
                self.eligibility_feedback_html = f"""
                    <div class="alert alert-info d-flex align-items-start mt-2 mb-0 shadow-sm" role="alert" style="background-color: #e2e3e5; border-color: #d3d6d8; color: #41464b; padding: 12px; border-radius: 6px;">
                        <i class="fa fa-envelope-o fa-2x me-3 text-info mt-1" style="font-size: 1.8rem; margin-right: 12px;"></i>
                        <div>
                            <strong class="fs-6 text-info d-block mb-1">Succession Invitation Already Sent</strong>
                            <p class="mb-0 small text-dark">
                                <strong>{emp_name}</strong> meets all criteria. An invitation was already sent on <strong>{inv.sent_date}</strong> (Current Status: <strong>{status_label}</strong>, Response Deadline: <strong>{inv.deadline_date or 'N/A'}</strong>).
                            </p>
                        </div>
                    </div>
                """
            else:
                self.eligibility_feedback_html = f"""
                    <div class="alert alert-success d-flex align-items-start mt-2 mb-0 shadow-sm border border-success" role="alert" style="background-color: #d1e7dd; border-color: #badbcc; color: #0f5132; padding: 12px; border-radius: 6px;">
                        <i class="fa fa-check-circle fa-2x me-3 text-success mt-1" style="font-size: 1.8rem; margin-right: 12px;"></i>
                        <div>
                            <strong class="fs-6 text-success d-block mb-1">Employee Meets All Criteria!</strong>
                            <p class="mb-0 small text-dark">
                                <strong>{emp_name}</strong> satisfies all official feeder position, grade, tenure, experience, and educational requirements. Click <strong>"Send Succession Invitation"</strong> to send the invitation and notification directly to this candidate.
                            </p>
                        </div>
                    </div>
                """

    def action_send_single_invitation_searched(self):
        self.ensure_one()
        emp = self.search_employee_id or self.manual_employee_id
        if not emp:
            raise ValidationError(_('Please select an employee first.'))
        if not self.critical_position_id:
            raise ValidationError(_('Please select a Critical Position first.'))

        res = self.critical_position_id.evaluate_employee_eligibility(emp)
        emp_name = emp.name

        if not res['is_eligible']:
            bullet_reasons = '\n• '.join(res['failure_reasons'])
            raise ValidationError(_(
                'Cannot send succession invitation to %s!\n\n'
                'The employee does NOT meet Bunna Bank\'s official promotion criteria:\n• %s'
            ) % (emp_name, bullet_reasons))

        if res['is_already_nominated']:
            raise ValidationError(_(
                '%s is already nominated in the succession pipeline for this position.'
            ) % emp_name)

        critical_pos = self.critical_position_id
        policy = self.env['succession.governance.policy'].get_policy()
        if not policy.is_invitation_required(emp, target_critical_position=critical_pos):
            # Candidate is below configured grade -> Direct nominate!
            candidate = self.env['succession.candidate'].with_context(skip_plan_validation=True).create({
                'critical_position_id': critical_pos.id,
                'employee_id': emp.id,
                'nominated_by_id': self.env.user.id,
                'manager_justification': _('Direct Nomination based on Recruitment Criteria (Grade below invitation threshold).'),
                'plan_include_exam': True,
                'plan_include_pms': True,
                'plan_include_manager': bool(critical_pos.plan_include_manager),
                'plan_include_self': False,
                'plan_include_spmc': bool(critical_pos.plan_include_spmc),
                'spmc_assessor_ids': [(6, 0, critical_pos.spmc_assessor_ids.ids)],
            })
            candidate.action_nominate()
            msg = _('Candidate %s is below the configured invitation grade and was directly nominated to the Succession Pipeline.') % emp_name
            critical_pos.message_post(body=msg)
            self.search_employee_id = False
            self.manual_employee_id = False
            self.eligibility_feedback_html = False
            self.eligibility_is_eligible = False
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

        Invitation = self.env['succession.candidate.invitation']
        expiry_days = policy.invitation_expiry_days or 3
        deadline = fields.Date.today() + timedelta(days=expiry_days)

        inv = Invitation.search([
            ('critical_position_id', '=', critical_pos.id),
            ('employee_id', '=', emp.id),
        ], limit=1)

        match_data = res['match_data']
        vals = {
            'critical_position_id': critical_pos.id,
            'employee_id': emp.id,
            'grade_name': match_data.get('grade_name'),
            'tenure_years': match_data.get('service_in_company') or match_data.get('tenure_years'),
            'last_promotion_months': match_data.get('last_promotion_months'),
            'total_exp_years': match_data.get('total_experience') or match_data.get('total_exp_years'),
            'qualification_desc': match_data.get('educational_qualification') or match_data.get('qualification_desc'),
            'sent_date': fields.Date.today(),
            'deadline_date': deadline,
            'state': 'invited',
        }
        if inv:
            inv.write(vals)
        else:
            inv = Invitation.create(vals)

        inv.send_notification_message()

        # Synchronize candidate row in match_line_ids
        existing_line = self.match_line_ids.filtered(lambda l: l.employee_id.id == emp.id)
        if existing_line:
            existing_line.write({
                'invitation_id': inv.id,
                'invitation_status': 'invited',
                'acceptance_end_date': deadline,
                'app_date': deadline,
                'is_selected': False,
            })
        else:
            line_vals = dict(match_data)
            line_vals.update({
                'invitation_id': inv.id,
                'invitation_status': 'invited',
                'acceptance_end_date': deadline,
                'app_date': deadline,
                'is_selected': False,
            })
            self.write({'match_line_ids': [(0, 0, line_vals)]})

        critical_pos.message_post(
            body=_('Succession invitation directly sent to candidate %s (Response Deadline: %s).') % (emp_name, deadline)
        )

        self.search_employee_id = False
        self.manual_employee_id = False
        self.eligibility_feedback_html = False
        self.eligibility_is_eligible = False

        msg = _('Succession invitation successfully sent to %s (Response Deadline: %s).') % (emp_name, deadline)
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

    def action_add_searched_candidate(self):
        """Alias to action_send_single_invitation_searched."""
        return self.action_send_single_invitation_searched()

    def action_nominate_manual(self):
        """Redirect manual nomination to action_send_single_invitation_searched."""
        if self.manual_employee_id and not self.search_employee_id:
            self.search_employee_id = self.manual_employee_id
        return self.action_send_single_invitation_searched()


class SuccessionAutoMatchLine(models.TransientModel):
    _name = 'succession.auto.match.line'
    _description = 'Succession Auto-Match Candidate Line'
    _order = 'service_in_company desc, total_experience desc, employee_id'

    wizard_id = fields.Many2one('succession.auto.match.wizard', string='Wizard', ondelete='cascade', index=True)
    is_selected = fields.Boolean(string=' ', default=False)
    already_nominated = fields.Boolean(string='Already in Pipeline', default=False)

    # ── Fields matching Image 1 (Internal Recruitment Eligible Employees) ──
    employee_id = fields.Many2one('hr.employee', string='Name', required=False, index=True)

    @api.model_create_multi
    def create(self, vals_list):
        cleaned_vals = [v for v in vals_list if v.get('employee_id')]
        if not cleaned_vals:
            return self.browse()
        return super().create(cleaned_vals)
    acceptance_end_date = fields.Date(string='Acceptance End Date')
    app_date = fields.Date(string='Match / Application Date')
    grade_name = fields.Char(string='Grade')
    job_title = fields.Char(string='Position')
    category = fields.Char(string='Category')
    employment_type = fields.Char(string='Employment Type')
    gender = fields.Char(string='Gender')
    current_location = fields.Char(string='Current Location')
    current_department = fields.Char(string='Current Department')
    educational_qualification = fields.Char(string='Educational Qualification')
    service_in_company = fields.Float(string='Service in Company', digits=(16, 2))
    relevant_experience = fields.Float(string='Relevant Exp', digits=(16, 2))
    employment_experience = fields.Float(string='Employment Experience', digits=(16, 2))
    total_experience = fields.Float(string='Total Experience', digits=(16, 2))

    # ── Succession Workflow & Tracking Fields ──
    invitation_id = fields.Many2one('succession.candidate.invitation', string='Invitation', readonly=True, index=True)
    latest_pms_score = fields.Float(string='Latest PMS Score', digits=(16, 2))
    invitation_status = fields.Selection([
        ('none', 'Not Invited'),
        ('invited', 'Invitation Sent'),
        ('accepted', 'Invitation Accepted'),
        ('declined', 'Declined'),
        ('expired', 'Expired'),
        ('already_in_pipeline', 'In Pipeline'),
    ], string='Status', default='none', readonly=True, index=True)

    is_director_level = fields.Boolean(
        string='Is Director Level',
        compute='_compute_is_director_level',
        store=True,
        index=True
    )
    succession_track = fields.Char(
        string='Succession Track',
        compute='_compute_is_director_level',
        store=True
    )

    @api.depends('employee_id', 'job_title', 'grade_name', 'wizard_id.critical_position_id')
    def _compute_is_director_level(self):
        policy = self.env['succession.governance.policy'].sudo().get_policy()
        for rec in self:
            crit_pos = rec.wizard_id.critical_position_id if rec.wizard_id else False
            is_req = policy.is_invitation_required(rec.employee_id, target_critical_position=crit_pos)
            rec.is_director_level = is_req
            rec.succession_track = _('Requires Invitation') if is_req else _('Direct Track')

    # Legacy / helper aliases for compatibility
    job_id = fields.Many2one('hr.job', string='Current Position Job', compute='_compute_job_dept', store=True, index=True)
    department_id = fields.Many2one('hr.department', string='Department Rec', compute='_compute_job_dept', store=True, index=True)
    tenure_years = fields.Float(string='Bank Service (Years)', compute='_compute_legacy_exp', store=True)
    total_exp_years = fields.Float(string='Total Experience (Years)', compute='_compute_legacy_exp', store=True)
    last_promotion_months = fields.Float(string='Months Since Last Promotion', digits=(16, 1))
    qualification_desc = fields.Char(string='Educational Qualification & CGPA')
    eligibility_status = fields.Char(string='Eligibility Status', default='Eligible - Meets Promotion Criteria')
    career_proximity = fields.Char(string='Role Alignment')
    grade_match_desc = fields.Char(string='Grade Match')
    title_match_desc = fields.Char(string='Position Alignment')
    criteria_match_desc = fields.Char(string='Experience & Qualification')
    composite_score = fields.Float(string='Recruitment Match Score (%)')
    grade_pts = fields.Float(string='Grade Pts')
    career_pts = fields.Float(string='Position Pts')
    tenure_pts = fields.Float(string='Exp Pts')
    edu_pts = fields.Float(string='Edu Pts')

    @api.depends('employee_id')
    def _compute_job_dept(self):
        for rec in self:
            if rec.employee_id:
                rec.job_id = rec.employee_id.job_id or getattr(rec.employee_id, 'job_position', False)
                rec.department_id = rec.employee_id.department_id
            else:
                rec.job_id = False
                rec.department_id = False

    @api.depends('service_in_company', 'total_experience')
    def _compute_legacy_exp(self):
        for rec in self:
            rec.tenure_years = rec.service_in_company
            rec.total_exp_years = rec.total_experience

    @api.onchange('employee_id')
    def _onchange_employee_id(self):
        if self.employee_id:
            emp = self.employee_id
            emp_job = emp.job_id or getattr(emp, 'job_position', False)
            emp_grade = emp.job_grade or getattr(emp, 'grade_id', False)
            self.job_title = emp.job_id.name or emp.job_title or (emp_job.name if emp_job else '')
            self.grade_name = emp_grade.grade_code if emp_grade and getattr(emp_grade, 'grade_code', False) else (emp_grade.display_name if emp_grade else '')
            self.category = emp_job.employee_category if emp_job and hasattr(emp_job, 'employee_category') else 'Non Managerial'
            self.employment_type = emp_job.type_of_employment if emp_job and hasattr(emp_job, 'type_of_employment') else 'Permanent'
            self.gender = emp.gender or ''
            self.current_location = emp.default_operating_unit_id.name if emp.default_operating_unit_id else ''
            self.current_department = emp.department_id.name if emp.department_id else ''
            self.career_proximity = 'Manual Nomination'
            self.composite_score = 50.0

    def action_send_single_invitation(self):
        self.ensure_one()
        if not self.employee_id:
            raise ValidationError(_('Please select an employee.'))
        if self.env['succession.candidate'].sudo()._is_employee_resigned(self.employee_id):
            raise ValidationError(_('Cannot send invitation to %s because the employee has resigned or is inactive.') % self.employee_id.name)
        if self.already_nominated:
            raise ValidationError(_('This candidate is already nominated in the succession pipeline.'))
        if not self.is_director_level:
            return self.action_direct_nominate_single()

        critical_pos = self.wizard_id.critical_position_id
        Invitation = self.env['succession.candidate.invitation']
        inv = Invitation.search([
            ('critical_position_id', '=', critical_pos.id),
            ('employee_id', '=', self.employee_id.id),
        ], limit=1)

        policy = self.env['succession.governance.policy'].get_policy()
        expiry_days = policy.invitation_expiry_days or 3
        deadline = fields.Date.today() + timedelta(days=expiry_days)

        vals = {
            'critical_position_id': critical_pos.id,
            'employee_id': self.employee_id.id,
            'grade_name': self.grade_name,
            'tenure_years': self.service_in_company or self.tenure_years,
            'last_promotion_months': self.last_promotion_months,
            'total_exp_years': self.total_experience or self.total_exp_years,
            'qualification_desc': self.educational_qualification or self.qualification_desc,
            'sent_date': fields.Date.today(),
            'deadline_date': deadline,
            'state': 'invited',
        }
        if inv:
            inv.write(vals)
        else:
            inv = Invitation.create(vals)

        inv.send_notification_message()
        self.write({
            'invitation_id': inv.id,
            'invitation_status': 'invited',
            'acceptance_end_date': deadline,
            'app_date': deadline,
            'is_selected': False,
        })
        msg = _('Succession invitation successfully sent to %s directly from Auto Match.') % self.employee_id.name
        critical_pos.message_post(body=msg)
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

    def action_direct_nominate_single(self):
        self.ensure_one()
        if self.is_director_level:
            raise ValidationError(_('Candidate %s must accept the succession invitation before nomination.') % self.employee_id.name)
        return self.action_nominate()

    def action_nominate(self):
        self.ensure_one()
        critical_pos = self.wizard_id.critical_position_id
        if not self.employee_id:
            raise ValidationError(_('Please select an employee before nominating.'))
        if self.env['succession.candidate'].sudo()._is_employee_resigned(self.employee_id):
            raise ValidationError(_('Cannot nominate %s because the employee has resigned or is inactive.') % self.employee_id.name)

        # Check acceptance before nomination
        if self.is_director_level and self.invitation_status != 'accepted' and self.career_proximity != 'Manual Nomination':
            raise ValidationError(_('Candidate %s must accept the succession invitation before nomination.') % self.employee_id.name)
        
        # Check if already a candidate
        existing = self.env['succession.candidate'].search([
            ('critical_position_id', '=', critical_pos.id),
            ('employee_id', '=', self.employee_id.id)
        ])
        if existing:
            raise ValidationError(_('%s is already nominated for this position.') % self.employee_id.name)
            
        role_str = self.job_title or (self.job_id.name if self.job_id else (self.employee_id.job_id.name if self.employee_id.job_id else 'N/A'))
        justification = (
            _('Discretionary nomination added manually.')
            if self.career_proximity == 'Manual Nomination'
            else _('Auto-Nominated based on Recruitment Promotion Criteria: Position: %s, Grade: %s, Bank Service: %.2f yrs, Total Exp: %.2f yrs.') % (
                role_str,
                self.grade_name or 'N/A',
                self.service_in_company or self.tenure_years or 0.0,
                self.total_experience or self.total_exp_years or 0.0)
        )
        cfg = self.env['succession.assessment.config'].get_config()
        candidate = self.env['succession.candidate'].with_context(skip_plan_validation=True).create({
            'critical_position_id': critical_pos.id,
            'employee_id': self.employee_id.id,
            'nominated_by_id': self.env.user.id,
            'manager_justification': justification,
            'plan_include_exam': True,
            'plan_include_pms': True,
            'plan_include_manager': bool(critical_pos.plan_include_manager),
            'plan_include_self': False,  # Self-assessment disabled
            'plan_include_spmc': bool(critical_pos.plan_include_spmc),
            'spmc_assessor_ids': [(6, 0, critical_pos.spmc_assessor_ids.ids)],
        })
        try:
            candidate.action_nominate()
        except Exception:
            pass
        if candidate.critical_position_id.sudo().required_role_mapping_line_ids and not candidate.competency_gap_ids:
            try:
                candidate.action_compute_gap_analysis()
            except Exception:
                pass

        # Sync invitation state only if an invitation record already exists
        inv = self.invitation_id or self.env['succession.candidate.invitation'].search([
            ('critical_position_id', '=', critical_pos.id),
            ('employee_id', '=', self.employee_id.id),
        ], limit=1)
        if inv:
            inv.write({
                'state': 'nominated',
                'nominated_candidate_id': candidate.id,
            })

        # Send direct nomination notification for below-director staff
        if not self.is_director_level and self.employee_id.user_id:
            try:
                critical_pos.message_post(
                    body=_(
                        '<p>Dear <b>%s</b>,</p>'
                        '<p>You have been nominated to the <b>Succession Pipeline</b> for the critical position: <b>%s</b>.</p>'
                        '<p>Your competency evaluation and individual development plan (IDP) will be coordinated with your Line Manager.</p>'
                    ) % (self.employee_id.name, critical_pos.display_name),
                    partner_ids=[self.employee_id.user_id.partner_id.id],
                    message_type='notification',
                    subtype_xmlid='mail.mt_comment',
                )
            except Exception:
                pass
        emp_name = self.employee_id.name
        wizard = self.wizard_id
        # Keep candidate visible in Auto-Match table with updated pipeline status
        self.write({
            'already_nominated': True,
            'invitation_status': 'already_in_pipeline',
            'is_selected': False,
        })

        remaining = wizard.match_line_ids.filtered(lambda l: bool(l.employee_id))
        next_act = {'type': 'ir.actions.act_window_close'} if not remaining else {
            'type': 'ir.actions.act_window',
            'res_model': wizard._name,
            'res_id': wizard.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
        }

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Candidate Successfully Nominated'),
                'message': _('Successfully nominated 1 candidate to the Succession Pipeline! Assessment scorecards and evaluation plan has been initialized.'),
                'type': 'success',
                'sticky': False,
                'next': next_act,
            }
        }
