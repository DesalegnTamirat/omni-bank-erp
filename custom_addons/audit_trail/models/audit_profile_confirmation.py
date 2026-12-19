# -*- coding: utf-8 -*-
import logging
from markupsafe import Markup, escape

from odoo import models, fields, api, SUPERUSER_ID, _
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)


class AuditProfileConfirmation(models.Model):
    """
    Tracks Employee Profile Data Validation Confirmations & Discrepancies per cycle.
    """
    _name = 'audit.profile.confirmation'
    _description = 'Employee Profile Data Confirmation'
    _order = 'cycle_number desc, status asc, employee_id asc'
    _rec_name = 'display_name_computed'

    employee_id = fields.Many2one(
        'hr.employee',
        string='Employee',
        required=True,
        ondelete='cascade',
        index=True,
    )
    user_id = fields.Many2one(
        'res.users',
        related='employee_id.user_id',
        string='User',
        store=True,
        readonly=True,
        index=True,
    )
    department_id = fields.Many2one(
        'hr.department',
        related='employee_id.department_id',
        string='Department',
        store=True,
        readonly=True,
    )

    # Snapshot of profile fields reviewed by the employee
    job_title_snapshot = fields.Char(string='Job Position')
    operating_unit_snapshot = fields.Char(string='Operating Unit')
    department_snapshot = fields.Char(string='Department Name')
    salary_snapshot = fields.Char(string='Basic Salary / Wage')
    manager_snapshot = fields.Char(string='Manager')
    work_email_snapshot = fields.Char(string='Work Email')
    work_phone_snapshot = fields.Char(string='Work Phone')
    grade_level_snapshot = fields.Char(string='Grade / Level')

    cycle_number = fields.Integer(
        string='Validation Cycle',
        required=True,
        default=1,
        index=True,
    )
    status = fields.Selection([
        ('pending', 'Pending / Not Confirmed'),
        ('confirmed', 'Confirmed'),
        ('discrepancy', 'Discrepancy Reported'),
    ], string='Confirmation Status', required=True, default='pending', index=True)

    confirmed_date = fields.Datetime(string='Confirmed / Reported On', readonly=True)
    discrepancy_field_ids = fields.Many2many(
        'ir.model.fields',
        'audit_profile_confirmation_discrepancy_field_rel',
        'confirmation_id',
        'field_id',
        string='Incorrect Profile Fields',
        domain="[('model_id.model', '=', 'hr.employee'), ('ttype', 'not in', ('one2many', 'many2many', 'binary'))]",
    )
    discrepancy_field_labels = fields.Char(string='Reported Incorrect Fields', readonly=True)
    discrepancy_notes = fields.Text(string='Discrepancy Notes')
    discrepancy_resolved = fields.Boolean(string='Discrepancy Resolved', default=False)
    is_post_update = fields.Boolean(string='Post-Update Re-Confirmation', default=False)
    resolved_date = fields.Datetime(string='Resolved On', readonly=True)
    resolved_by = fields.Many2one('res.users', string='Resolved By', ondelete='set null', readonly=True)
    resolution_notes = fields.Text(string='Resolution Notes')
    last_notified_date = fields.Datetime(string='Last Chat Reminder', readonly=True)
    notification_count = fields.Integer(string='Chat Reminders Sent', default=0, readonly=True)
    profile_fields_snapshot = fields.Text(string='Validated Fields Snapshot', readonly=True)

    display_name_computed = fields.Char(
        string='Display Name',
        compute='_compute_display_name_computed',
    )

    _employee_cycle_uniq = models.Constraint(
        'unique (employee_id, cycle_number)',
        'Only one confirmation record can exist per employee and validation cycle.',
    )

    @api.depends('employee_id', 'cycle_number', 'status')
    def _compute_display_name_computed(self):
        for rec in self:
            emp_name = rec.employee_id.name if rec.employee_id else 'Employee'
            rec.display_name_computed = f"{emp_name} (Cycle #{rec.cycle_number})"

    @api.model
    def _get_current_cycle(self):
        raw = self.env['ir.config_parameter'].sudo().get_param('audit.profile_validation_cycle', '1')
        try:
            cycle = int(raw)
        except (TypeError, ValueError):
            cycle = 1
        return max(cycle, 1)

    @api.model
    def _extract_salary_display(self, employee):
        """Inspect hr.employee / hr.version / hr.contract / grade fields safely for current wage."""
        wage = 0.0
        currency = (
            employee.company_id.currency_id
            if employee.company_id and employee.company_id.currency_id
            else self.env.company.currency_id
        )
        curr_label = currency.name if currency else 'ETB'

        # 1. Custom Bunna helper if available on hr.employee
        if hasattr(employee, 'get_experience_letter_salary_info'):
            try:
                info = employee.get_experience_letter_salary_info()
                if info and info.get('amount'):
                    wage = float(info['amount'])
            except Exception:
                pass

        # 2. Odoo 19 hr.version (current_version_id or latest active version)
        if not wage and 'hr.version' in self.env:
            try:
                ver = getattr(employee, 'current_version_id', False)
                if not ver:
                    ver = self.env['hr.version'].sudo().search([
                        ('employee_id', '=', employee.id),
                        ('active', '=', True),
                    ], order='id desc', limit=1)
                if ver:
                    wage = float(getattr(ver, 'wage', 0.0) or getattr(ver, 'base_salary', 0.0) or getattr(ver, 'salary', 0.0) or 0.0)
            except Exception:
                pass

        # 3. Legacy contract_id if present
        if not wage and hasattr(employee, 'contract_id') and employee.contract_id:
            try:
                wage = float(getattr(employee.contract_id, 'wage', 0.0) or 0.0)
            except Exception:
                pass

        if wage > 0:
            return f"{wage:,.2f} {curr_label}"
        return _('Not Configured')

    @api.model
    def _format_employee_field_value(self, employee, fname):
        field = employee._fields.get(fname)
        if not field:
            return ''
        val = employee[fname]
        if field.type == 'many2one':
            return val.display_name if val else _('Not Assigned')
        if field.type == 'selection':
            try:
                sel = dict(field._description_selection(self.env))
                return sel.get(val, val) if val else _('Not Assigned')
            except Exception:
                return str(val) if val else _('Not Assigned')
        if field.type == 'boolean':
            return _('Yes') if val else _('No')
        if field.type in ('date', 'datetime'):
            return str(val) if val else _('Not Set')
        return str(val) if val not in (False, None, '') else _('Not Set')

    @api.model
    def is_post_update_visit(self, employee, confirmation=None):
        """Return True if employee is returning after a resolved discrepancy or prior validation."""
        if confirmation and (confirmation.is_post_update or confirmation.discrepancy_resolved):
            return True
        domain = [
            ('employee_id', '=', employee.id),
            '|',
            ('is_post_update', '=', True),
            '|',
            ('discrepancy_resolved', '=', True),
            ('status', 'in', ('confirmed', 'discrepancy')),
        ]
        if confirmation:
            domain = [('id', '!=', confirmation.id)] + domain
        return bool(self.sudo().search_count(domain))

    @api.model
    def get_employee_profile_data(self, employee, confirmation=None):
        """Return structured dict of current hr.employee values inspected from environment and Settings."""
        employee = employee.sudo()
        # Job position: hr_employee_custom uses job_position (hr.job) in addition to job_id / job_title
        job_name = ''
        if 'job_position' in employee._fields and employee.job_position:
            job_name = employee.job_position.display_name
        elif employee.job_id:
            job_name = employee.job_id.display_name
        elif getattr(employee, 'job_title', False):
            job_name = employee.job_title

        # Operating Unit (custom) & Department
        ou_name = ''
        if 'default_operating_unit_id' in employee._fields and employee.default_operating_unit_id:
            ou_name = employee.default_operating_unit_id.display_name
        dept_name = employee.department_id.display_name if employee.department_id else ''

        # Grade & Level (custom)
        grade_parts = []
        if 'grade_id' in employee._fields and employee.grade_id:
            grade_parts.append(employee.grade_id.display_name)
        elif 'job_grade' in employee._fields and employee.job_grade:
            grade_parts.append(employee.job_grade.display_name)
        if 'level_id' in employee._fields and employee.level_id:
            grade_parts.append(employee.level_id.display_name)
        grade_level = ' / '.join(p for p in grade_parts if p) if grade_parts else _('Not Assigned')

        manager_name = ''
        if employee.parent_id:
            manager_name = employee.parent_id.name
        elif employee.coach_id:
            manager_name = employee.coach_id.name

        work_email = employee.work_email or (employee.user_id.email if employee.user_id else '') or ''
        work_phone = (
            employee.work_phone
            or getattr(employee, 'mobile_phone', False)
            or getattr(employee, 'phone_num', False)
            or ''
        )
        emp_code = (
            employee.identification_id
            or employee.barcode
            or getattr(employee, 'employee_identification', False)
            or str(employee.id)
        )
        salary_display = self._extract_salary_display(employee)

        config = self.env['audit.config'].sudo().get_config()
        dynamic_fields = []
        for mf in config.audit_profile_field_ids:
            if mf.name in employee._fields:
                dynamic_fields.append({
                    'field_id': mf.id,
                    'name': mf.name,
                    'label': mf.field_description or mf.name,
                    'value': self._format_employee_field_value(employee, mf.name),
                })
        if config.audit_profile_show_salary:
            dynamic_fields.append({
                'field_id': False,
                'name': 'salary',
                'label': _('Basic Salary / Wage'),
                'value': salary_display,
            })

        already_confirmed = bool(confirmation and confirmation.status == 'confirmed')
        is_second_visit = False if already_confirmed else self.is_post_update_visit(employee, confirmation=confirmation)
        if already_confirmed:
            conf_title = _('My Profile Data Confirmation')
            conf_intro = ''
        elif is_second_visit:
            conf_title = config.audit_profile_revalidation_title or _('Profile Updated — Please Re-Confirm Your Information')
            conf_intro = config.audit_profile_revalidation_intro or ''
        else:
            conf_title = config.audit_profile_confirmation_title or _('Employee Profile Data Validation')
            conf_intro = config.audit_profile_confirmation_intro or ''

        return {
            'employee_id': employee.id,
            'employee_name': employee.name or '',
            'employee_code': emp_code,
            'job_position': job_name or _('Not Assigned'),
            'operating_unit': ou_name or _('Not Assigned'),
            'department': dept_name or _('Not Assigned'),
            'grade_level': grade_level,
            'salary': salary_display,
            'manager': manager_name or _('Not Assigned'),
            'work_email': work_email or _('Not Set'),
            'work_phone': work_phone or _('Not Set'),
            'is_second_visit': is_second_visit,
            'confirmation_title': conf_title,
            'confirmation_intro': conf_intro,
            'dynamic_fields': dynamic_fields,
        }

    @api.model
    def get_dashboard_compliance_kpis(self):
        """Return Active Employee expected vs Privacy Accepted & Profile Confirmed KPIs."""
        Emp = self.env['hr.employee'].sudo()
        expected_employees = Emp.search_count([('active', '=', True)])

        icp = self.env['ir.config_parameter'].sudo()
        current_ver = (icp.get_param('audit.privacy_policy_version', '1.0') or '1.0').strip()
        privacy_accepted_employees = Emp.search_count([
            ('active', '=', True),
            ('user_id', '!=', False),
            ('user_id.privacy_policy_accepted', '=', True),
            ('user_id.privacy_policy_version', '=', current_ver),
        ])
        privacy_pending_employees = max(expected_employees - privacy_accepted_employees, 0)
        privacy_pct = round((privacy_accepted_employees / expected_employees) * 100.0, 1) if expected_employees else 0.0

        cycle = self._get_current_cycle()
        confirmed_employees = self.sudo().search_count([
            ('cycle_number', '=', cycle),
            ('status', '=', 'confirmed'),
            ('employee_id.active', '=', True),
        ])
        discrepancy_employees = self.sudo().search_count([
            ('cycle_number', '=', cycle),
            ('status', '=', 'discrepancy'),
            ('employee_id.active', '=', True),
        ])
        profile_pending_employees = max(expected_employees - confirmed_employees - discrepancy_employees, 0)
        profile_confirmed_pct = round((confirmed_employees / expected_employees) * 100.0, 1) if expected_employees else 0.0

        return {
            'expected_employees': expected_employees,
            'privacy_policy_version': current_ver,
            'privacy_accepted_employees': privacy_accepted_employees,
            'privacy_pending_employees': privacy_pending_employees,
            'privacy_pct': privacy_pct,
            'current_cycle': cycle,
            'profile_confirmed_employees': confirmed_employees,
            'profile_discrepancy_employees': discrepancy_employees,
            'profile_pending_employees': profile_pending_employees,
            'profile_confirmed_pct': profile_confirmed_pct,
        }

    @api.model
    def get_or_create_for_employee(self, employee, cycle=None):
        cycle = cycle or self._get_current_cycle()
        rec = self.sudo().search([
            ('employee_id', '=', employee.id),
            ('cycle_number', '=', cycle),
        ], limit=1)
        data = self.get_employee_profile_data(employee)
        snap_vals = {
            'job_title_snapshot': data['job_position'],
            'operating_unit_snapshot': data['operating_unit'],
            'department_snapshot': data['department'],
            'salary_snapshot': data['salary'],
            'manager_snapshot': data['manager'],
            'work_email_snapshot': data['work_email'],
            'work_phone_snapshot': data['work_phone'],
            'grade_level_snapshot': data['grade_level'],
        }
        if not rec:
            rec = self.sudo().create({
                'employee_id': employee.id,
                'cycle_number': cycle,
                'status': 'pending',
                **snap_vals,
            })
        elif rec.status == 'pending':
            rec.sudo().write(snap_vals)
        return rec

    @api.model
    def sync_all_employees(self, cycle=None):
        cycle = cycle or self._get_current_cycle()
        employees = self.env['hr.employee'].sudo().search([('active', '=', True)])
        existing_emp_ids = set(self.sudo().search([
            ('cycle_number', '=', cycle),
        ]).mapped('employee_id.id'))

        to_create = []
        for emp in employees:
            if emp.id in existing_emp_ids:
                continue
            data = self.get_employee_profile_data(emp)
            to_create.append({
                'employee_id': emp.id,
                'cycle_number': cycle,
                'status': 'pending',
                'job_title_snapshot': data['job_position'],
                'operating_unit_snapshot': data['operating_unit'],
                'department_snapshot': data['department'],
                'salary_snapshot': data['salary'],
                'manager_snapshot': data['manager'],
                'work_email_snapshot': data['work_email'],
                'work_phone_snapshot': data['work_phone'],
                'grade_level_snapshot': data['grade_level'],
            })
        if to_create:
            self.sudo().create(to_create)
        return len(employees)

    def _send_discuss_dm(self, partner, body_html):
        """Send a direct Odoo Chat message via discuss.channel."""
        if not partner:
            return False
        Channel = self.env['discuss.channel'].with_user(SUPERUSER_ID).sudo()
        channel = Channel
        try:
            if hasattr(Channel, '_get_or_create_chat'):
                channel = Channel._get_or_create_chat(partners_to=[partner.id], pin=True)
            elif hasattr(Channel, 'channel_get'):
                info = Channel.channel_get([partner.id])
                if info and info.get('id'):
                    channel = Channel.browse(info['id'])
            if channel:
                channel.with_user(SUPERUSER_ID).sudo().message_post(
                    body=Markup(body_html),
                    message_type='comment',
                    subtype_xmlid='mail.mt_comment',
                )
                return True
        except Exception as exc:
            _logger.warning('audit_trail: Failed to send Discuss chat DM to partner %s: %s', partner.id, exc)
        return False

    def _notify_hr_audit_discrepancy(self):
        """
        Send direct Odoo Chat alert to configured Discrepancy Escalation Recipients
        (or Audit & HR Managers if none configured), and log the escalation event.
        """
        self.ensure_one()
        config = self.env['audit.config'].sudo().get_config()
        target_users = self.env['res.users'].sudo()

        if config.audit_discrepancy_recipient_ids:
            target_users = config.audit_discrepancy_recipient_ids.mapped('user_id')
        else:
            for xmlid in ('audit_trail.group_audit_manager', 'hr.group_hr_manager'):
                grp = self.env.ref(xmlid, raise_if_not_found=False)
                if grp:
                    target_users |= grp.user_ids

        target_partners = target_users.filtered(
            lambda u: u.active and not u.share and u.partner_id and u.id != self.user_id.id
        ).mapped('partner_id')

        emp_name = escape(self.employee_id.name)
        emp_code = escape(
            self.employee_id.identification_id
            or self.employee_id.barcode
            or str(self.employee_id.id)
        )
        dept_name = escape(self.department_snapshot or '')
        ou_name = escape(self.operating_unit_snapshot or '')
        job_name = escape(self.job_title_snapshot or '')
        notes = escape(self.discrepancy_notes or '')
        fields_summary = escape(
            self.discrepancy_field_labels
            or ', '.join(mf.field_description or mf.name for mf in self.discrepancy_field_ids)
        )
        fields_li = (
            f"<li><b>Incorrect Fields Selected:</b> {fields_summary}</li>"
            if fields_summary else ""
        )
        record_url = f"/web#id={self.id}&model=audit.profile.confirmation&view_type=form"

        body_html = (
            f"<p><strong>Profile Data Discrepancy Reported (Ref #{self.id})</strong></p>"
            f"<ul>"
            f"<li><b>Employee:</b> {emp_name} (ID: {emp_code})</li>"
            f"<li><b>Job Position:</b> {job_name}</li>"
            f"<li><b>Operating Unit / Department:</b> {ou_name} / {dept_name}</li>"
            f"<li><b>Validation Cycle:</b> #{self.cycle_number}</li>"
            f"{fields_li}"
            f"<li><b>Reported Issue Notes:</b> {notes}</li>"
            f"</ul>"
            f"<p><a href=\"{record_url}\" data-oe-model=\"audit.profile.confirmation\" data-oe-id=\"{self.id}\">"
            f"Please click here to open Profile Confirmation Record #{self.id}</a></p>"
        )
        sent = 0
        notified_names = []
        for partner in target_partners:
            if self._send_discuss_dm(partner, body_html):
                sent += 1
                notified_names.append(partner.name)

        ir_model = self.env['ir.model'].sudo().search([('model', '=', 'audit.profile.confirmation')], limit=1)
        self.env['audit.log'].sudo_create_log([{
            'event_type': 'profile_discrepancy',
            'module': 'audit_trail',
            'model_id': ir_model.id if ir_model else False,
            'model_name': 'audit.profile.confirmation',
            'model_description': 'Employee Profile Confirmation',
            'res_id': self.id,
            'res_name': f"{self.employee_id.name} (Cycle #{self.cycle_number})",
            'operation': 'write',
            'field_name': 'discrepancy_notes',
            'field_description': 'Discrepancy Escalation Notification',
            'field_type': 'text',
            'old_value': f'Reported discrepancy #{self.id}',
            'new_value': (
                f"Chat escalation sent to {sent} recipient(s): {', '.join(notified_names)}"
                if notified_names else 'No active recipients notified'
            ),
            'user_id': self.env.user.id if self.env.user else False,
            'user_name': self.env.user.name if self.env.user else 'System',
            'user_login': self.env.user.login if self.env.user else '',
            'employee_id': self.employee_id.id,
            'employee_name': self.employee_id.name,
        }])
        return sent

    def _resolve_discrepancy_fields(self, discrepancy_field_ids=None, discrepancy_field_names=None):
        """Resolve selected ir.model.fields IDs and human-readable field labels (including Salary)."""
        Field = self.env['ir.model.fields'].sudo()
        resolved_ids = []
        for raw_id in (discrepancy_field_ids or []):
            try:
                fid = int(raw_id)
            except (TypeError, ValueError):
                continue
            if fid > 0 and fid not in resolved_ids:
                resolved_ids.append(fid)

        valid_fields = Field.browse(resolved_ids).filtered(
            lambda f: f.exists() and f.model_id.model == 'hr.employee'
        )
        labels = [f.field_description or f.name for f in valid_fields]
        valid_ids = list(valid_fields.ids)

        extra_names = [str(n).strip() for n in (discrepancy_field_names or []) if str(n).strip()]
        if extra_names:
            remaining_names = []
            for fname in extra_names:
                if fname == 'salary':
                    salary_lbl = str(_('Basic Salary / Wage'))
                    if salary_lbl not in labels:
                        labels.append(salary_lbl)
                else:
                    remaining_names.append(fname)
            if remaining_names:
                matched = Field.search([
                    ('model_id.model', '=', 'hr.employee'),
                    ('name', 'in', remaining_names),
                ])
                for mf in matched:
                    if mf.id not in valid_ids:
                        valid_ids.append(mf.id)
                    lbl = mf.field_description or mf.name
                    if lbl not in labels:
                        labels.append(lbl)

        return valid_ids, labels

    def submit_confirmation(
        self,
        confirmed=True,
        discrepancy_notes='',
        ip_address='',
        discrepancy_field_ids=None,
        discrepancy_field_names=None,
    ):
        self.ensure_one()
        if self.status == 'confirmed':
            return True
        now = fields.Datetime.now()
        data = self.get_employee_profile_data(self.employee_id)
        new_status = 'confirmed' if confirmed else 'discrepancy'
        old_status = self.status

        if confirmed:
            valid_field_ids, field_labels = [], []
        else:
            valid_field_ids, field_labels = self._resolve_discrepancy_fields(
                discrepancy_field_ids=discrepancy_field_ids,
                discrepancy_field_names=discrepancy_field_names,
            )
        fields_label_str = ', '.join(field_labels)
        clean_notes = '' if confirmed else (discrepancy_notes or '').strip()

        snap_lines = '\n'.join(f"{f['label']}: {f['value']}" for f in data.get('dynamic_fields', []))
        self.sudo().write({
            'status': new_status,
            'confirmed_date': now,
            'discrepancy_field_ids': [(5, 0, 0)] if confirmed else [(6, 0, valid_field_ids)],
            'discrepancy_field_labels': '' if confirmed else fields_label_str,
            'discrepancy_notes': clean_notes,
            'discrepancy_resolved': True if confirmed else False,
            'job_title_snapshot': data['job_position'],
            'operating_unit_snapshot': data['operating_unit'],
            'department_snapshot': data['department'],
            'salary_snapshot': data['salary'],
            'manager_snapshot': data['manager'],
            'work_email_snapshot': data['work_email'],
            'work_phone_snapshot': data['work_phone'],
            'grade_level_snapshot': data['grade_level'],
            'profile_fields_snapshot': snap_lines,
        })

        user = self.employee_id.user_id or self.env.user
        ir_model = self.env['ir.model'].sudo().search([('model', '=', 'audit.profile.confirmation')], limit=1)
        if confirmed:
            log_new_val = f"Confirmed (Cycle #{self.cycle_number})"
        elif fields_label_str:
            log_new_val = f"Discrepancy Reported [{fields_label_str}]: {clean_notes}"
        else:
            log_new_val = f"Discrepancy Reported: {clean_notes}"

        self.env['audit.log'].sudo_create_log([{
            'event_type': 'profile_confirmation' if confirmed else 'profile_discrepancy',
            'module': 'audit_trail',
            'model_id': ir_model.id if ir_model else False,
            'model_name': 'audit.profile.confirmation',
            'model_description': 'Employee Profile Confirmation',
            'res_id': self.id,
            'res_name': f"{self.employee_id.name} (Cycle #{self.cycle_number})",
            'operation': 'confirm' if confirmed else 'discrepancy',
            'field_name': 'status',
            'field_description': 'Profile Validation Status',
            'field_type': 'selection',
            'old_value': old_status,
            'new_value': log_new_val,
            'user_id': user.id if user else False,
            'user_name': user.name if user else self.employee_id.name,
            'user_login': user.login if user else '',
            'employee_id': self.employee_id.id,
            'employee_name': self.employee_id.name,
            'ip_address': ip_address or '',
        }])

        if not confirmed:
            self._notify_hr_audit_discrepancy()
        return True

    def _build_chat_reminder_html(self):
        self.ensure_one()
        emp_name = escape(self.employee_id.name)
        if self.status == 'discrepancy':
            detail = (
                f"<p>Reminder: Your HR profile data validation for "
                f"<strong>Validation Cycle #{self.cycle_number}</strong> has a reported issue "
                f"and confirmation is not yet completed.</p>"
            )
        else:
            detail = (
                f"<p>Reminder: Please review and confirm your HR profile details for "
                f"<strong>Validation Cycle #{self.cycle_number}</strong>.</p>"
            )
        return (
            f"<p>Hello <strong>{emp_name}</strong>,</p>"
            f"{detail}"
            f"<p><a href=\"/audit/profile_confirmation\">Please click here to open and confirm your profile</a></p>"
        )

    def action_send_chat_reminder(self):
        """Quick button on Status list/form to nudge pending or discrepancy-reported employees via Odoo Chat."""
        sent = 0
        now = fields.Datetime.now()
        for rec in self:
            if rec.status not in ('pending', 'discrepancy'):
                continue
            user = rec.employee_id.user_id
            if not user or not user.partner_id:
                continue
            body_html = rec._build_chat_reminder_html()
            if rec._send_discuss_dm(user.partner_id, body_html):
                rec.sudo().write({
                    'last_notified_date': now,
                    'notification_count': (rec.notification_count or 0) + 1,
                })
                sent += 1
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Chat Reminders Sent'),
                'message': (
                    _('Sent %s direct Odoo Chat reminder(s) (confirmed employees skipped).') % sent
                    if sent else
                    _('No chat reminders sent. Notifications are only sent for Pending or Discrepancy Reported records.')
                ),
                'type': 'success' if sent else 'warning',
                'sticky': False,
            },
        }

    def action_mark_discrepancy_resolved(self):
        for rec in self:
            rec.sudo().write({
                'discrepancy_resolved': True,
                'resolved_date': fields.Datetime.now(),
                'resolved_by': self.env.user.id,
            })
        return True

    def action_resolve_and_notify_employee(self):
        """
        Mark discrepancy resolved, reset confirmation status to pending re-confirmation
        (post-update state), log resolution in Audit Log, and send direct Odoo Chat message
        inviting the employee to confirm on the confirmation page.
        """
        now = fields.Datetime.now()
        ir_model = self.env['ir.model'].sudo().search([('model', '=', 'audit.profile.confirmation')], limit=1)
        resolved_count = 0
        notified_count = 0

        for rec in self:
            if rec.status != 'discrepancy':
                continue
            old_status = rec.status
            data = rec.get_employee_profile_data(rec.employee_id, confirmation=rec)
            rec.sudo().write({
                'status': 'pending',
                'discrepancy_resolved': True,
                'is_post_update': True,
                'resolved_date': now,
                'resolved_by': self.env.user.id,
                'job_title_snapshot': data['job_position'],
                'operating_unit_snapshot': data['operating_unit'],
                'department_snapshot': data['department'],
                'salary_snapshot': data['salary'],
                'manager_snapshot': data['manager'],
                'work_email_snapshot': data['work_email'],
                'work_phone_snapshot': data['work_phone'],
                'grade_level_snapshot': data['grade_level'],
            })
            resolved_count += 1

            chat_sent = False
            user = rec.employee_id.user_id
            if user and user.active and user.partner_id:
                emp_name = escape(rec.employee_id.name)
                body_html = (
                    f"<p>Hello <strong>{emp_name}</strong>,</p>"
                    f"<p>Your HR profile discrepancy for <strong>Cycle #{rec.cycle_number}</strong> "
                    f"has been reviewed and your employee data has been updated.</p>"
                    f"<p><a href=\"/audit/profile_confirmation\">Please click here to review and confirm your updated profile</a></p>"
                )
                chat_sent = rec._send_discuss_dm(user.partner_id, body_html)
                if chat_sent:
                    rec.sudo().write({
                        'last_notified_date': now,
                        'notification_count': (rec.notification_count or 0) + 1,
                    })
                    notified_count += 1

            self.env['audit.log'].sudo_create_log([{
                'event_type': 'profile_confirmation',
                'module': 'audit_trail',
                'model_id': ir_model.id if ir_model else False,
                'model_name': 'audit.profile.confirmation',
                'model_description': 'Employee Profile Confirmation',
                'res_id': rec.id,
                'res_name': f"{rec.employee_id.name} (Cycle #{rec.cycle_number})",
                'operation': 'write',
                'field_name': 'status',
                'field_description': 'Discrepancy Resolved & Employee Notified',
                'field_type': 'selection',
                'old_value': old_status,
                'new_value': (
                    f"Discrepancy resolved by {self.env.user.name}; reset to pending re-confirmation"
                    + (" and direct Chat sent to employee." if chat_sent else " (employee has no active Chat user).")
                ),
                'user_id': self.env.user.id,
                'user_name': self.env.user.name,
                'user_login': self.env.user.login,
                'employee_id': rec.employee_id.id,
                'employee_name': rec.employee_id.name,
            }])

        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Discrepancy Resolved & Employee Notified'),
                'message': _('Resolved %s record(s) and sent %s direct Odoo Chat notification(s).') % (
                    resolved_count, notified_count
                ),
                'type': 'success' if resolved_count else 'info',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    @api.model
    def action_sync_employee_statuses(self, *args, **kwargs):
        count = self.sync_all_employees()
        return {
            'type': 'ir.actions.client',
            'tag': 'display_notification',
            'params': {
                'title': _('Employees Synchronized'),
                'message': _('Profile confirmation status synced for %s active employee(s).') % count,
                'type': 'success',
                'sticky': False,
                'next': {'type': 'ir.actions.client', 'tag': 'soft_reload'},
            },
        }

    @api.model
    def _push_pending_chat_notifications_core(self, employee_ids=None):
        icp = self.env['ir.config_parameter'].sudo()
        push_enabled_raw = icp.get_param('audit.profile_chat_push_enabled', 'True')
        push_enabled = str(push_enabled_raw).strip().lower() not in ('false', '0', 'off', 'no', '')
        if not push_enabled:
            return {
                'records_processed': 0,
                'summary': _('Skipped: Profile validation chat push notifications are disabled in Settings.'),
            }

        cycle = self._get_current_cycle()
        if not employee_ids:
            self.sync_all_employees(cycle=cycle)
        confirmed_emp_ids = set(self.sudo().search([
            ('cycle_number', '=', cycle),
            ('status', '=', 'confirmed'),
        ]).mapped('employee_id.id'))
        domain = [
            ('cycle_number', '=', cycle),
            ('status', 'in', ('pending', 'discrepancy')),
            ('employee_id.user_id.active', '=', True),
            ('employee_id.user_id.share', '=', False),
        ]
        if employee_ids:
            domain.append(('employee_id', 'in', list(employee_ids)))
        pending = self.sudo().search(domain)
        sent = 0
        seen_emp_ids = set()
        now = fields.Datetime.now()
        for rec in pending:
            if rec.employee_id.id in confirmed_emp_ids or rec.employee_id.id in seen_emp_ids:
                continue
            user = rec.employee_id.user_id
            if not user or not user.active or not user.partner_id or not user.has_group('base.group_user'):
                continue
            body_html = rec._build_chat_reminder_html()
            if rec._send_discuss_dm(user.partner_id, body_html):
                seen_emp_ids.add(rec.employee_id.id)
                rec.sudo().write({
                    'last_notified_date': now,
                    'notification_count': (rec.notification_count or 0) + 1,
                })
                sent += 1

        return {
            'records_processed': sent,
            'summary': _('Sent %s profile validation chat reminder(s) for Cycle #%s.') % (sent, cycle),
        }

    @api.model
    def push_pending_chat_notifications(self, trigger_type=None, employee_ids=None):
        cron_rec = self.env.ref('audit_trail.ir_cron_audit_profile_chat_reminder', raise_if_not_found=False)
        return self.env['audit.cron.history'].execute_tracked_job(
            job_name=cron_rec.name if cron_rec else 'Push Employee Profile Validation Chat Reminders',
            callback=lambda: self._push_pending_chat_notifications_core(employee_ids=employee_ids),
            cron_id=cron_rec.id if cron_rec else False,
            trigger_type=trigger_type,
            user_id=self.env.user.id if self.env.user else False,
        )

    @api.model
    def _cron_push_pending_chat_notifications(self):
        return self.push_pending_chat_notifications()

    @api.model
    def reset_confirmation_cycle(self):
        icp = self.env['ir.config_parameter'].sudo()
        old_cycle = self._get_current_cycle()
        new_cycle = old_cycle + 1
        icp.set_param('audit.profile_validation_cycle', str(new_cycle))
        emp_count = self.sync_all_employees(cycle=new_cycle)

        self.env['audit.log'].sudo_create_log([{
            'event_type': 'profile_confirmation',
            'module': 'audit_trail',
            'model_name': 'audit.profile.confirmation',
            'model_description': 'Employee Profile Validation Cycle',
            'res_id': 0,
            'res_name': f'Cycle #{new_cycle}',
            'operation': 'write',
            'field_name': 'cycle_number',
            'field_description': 'Validation Cycle',
            'old_value': f'Cycle #{old_cycle}',
            'new_value': f'Cycle #{new_cycle} ({emp_count} employees queued)',
            'user_id': self.env.user.id,
            'user_name': self.env.user.name,
            'user_login': self.env.user.login,
        }])
        return {'cycle': new_cycle, 'employee_count': emp_count}

    @api.model
    def action_open_my_profile_confirmation(self):
        employee = self.env['hr.employee'].sudo().search([
            ('user_id', '=', self.env.user.id),
            ('active', '=', True),
        ], limit=1)
        if not employee:
            raise UserError(_('Your user account is not linked to an active Employee record.'))
        return {
            'type': 'ir.actions.act_url',
            'url': '/audit/profile_confirmation',
            'target': 'self',
        }
