# -*- coding: utf-8 -*-
from odoo import models, fields, api


class ResConfigSettings(models.TransientModel):
    _inherit = 'res.config.settings'

    discipline_sla_target_days = fields.Integer(
        string='Disciplinary SLA Target (Working Days)',
        default=10,
        config_parameter='discipline.sla_target_days',
        help='Standard SLA resolution window in working days for disciplinary cases.'
    )

    discipline_appeal_window_days = fields.Integer(
        string='Appeal Submission Window (Working Days)',
        default=5,
        config_parameter='discipline_management.appeal_window_days',
        help='Maximum number of working days an employee has to submit an appeal after receiving notice.'
    )

    discipline_max_suspension_days = fields.Integer(
        string='Maximum Precautionary Suspension (Days)',
        default=30,
        config_parameter='discipline.max_suspension_days',
        help='Maximum allowed duration in working days for precautionary suspension.'
    )

    discipline_investigation_target_days = fields.Integer(
        string='Investigation Target Window (Working Days)',
        default=10,
        config_parameter='discipline.investigation_target_days',
        help='Default target completion window in working days for internal audit investigations.'
    )

    discipline_coach_max_punishment = fields.Selection([
        ('verbal_warning', 'Verbal Warning Only (Level 5 Minor)'),
        ('first_warning_penalty', 'Up to 1st Written Warning (Level 4 Low)'),
        ('second_warning_penalty', 'Up to 2nd Written Warning (Level 3 Medium)'),
        ('final_warning_penalty', 'Up to Final Written Warning (Level 2 High)'),
        ('dismissal', 'Up to Dismissal / Separation (Level 1 Critical)'),
    ], string='Direct Coach Max Punishment Authority',
       default='final_warning_penalty',
       config_parameter='discipline.coach_max_punishment',
       help='Maximum disciplinary sanction a Direct Coach / Line Manager is authorized to directly enforce without escalating to the Disciplinary Committee.')

    discipline_enable_email_notifications = fields.Boolean(
        string='Enable External Email Notifications',
        default=False,
        config_parameter='discipline.enable_email_notifications',
        help='When enabled, formal disciplinary actions and warnings dispatch external SMTP emails to followers. Keep disabled on test and development databases without active mail servers.'
    )

    enable_attendance_discipline_cases = fields.Boolean(
        string='Enable Automated Attendance Disciplinary Cases',
        default=False,
        config_parameter='discipline.enable_attendance_discipline_cases',
        help='When enabled, the background engine scans attendance and lateness to generate disciplinary cases. Keep disabled on demo and staging databases.'
    )

    absence_warning_consecutive_days = fields.Integer(
        string='Consecutive Absence for Final Warning (Days)',
        default=3,
        config_parameter='discipline.absence_warning_consecutive_days',
        help='Number of consecutive unexcused absence days that automatically triggers a Final Written Warning.'
    )

    absence_dismissal_consecutive_days = fields.Integer(
        string='Consecutive Absence for Dismissal (Days)',
        default=5,
        config_parameter='discipline.absence_dismissal_consecutive_days',
        help='Number of consecutive unexcused absence days that automatically triggers a Critical Misconduct / Dismissal case.'
    )

    absence_cumulative_days_threshold = fields.Integer(
        string='Initial Absence Threshold for Warning (Days)',
        default=1,
        config_parameter='discipline.absence_cumulative_days_threshold',
        help='Initial unexcused absence days to trigger First Written Warning. Default is 1 day.'
    )

    # -------------------------------------------------------------------------
    # Configurable Statutory Offenses for Attendance Breaches (CBA vs Managerial)
    # -------------------------------------------------------------------------
    # 1. Consecutive Absence: Dismissal (>= 5 Days)
    absence_dismissal_cba_offense_id = fields.Many2one(
        'discipline.offense',
        string='Dismissal Absence Article (Non-Managerial / CBA)',
        domain="[('staff_category', 'in', ['non_managerial', 'all'])]",
        help='Governing statutory article clause applied to non-managerial staff for consecutive unexcused absence exceeding 5 days.'
    )
    absence_dismissal_mgr_offense_id = fields.Many2one(
        'discipline.offense',
        string='Dismissal Absence Article (Managerial)',
        domain="[('staff_category', 'in', ['managerial', 'all'])]",
        help='Governing statutory article clause applied to managerial staff for consecutive unexcused absence exceeding 5 days.'
    )

    # 2. Consecutive Absence: Prolonged (3-4 Days)
    absence_prolonged_cba_offense_id = fields.Many2one(
        'discipline.offense',
        string='Prolonged Absence Article (Non-Managerial / CBA)',
        domain="[('staff_category', 'in', ['non_managerial', 'all'])]",
        help='Governing statutory article clause applied to non-managerial staff for 3–4 consecutive unexcused absence days.'
    )
    absence_prolonged_mgr_offense_id = fields.Many2one(
        'discipline.offense',
        string='Prolonged Absence Article (Managerial)',
        domain="[('staff_category', 'in', ['managerial', 'all'])]",
        help='Governing statutory article clause applied to managerial staff for prolonged unexcused absence.'
    )

    # 3. Minor Absence: 1-2 Days
    absence_minor_cba_offense_id = fields.Many2one(
        'discipline.offense',
        string='Minor Absence Article (Non-Managerial / CBA)',
        domain="[('staff_category', 'in', ['non_managerial', 'all'])]",
        help='Governing statutory article clause applied to non-managerial staff for initial 1–2 unexcused absence days.'
    )
    absence_minor_mgr_offense_id = fields.Many2one(
        'discipline.offense',
        string='Minor Absence Article (Managerial)',
        domain="[('staff_category', 'in', ['managerial', 'all'])]",
        help='Governing statutory article clause applied to managerial staff for initial unexcused absence.'
    )

    # 4. Cumulative Monthly Absences (Non-Consecutive within Month / Evaluation Window)
    absence_monthly_threshold_days = fields.Integer(
        string='Cumulative Monthly Absence Threshold (Days)',
        default=3,
        config_parameter='discipline.absence_monthly_threshold_days',
        help='Total non-consecutive unexcused absence days within rolling evaluation window/month triggering progressive discipline.'
    )
    absence_monthly_cba_offense_id = fields.Many2one(
        'discipline.offense',
        string='Monthly Cumulative Absence Article (Non-Managerial / CBA)',
        domain="[('staff_category', 'in', ['non_managerial', 'all'])]",
        help='Governing statutory article clause applied to non-managerial staff for cumulative non-consecutive monthly absences.'
    )
    absence_monthly_mgr_offense_id = fields.Many2one(
        'discipline.offense',
        string='Monthly Cumulative Absence Article (Managerial)',
        domain="[('staff_category', 'in', ['managerial', 'all'])]",
        help='Governing statutory article clause applied to managerial staff for cumulative monthly absences.'
    )

    # 5. Cumulative Lateness & Tardiness
    attendance_late_cba_offense_id = fields.Many2one(
        'discipline.offense',
        string='Lateness Article (Non-Managerial / CBA)',
        domain="[('staff_category', 'in', ['non_managerial', 'all'])]",
        help='Governing statutory article clause applied to non-managerial staff for exceeding cumulative lateness threshold.'
    )
    attendance_late_mgr_offense_id = fields.Many2one(
        'discipline.offense',
        string='Lateness Article (Managerial)',
        domain="[('staff_category', 'in', ['managerial', 'all'])]",
        help='Governing statutory article clause applied to managerial staff for lateness violations.'
    )

    # 6. Shift End Departure & Force Check-Out ("Do not close at shift end")
    enable_force_checkout_discipline = fields.Boolean(
        string='Enable Force Check-Out Disciplinary Cases',
        default=False,
        config_parameter='discipline.enable_force_checkout_discipline',
        help='If checked, repeated force check-outs exceeding the threshold will trigger minor disciplinary cases.'
    )

    attendance_force_checkout_threshold = fields.Integer(
        string='Forced Check-Out Threshold Count',
        default=3,
        config_parameter='discipline.attendance_force_checkout_threshold',
        help='Number of forced check-out violations within rolling period to trigger disciplinary action (when enabled).'
    )

    attendance_force_checkout_cba_offense_id = fields.Many2one(
        'discipline.offense',
        string='Shift Close / Force Check-Out Article (Non-Managerial / CBA)',
        domain="[('staff_category', 'in', ['non_managerial', 'all'])]",
        help='Governing statutory article clause applied to non-managerial staff for leaving early or failing to close shift.'
    )
    attendance_force_checkout_mgr_offense_id = fields.Many2one(
        'discipline.offense',
        string='Shift Close / Force Check-Out Article (Managerial)',
        domain="[('staff_category', 'in', ['managerial', 'all'])]",
        help='Governing statutory article clause applied to managerial staff for failing to close shift or unclosed shifts.'
    )

    attendance_late_minutes_threshold = fields.Integer(
        string='Cumulative Late Time Threshold (Minutes)',
        default=60,
        config_parameter='discipline.attendance_late_minutes_threshold',
        help='Total cumulative late duration in minutes across evaluation period to trigger disciplinary action.'
    )

    attendance_lateness_threshold = fields.Integer(
        string='Late Time Count Threshold (Legacy)',
        default=3,
        config_parameter='discipline.attendance_lateness_threshold',
        help='Legacy count threshold.'
    )

    attendance_rolling_days = fields.Integer(
        string='Attendance Violation Rolling Period (Days)',
        default=30,
        config_parameter='discipline.attendance_rolling_days',
        help='Rolling evaluation window in days for monitoring attendance thresholds.'
    )

    discipline_system_launch_date = fields.Date(
        string='Disciplinary System Go-Live Date',
        help='Initial start date for automated disciplinary tracking. Absences prior to this date will never be evaluated by the nightly cron.'
    )

    # Master Governance Role Configuration (Dynamic Resolution Engine)
    discipline_cpco_user_id = fields.Many2one(
        'res.users',
        string='Disciplinary Committee Chair (CPCO)',
        config_parameter='discipline.cpco_user_id',
        help='Designated user acting as the Chief People & Culture Officer (Committee Chairperson & Managerial Suspension Approver).'
    )

    discipline_secretary_user_id = fields.Many2one(
        'res.users',
        string='Committee Secretary (POMD Director)',
        config_parameter='discipline.secretary_user_id',
        help='Designated user acting as the People Operations Directorate Director (Committee Secretary).'
    )

    discipline_legal_user_id = fields.Many2one(
        'res.users',
        string='Legal Directorate Representative',
        config_parameter='discipline.legal_user_id',
        help='Designated user acting as the Legal Services Directorate Director / Representative.'
    )

    discipline_union_user_id = fields.Many2one(
        'res.users',
        string='Labour Union Representative',
        config_parameter='discipline.union_user_id',
        help='Designated user representing the Bank Labour Union in all Disciplinary Committee meetings.'
    )

    discipline_audit_user_id = fields.Many2one(
        'res.users',
        string='Internal Audit Directorate Director',
        config_parameter='discipline.audit_user_id',
        help='Designated user acting as the Internal Audit Directorate Director.'
    )

    discipline_notice_language = fields.Selection([
        ('amharic', 'Amharic (አማርኛ)'),
        ('english', 'English'),
    ], string='Default Notice Letter Language',
       default='amharic',
       config_parameter='discipline.default_notice_language',
       help='Official default language for disciplinary warning letters and notice memos across the Bank.')

    discipline_bank_stamp = fields.Binary(
        related='company_id.discipline_bank_stamp',
        readonly=False,
        string='Official Circular Bank Stamp',
        help='Official circular seal of Bunna Bank stamped onto all formal warning and decision notices.'
    )

    # Official Email Notification Governance Settings
    enable_discipline_emails = fields.Boolean(
        string='Enable Official Email Notifications',
        config_parameter='discipline.enable_email_notifications',
        default=False,
        help='Master switch to enable dispatch of official disciplinary emails with signed PDF attachments. Keep disabled on test and staging databases.',
    )
    discipline_system_from_email = fields.Char(
        string='Discipline System Sender Email',
        config_parameter='discipline.system_from_email',
        default='Discipline & Employee Relations <discipline@bunnabanksc.com>',
        help='Authorized outbound email address displayed in the "From" field of official notices.',
    )
    discipline_pomd_cc_email = fields.Char(
        string='POMD Official Records CC Email',
        config_parameter='discipline.pomd_cc_email',
        default='pomd@bunnabanksc.com',
        help='Official mailbox of People & Organizational Management Directorate for mandatory 201 personnel file record filing.',
    )
    discipline_legal_cc_email = fields.Char(
        string='Legal Directorate CC Email',
        config_parameter='discipline.legal_cc_email',
        default='legal@bunnabanksc.com',
        help='Official mailbox of Legal Services Directorate for mandatory copy on suspensions and dismissals.',
    )
    discipline_payroll_cc_email = fields.Char(
        string='Payroll & Benefits CC Email',
        config_parameter='discipline.payroll_cc_email',
        default='payroll@bunnabanksc.com',
        help='Official mailbox of Payroll & Benefits Department for salary deduction holds and appeal adjustments.',
    )

    @api.model
    def _resolve_default_offense_id(self, param_key, sub_article_codes, name_keywords=None, staff_cat=None):
        """Helper to resolve configured offense ID or fallback to statutory seed clause."""
        ICP = self.env['ir.config_parameter'].sudo()
        val = ICP.get_param(param_key, default=False)
        Offense = self.env['discipline.offense'].sudo()
        if val:
            try:
                rec_id = int(val)
                rec = Offense.browse(rec_id)
                if rec.exists():
                    return rec.id
            except (ValueError, TypeError):
                pass
        # Priority 1: Match sub_article_code
        if isinstance(sub_article_codes, str):
            sub_article_codes = [sub_article_codes]
        for sub in sub_article_codes:
            domain = [('sub_article_code', '=', sub)]
            if staff_cat:
                domain.append(('staff_category', 'in', [staff_cat, 'all']))
            found = Offense.search(domain, limit=1)
            if found:
                return found.id
        # Priority 2: Fallback keyword match
        if name_keywords:
            if isinstance(name_keywords, str):
                name_keywords = [name_keywords]
            for kw in name_keywords:
                domain = [('name', 'ilike', kw)]
                if staff_cat:
                    domain.append(('staff_category', 'in', [staff_cat, 'all']))
                found = Offense.search(domain, limit=1)
                if found:
                    return found.id
        return False

    @api.model
    def get_values(self):
        res = super().get_values()
        ICP = self.env['ir.config_parameter'].sudo()
        val = ICP.get_param('discipline.system_launch_date', default=False)
        res.update(
            discipline_system_launch_date=fields.Date.from_string(val) if val else False,
            absence_dismissal_cba_offense_id=self._resolve_default_offense_id(
                'discipline.absence_dismissal_cba_offense_id',
                ['33.4.9', '33.4'],
                ['ከሥራ ስለመቅረት', 'ከስምንት ቀናት በላይ', 'ስምንት ቀናት'],
                staff_cat='non_managerial',
            ),
            absence_dismissal_mgr_offense_id=self._resolve_default_offense_id(
                'discipline.absence_dismissal_mgr_offense_id',
                ['10.5.1(a)'],
                ['Absents himself from work for three working days'],
                staff_cat='managerial',
            ),
            absence_prolonged_cba_offense_id=self._resolve_default_offense_id(
                'discipline.absence_prolonged_cba_offense_id',
                ['33.5.3'],
                ['Prolonged', 'ለሶስት የስራ ቀናት'],
                staff_cat='non_managerial',
            ),
            absence_prolonged_mgr_offense_id=self._resolve_default_offense_id(
                'discipline.absence_prolonged_mgr_offense_id',
                ['10.4.2(d)'],
                ['three working days in one month'],
                staff_cat='managerial',
            ),
            absence_minor_cba_offense_id=self._resolve_default_offense_id(
                'discipline.absence_minor_cba_offense_id',
                ['33.6.17'],
                ['እስከ ሁለት ሙሉ የሥራ ቀናት', 'Unexcused Absence from Duty'],
                staff_cat='non_managerial',
            ),
            absence_minor_mgr_offense_id=self._resolve_default_offense_id(
                'discipline.absence_minor_mgr_offense_id',
                ['10.4.1(a)'],
                ['Absence from work without good cause'],
                staff_cat='managerial',
            ),
            absence_monthly_cba_offense_id=self._resolve_default_offense_id(
                'discipline.absence_monthly_cba_offense_id',
                ['33.4.9', '33.6.17'],
                ['በስድስት ወር ውስጥ ከስምንት ቀናት በላይ', 'ከሥራ ስለመቅረት'],
                staff_cat='non_managerial',
            ),
            absence_monthly_mgr_offense_id=self._resolve_default_offense_id(
                'discipline.absence_monthly_mgr_offense_id',
                ['10.4.2(d)'],
                ['three working days in one month'],
                staff_cat='managerial',
            ),
            attendance_late_cba_offense_id=self._resolve_default_offense_id(
                'discipline.attendance_late_cba_offense_id',
                ['33.7.7'],
                ['Lateness', 'ተደጋጋሚ የማርፈድ', '60 ደቂቃ'],
                staff_cat='non_managerial',
            ),
            attendance_late_mgr_offense_id=self._resolve_default_offense_id(
                'discipline.attendance_late_mgr_offense_id',
                ['10.4.1(a)', '10.4.1(f)'],
                ['Absence from work without good cause'],
                staff_cat='managerial',
            ),
            attendance_force_checkout_cba_offense_id=self._resolve_default_offense_id(
                'discipline.attendance_force_checkout_cba_offense_id',
                ['33.6.16'],
                ['ከሥራ ገበታው ላይ የወጣ', 'Force Checkout'],
                staff_cat='non_managerial',
            ),
            attendance_force_checkout_mgr_offense_id=self._resolve_default_offense_id(
                'discipline.attendance_force_checkout_mgr_offense_id',
                ['10.4.1(f)'],
                ['Negligent performance of duties'],
                staff_cat='managerial',
            ),
        )
        return res

    def set_values(self):
        super().set_values()
        ICP = self.env['ir.config_parameter'].sudo()
        if self.discipline_system_launch_date:
            ICP.set_param('discipline.system_launch_date', fields.Date.to_string(self.discipline_system_launch_date))
        else:
            ICP.set_param('discipline.system_launch_date', '')
        if self.discipline_appeal_window_days:
            ICP.set_param('discipline.appeal_window_days', self.discipline_appeal_window_days)
            ICP.set_param('discipline_management.appeal_window_days', self.discipline_appeal_window_days)
            active_cases = self.env['discipline.case'].sudo().search([('state', 'in', ('enforced', 'appealed', 'closed'))])
            if active_cases:
                active_cases._compute_appeal_deadline()
        if self.discipline_sla_target_days:
            ICP.set_param('discipline.sla_target_days', self.discipline_sla_target_days)
            ICP.set_param('discipline_management.sla_target_days', self.discipline_sla_target_days)
        if self.discipline_notice_language:
            ICP.set_param('discipline.default_notice_language', self.discipline_notice_language)
            # Synchronize active open cases with the newly configured bank-wide notice language
            open_cases = self.env['discipline.case'].sudo().search([('state', 'not in', ('enforced', 'closed', 'cancelled'))])
            if open_cases:
                open_cases.write({'notice_language': self.discipline_notice_language})
            open_att_cases = self.env['discipline.attendance.case'].sudo().search([('state', 'not in', ('enforced', 'closed', 'leave_adjusted', 'exonerated'))])
            if open_att_cases:
                open_att_cases.write({'notice_language': self.discipline_notice_language})
        # Automatically synchronize technical group assignments when designated in settings
        if self.discipline_legal_user_id:
            legal_group = self.env.ref('discipline_management.group_discipline_legal', raise_if_not_found=False)
            if legal_group and self.discipline_legal_user_id not in legal_group.user_ids:
                legal_group.sudo().write({'user_ids': [(4, self.discipline_legal_user_id.id)]})

        if self.discipline_audit_user_id:
            audit_group = self.env.ref('discipline_management.group_discipline_auditor', raise_if_not_found=False)
            if audit_group and self.discipline_audit_user_id not in audit_group.user_ids:
                audit_group.sudo().write({'user_ids': [(4, self.discipline_audit_user_id.id)]})

        if self.discipline_secretary_user_id:
            pomd_dir_group = self.env.ref('discipline_management.group_discipline_pomd_director', raise_if_not_found=False)
            if pomd_dir_group and self.discipline_secretary_user_id not in pomd_dir_group.user_ids:
                pomd_dir_group.sudo().write({'user_ids': [(4, self.discipline_secretary_user_id.id)]})

        if self.discipline_cpco_user_id:
            cpco_group = self.env.ref('discipline_management.group_discipline_cpco', raise_if_not_found=False)
            if cpco_group and self.discipline_cpco_user_id not in cpco_group.user_ids:
                cpco_group.sudo().write({'user_ids': [(4, self.discipline_cpco_user_id.id)]})

        # Synchronize attendance nightly scanner cron with settings toggle
        att_cron = self.env.ref('discipline_management.ir_cron_discipline_attendance_nightly_scan', raise_if_not_found=False)
        if att_cron:
            should_be_active = bool(self.enable_attendance_discipline_cases)
            if att_cron.active != should_be_active:
                att_cron.sudo().write({'active': should_be_active})

        # Save statutory attendance offense mappings to ir.config_parameter
        statutory_offense_params = [
            ('discipline.absence_dismissal_cba_offense_id', 'absence_dismissal_cba_offense_id'),
            ('discipline.absence_dismissal_mgr_offense_id', 'absence_dismissal_mgr_offense_id'),
            ('discipline.absence_prolonged_cba_offense_id', 'absence_prolonged_cba_offense_id'),
            ('discipline.absence_prolonged_mgr_offense_id', 'absence_prolonged_mgr_offense_id'),
            ('discipline.absence_minor_cba_offense_id', 'absence_minor_cba_offense_id'),
            ('discipline.absence_minor_mgr_offense_id', 'absence_minor_mgr_offense_id'),
            ('discipline.absence_monthly_cba_offense_id', 'absence_monthly_cba_offense_id'),
            ('discipline.absence_monthly_mgr_offense_id', 'absence_monthly_mgr_offense_id'),
            ('discipline.attendance_late_cba_offense_id', 'attendance_late_cba_offense_id'),
            ('discipline.attendance_late_mgr_offense_id', 'attendance_late_mgr_offense_id'),
            ('discipline.attendance_force_checkout_cba_offense_id', 'attendance_force_checkout_cba_offense_id'),
            ('discipline.attendance_force_checkout_mgr_offense_id', 'attendance_force_checkout_mgr_offense_id'),
        ]
        for param, field_name in statutory_offense_params:
            val = getattr(self, field_name, False)
            ICP.set_param(param, str(val.id) if val else '')




