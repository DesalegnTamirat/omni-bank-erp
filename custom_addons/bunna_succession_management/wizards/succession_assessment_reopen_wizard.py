# -*- coding: utf-8 -*-
from odoo import api, fields, models, _
from odoo.exceptions import UserError


class SuccessionAssessmentReopenWizard(models.TransientModel):
    """Reopen / Re-Assess a succession candidate with flexible plan-style component selection."""
    _name = 'succession.assessment.reopen.wizard'
    _description = 'Re-Assess Succession Candidate'

    candidate_id = fields.Many2one('succession.candidate', string='Candidate', required=True, readonly=True, index=True)
    select_all_candidates = fields.Boolean(string='Select All Eligible Candidates', default=True)
    candidate_ids = fields.Many2many(
        'succession.candidate', 'succ_reopen_wiz_cand_rel', 'wizard_id', 'candidate_id',
        string='Candidates to Re-Assess',
        domain="[('critical_position_id', '=', critical_position_id), ('state', 'in', ('assessed', 'approved', 'rejected', 'waitlisted'))]")
    employee_id = fields.Many2one(related='candidate_id.employee_id', string='Employee', readonly=True)
    critical_position_id = fields.Many2one(related='candidate_id.critical_position_id', string='Critical Position', readonly=True)
    current_cycle = fields.Integer(string='Assessment # to Archive', readonly=True, default=1)
    current_assessment_display = fields.Char(
        string='Assessment to Archive', compute='_compute_current_assessment_display')
    current_state = fields.Selection([
        ('draft', 'Draft'),
        ('nominated', 'Nominated'),
        ('assessed', 'Assessed'),
        ('approved', 'SPMC Approved'),
        ('placed', 'Deployed / Placed'),
        ('rejected', 'Rejected'),
        ('waitlisted', 'Waitlisted'),
    ], string='Current Status', readonly=True)
    previous_score = fields.Float(string='Current Final Score (%)', digits=(16, 2), readonly=True)
    previous_readiness_id = fields.Many2one('succession.readiness.level', string='Current Readiness', readonly=True)

    # Previous evaluator snapshot
    previous_manager_id = fields.Many2one('hr.employee', string='Line Manager', readonly=True)
    previous_spmc_assessor_ids = fields.Many2many(
        'res.users', 'succ_reopen_wiz_prev_spmc_rel', 'wizard_id', 'user_id',
        string='Previous SPMC Assessors', readonly=True)

    reopen_mode = fields.Selection([
        ('new_cycle', 'Start New Re-Assessment (Archive Current & Reset Selected Components)'),
        ('revise', 'Revise Existing Scores (Archive Snapshot & Unlock Editing Only)'),
    ], string='Re-Assessment Mode', required=True, default='new_cycle')

    line_ids = fields.One2many(
        'succession.assessment.reopen.wizard.line', 'wizard_id',
        string='Assessment Components')
    has_competency_selected = fields.Boolean(
        string='Competency Selected for Re-Assessment',
        compute='_compute_has_competency_selected')

    # Competency Evaluator Assignment (ONLY applies when Competency Assessment is included)
    evaluator_assignment_mode = fields.Selection([
        ('keep_previous', 'Keep Previous Competency Evaluators (Same Line Manager & SPMC Assessors)'),
        ('reassign', 'Assign / Change Competency Evaluators for This Re-Assessment'),
    ], string='Competency Evaluators', required=True, default='keep_previous')

    plan_include_manager = fields.Boolean(
        string='Include Line Manager Evaluation', default=True)
    plan_include_spmc = fields.Boolean(
        string='Include SPMC Committee Evaluation', default=True)
    spmc_assessor_ids = fields.Many2many(
        'res.users', 'succ_reopen_wiz_new_spmc_rel', 'wizard_id', 'user_id',
        string='Assigned SPMC Assessors',
        domain=lambda self: self._domain_spmc_users())
    notify_evaluators = fields.Boolean(
        string='Send To-Do Notifications to Competency Evaluators', default=True)

    reason = fields.Text(string='Reason for Re-Assessment', required=True)

    @api.depends('current_cycle')
    def _compute_current_assessment_display(self):
        for rec in self:
            rec.current_assessment_display = _('Assessment #%d') % (rec.current_cycle or 1)

    @api.depends('reopen_mode', 'line_ids.reassess', 'line_ids.component_source', 'line_ids.component_id.source', 'candidate_id.has_competency_assessment')
    def _compute_has_competency_selected(self):
        for rec in self:
            if rec.reopen_mode == 'revise':
                rec.has_competency_selected = bool(rec.candidate_id.has_competency_assessment)
            else:
                rec.has_competency_selected = bool(rec.line_ids.filtered(
                    lambda l: l.reassess and (l.component_source or l.component_id.source or l.result_id.component_id.source) == 'competency_eval'
                ))

    def _domain_spmc_users(self):
        group = self.env.ref('bunna_succession_management.group_succession_spmc', raise_if_not_found=False)
        return [('group_ids', 'in', [group.id])] if group else []

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        cand_id = res.get('candidate_id') or self.env.context.get('default_candidate_id') or self.env.context.get('active_id')
        if cand_id:
            cand = self.env['succession.candidate'].browse(cand_id)
            if cand.exists():
                prev_spmc_ids = cand.spmc_assessor_ids.ids or (
                    [cand.spmc_assigned_user_id.id] if cand.spmc_assigned_user_id else []
                )
                res.setdefault('candidate_id', cand.id)
                res.setdefault('current_cycle', cand.assessment_cycle or 1)
                res.setdefault('current_state', cand.state)
                res.setdefault('previous_score', cand.final_assessment_score or 0.0)
                if cand.readiness_level_id:
                    res.setdefault('previous_readiness_id', cand.readiness_level_id.id)
                if cand.parent_id:
                    res.setdefault('previous_manager_id', cand.parent_id.id)
                if prev_spmc_ids:
                    res.setdefault('previous_spmc_assessor_ids', [(6, 0, prev_spmc_ids)])
                    res.setdefault('spmc_assessor_ids', [(6, 0, prev_spmc_ids)])
                res.setdefault('plan_include_manager', cand.plan_include_manager)
                res.setdefault('plan_include_spmc', cand.plan_include_spmc)

                # Build flexible plan-style rows from candidate's active scorecard components
                source_labels = {
                    'manual': _('PPDD Manual Entry'),
                    'pms': _('Auto-Fetched (Latest PMS)'),
                    'competency_eval': _('Multi-Rater (Manager & SPMC)'),
                }
                lines_data = []
                for r in cand.assessment_result_ids:
                    comp = r.component_id
                    if not comp or not (comp.enabled and comp.active):
                        continue
                    src = comp.source or 'manual'
                    lines_data.append((0, 0, {
                        'result_id': r.id,
                        'component_id': comp.id,
                        'component_name': comp.name,
                        'component_source': src,
                        'scored_by_display': source_labels.get(src, _('PPDD Manual Entry')),
                        'weight': r.weight or 0.0,
                        'current_score': r.display_score or 0.0,
                        'waived': bool(r.waived),
                        'reassess': bool(not r.waived),
                    }))
                res['line_ids'] = lines_data
        return res

    def _reopen_self_modal(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': _('Re-Assess Candidate: %s') % (self.employee_id.name or ''),
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'views': [(False, 'form')],
            'target': 'new',
        }

    def action_select_all_components(self):
        self.ensure_one()
        for line in self.line_ids:
            if not line.waived:
                line.reassess = True
        return self._reopen_self_modal()

    def action_clear_components(self):
        self.ensure_one()
        for line in self.line_ids:
            line.reassess = False
        return self._reopen_self_modal()

    @api.onchange('select_all_candidates')
    def _onchange_select_all_candidates(self):
        if self.select_all_candidates and self.critical_position_id:
            eligible = self.env['succession.candidate'].search([
                ('critical_position_id', '=', self.critical_position_id.id),
                ('state', 'in', ('assessed', 'approved', 'rejected', 'waitlisted')),
            ])
            self.candidate_ids = [(6, 0, eligible.ids)]
        elif not self.select_all_candidates:
            self.candidate_ids = [(5, 0, 0)]

    def action_confirm(self):
        self.ensure_one()
        cand = self.candidate_id
        selected_lines = self.line_ids.filtered('reassess')

        if self.reopen_mode == 'new_cycle' and self.line_ids and not selected_lines:
            raise UserError(_(
                'Please select at least one Assessment Component to re-assess (toggle "Re-Assess?" ON), '
                'or switch to "Revise Existing Scores".'
            ))

        has_comp = self.has_competency_selected or (
            self.reopen_mode == 'new_cycle' and bool(selected_lines.filtered(
                lambda l: (l.component_source or l.component_id.source or l.result_id.component_id.source) == 'competency_eval'
            ))
        )

        if has_comp and self.evaluator_assignment_mode == 'reassign':
            if not (self.plan_include_manager or self.plan_include_spmc):
                raise UserError(_('Please enable at least one Competency Evaluator (Line Manager or SPMC Committee).'))
            if self.plan_include_spmc and not self.spmc_assessor_ids:
                raise UserError(_('Please select at least one SPMC Committee Assessor under Assigned SPMC Assessors.'))
            # Validate that the SPMC assessors have actually been changed when 'reassign' is selected.
            # default_get pre-fills spmc_assessor_ids with the previous assessors, so submitting
            # without modifying them means the user selected "change" but changed nothing.
            if self.plan_include_spmc and self.spmc_assessor_ids:
                new_ids = set(self.spmc_assessor_ids.ids)
                prev_ids = set(self.previous_spmc_assessor_ids.ids)
                if new_ids == prev_ids:
                    raise UserError(_(
                        'No Change Detected in SPMC Assessors!\n\n'
                        'You selected "Assign / Change Competency Evaluators for This Re-Assessment" '
                        'but the Assigned SPMC Assessors are identical to the previous assessors.\n\n'
                        'Please either:\n'
                        '• Add, remove, or replace one or more SPMC Assessors, or\n'
                        '• Switch back to "Keep Previous Competency Evaluators" to reuse the same assessors.'
                    ))

        if self.reopen_mode == 'new_cycle':
            for l in self.line_ids:
                if not l.waived and not l.reassess and not (l.justification or '').strip():
                    raise UserError(_(
                        'Please provide a Justification for unchecked component "%s".'
                    ) % (l.component_name or 'Component'))

        targets = self.candidate_ids or self.candidate_id
        if not targets:
            raise UserError(_('Please select at least one candidate to re-assess.'))
        selected_comp_ids = selected_lines.mapped('component_id').ids
        for target_cand in targets:
            if target_cand.id == cand.id:
                reset_result_ids = selected_lines.mapped('result_id').ids
            else:
                reset_result_ids = target_cand.assessment_result_ids.filtered(
                    lambda r: r.component_id.id in selected_comp_ids
                ).ids
            target_cand._reopen_assessment(
                self.reason,
                reopen_mode=self.reopen_mode,
                reset_result_ids=reset_result_ids,
                evaluator_assignment_mode=self.evaluator_assignment_mode if has_comp else 'keep_previous',
                plan_include_manager=self.plan_include_manager,
                plan_include_spmc=self.plan_include_spmc,
                spmc_assessor_ids=self.spmc_assessor_ids.ids,
                notify_evaluators=self.notify_evaluators,
            )
            if self.reopen_mode == 'new_cycle':
                unchecked_lines = self.line_ids.filtered(lambda l: not l.waived and not l.reassess)
                for ul in unchecked_lines:
                    res_line = target_cand.assessment_result_ids.filtered(
                        lambda r: r.component_id.id == ul.component_id.id
                    )
                    if res_line:
                        res_line.sudo().write({
                            'waived': True,
                            'waiver_reason': ul.justification,
                            'score': 0.0,
                        })
        msg = (
            _('Assessment #%d archived to Assessment History. %s is now open in Assessment #%d for re-assessment.')
            % (self.current_cycle or 1, cand.employee_id.name or cand.display_name, cand.assessment_cycle or 1)
            if self.reopen_mode == 'new_cycle'
            else _('Snapshot archived. Existing evaluations unlocked for %s to revise scores.')
            % (cand.employee_id.name or cand.display_name)
        )
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Re-Assessment Initiated'),
                'message': msg,
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.act_window_close'},
            }
        }