class ResCompany(models.Model):
    _inherit = 'res.company'

    discipline_bank_stamp = fields.Binary(
        string='Official Circular Bank Stamp',
        help='Official circular seal of Bunna Bank stamped onto all formal warning and decision notices.'
    )


class ResUsers(models.Model):
    _inherit = 'res.users'

    discipline_digital_signature = fields.Binary(
        string='Saved Digital Signature',
        copy=False,
        help='Saved digital signature used across disciplinary decisions.'
    )
    discipline_assigned_executive_id = fields.Many2one(
        'res.users',
        string='Assigned Executive Principal',
        help='Legacy executive officer supported by this user. Preferred: automatically tracked via employee Coach.'
    )
    discipline_effective_boss_id = fields.Many2one(
        'res.users',
        string='Effective Executive Boss',
        compute='_compute_discipline_effective_boss',
        store=False,
        help='Effective executive authority supported by this user, resolved from employee Coach, Manager, or explicit assignment.'
    )

    def _compute_discipline_effective_boss(self):
        for user in self:
            boss = False
            emp = user.employee_id
            if emp:
                # Priority 1: Direct Coach's linked user
                if emp.coach_id and emp.coach_id.user_id:
                    boss = emp.coach_id.user_id
                # Priority 2: Direct Manager/Parent's linked user
                elif emp.parent_id and emp.parent_id.user_id:
                    boss = emp.parent_id.user_id
                # Priority 3: Executive Office Secretary (CEO / President)
                elif emp.job_id:
                    job_name = (emp.job_id.name or '').lower()
                    if 'ceo' in job_name or 'president' in job_name:
                        boss = self.env['hr.employee'].sudo().get_ceo_user()
            # Fallback to legacy assigned principal if no coach/manager user found
            if not boss and user.discipline_assigned_executive_id:
                boss = user.discipline_assigned_executive_id
            user.discipline_effective_boss_id = boss

    def get_assigned_secretary_users(self):
        """Find secretaries assigned to this executive user via Coach or Manager hierarchy."""
        self.ensure_one()
        sec_group = self.env.ref('discipline_management.group_discipline_secretary', raise_if_not_found=False)
        if not sec_group:
            return self.env['res.users']
        return sec_group.user_ids.filtered(
            lambda u: (
                (u.employee_id and u.employee_id.coach_id and u.employee_id.coach_id.user_id == self) or
                (u.employee_id and u.employee_id.parent_id and u.employee_id.parent_id.user_id == self) or
                (getattr(u, 'discipline_assigned_executive_id', False) == self)
            )
        )

    def get_effective_digital_signature(self):
        """Retrieve master digital signature from hr.employee or fallback to user profile."""
        self.ensure_one()
        emp = self.employee_id or (self.employee_ids and self.employee_ids[0])
        if emp:
            if 'digital_signature' in emp._fields and emp.digital_signature:
                return emp.digital_signature
            if getattr(emp, 'signature', False):
                return emp.signature
        if getattr(self, 'digital_signature', False):
            return self.digital_signature
        return self.discipline_digital_signature or False

    def save_effective_digital_signature(self, signature_b64):
        """Update master digital signature on hr.employee and mirror to user profile."""
        self.ensure_one()
        if not signature_b64:
            return False
        emp = self.employee_id or (self.employee_ids and self.employee_ids[0])
        if emp:
            vals = {}
            if 'digital_signature' in emp._fields:
                vals['digital_signature'] = signature_b64
            if 'digital_signature_updated_on' in emp._fields:
                vals['digital_signature_updated_on'] = fields.Datetime.now()
            if vals:
                emp.sudo().write(vals)
        # Mirror to discipline_digital_signature for backward compatibility
        try:
            self.sudo().write({'discipline_digital_signature': signature_b64})
        except Exception:
            pass
        return True

    def _register_hook(self):
        super()._register_hook()
        self._auto_grant_discipline_user_baseline()

    @api.model
    def _auto_grant_discipline_user_baseline(self):
        """Ensure base.group_user implies group_discipline_user and backfill existing users."""
        try:
            cr = self.env.cr
            # 1. Ensure base.group_user implies group_discipline_user
            cr.execute("""
                INSERT INTO res_groups_implied_rel (gid, hid)
                SELECT b.res_id, d.res_id
                FROM ir_model_data b, ir_model_data d
                WHERE b.module = 'base' AND b.name = 'group_user'
                  AND d.module = 'discipline_management' AND d.name = 'group_discipline_user'
                ON CONFLICT DO NOTHING;
            """)
            # 2. Backfill User / Employee baseline to all internal bank users
            cr.execute("""
                INSERT INTO res_groups_users_rel (gid, uid)
                SELECT d.res_id, r.uid
                FROM ir_model_data d
                JOIN res_groups_users_rel r ON r.gid = (
                    SELECT res_id FROM ir_model_data WHERE module = 'base' AND name = 'group_user' LIMIT 1
                )
                WHERE d.module = 'discipline_management' AND d.name = 'group_discipline_user'
                  AND NOT EXISTS (
                      SELECT 1 FROM res_groups_users_rel x 
                      WHERE x.gid = d.res_id AND x.uid = r.uid
                  );
            """)
        except Exception:
            pass