class SuccessionAssessmentReopenWizardLine(models.TransientModel):
    """Per-component selection line on the Re-Assess Candidate wizard."""
    _name = 'succession.assessment.reopen.wizard.line'
    _description = 'Re-Assess Candidate Component Line'
    _order = 'id'

    wizard_id = fields.Many2one(
        'succession.assessment.reopen.wizard', required=True, ondelete='cascade', index=True)
    result_id = fields.Many2one(
        'succession.candidate.assessment.result', string='Candidate Result', index=True)
    component_id = fields.Many2one(
        'succession.assessment.component', string='Component', index=True)
    component_name = fields.Char(string='Assessment Component', related='component_id.name', store=True, readonly=True)
    component_source = fields.Selection(
        string='Source', related='component_id.source', store=True, readonly=True)
    scored_by_display = fields.Char(string='Scored By', readonly=True)
    weight = fields.Float(string='Weight (%)', digits=(16, 2), readonly=True)
    current_score = fields.Float(string='Current Score', digits=(16, 2), readonly=True)
    waived = fields.Boolean(string='N/A', readonly=True)
    reassess = fields.Boolean(string='Re-Assess?')
    justification = fields.Char(string='Justification')
    action_preview = fields.Char(string='Action', compute='_compute_action_preview')

    @api.depends('reassess', 'waived', 'component_source', 'current_score')
    def _compute_action_preview(self):
        for line in self:
            if line.waived:
                line.action_preview = _('N/A (Exempt)')
            elif line.component_source == 'pms':
                line.action_preview = _('Refresh Latest PMS Appraisal') if line.reassess else _('Auto-Synced (Latest PMS)')
            elif line.reassess:
                line.action_preview = (
                    _('Reset & Re-Evaluate Competency')
                    if line.component_source == 'competency_eval'
                    else _('Reset to 0.00 (PPDD Re-Entry)')
                )
            else:
                line.action_preview = _('Keep Previous Score (%.2f)') % (line.current_score or 0.0)
