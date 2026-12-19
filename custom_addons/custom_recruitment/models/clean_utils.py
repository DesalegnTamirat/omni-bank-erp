# -*- coding: utf-8 -*-
import re
import ast
import json
from datetime import date, timedelta
from odoo import fields, _
from markupsafe import escape


def get_sender_signoff_html(env, sender_user=None, default_ou=None):
    """
    Returns an HTML sign-off snippet containing the sender employee's name
    and their default operating unit (directorate / branch / department).
    Falls back gracefully to user name or 'People Operation Management Directorate'.
    """
    if not sender_user:
        sender_user = env.user
    elif isinstance(sender_user, int):
        sender_user = env['res.users'].browse(sender_user)
    sender_user = sender_user.sudo()

    sender_emp = getattr(sender_user, 'employee_id', False) or env['hr.employee'].sudo().search([('user_id', '=', sender_user.id)], limit=1)
    sender_name = (sender_emp.name if sender_emp else sender_user.name) or 'People Operation Management Directorate'
    sender_ou = (
        (sender_emp.default_operating_unit_id.name if sender_emp and sender_emp.default_operating_unit_id else False)
        or (sender_user.default_operating_unit_id.name if getattr(sender_user, 'default_operating_unit_id', False) else False)
        or default_ou
        or 'People Operation Management Directorate'
    )
    safe_sender_name = escape(sender_name)
    safe_sender_ou = escape(sender_ou)
    signoff = f"<b>{safe_sender_name}</b>"
    if safe_sender_ou and safe_sender_ou != safe_sender_name:
        signoff += f"<br/><b>{safe_sender_ou}</b>"
    return signoff


def get_sender_signoff_text(env, sender_user=None, default_ou=None):
    """
    Plaintext version of sender sign-off (name + default operating unit).
    """
    if not sender_user:
        sender_user = env.user
    elif isinstance(sender_user, int):
        sender_user = env['res.users'].browse(sender_user)
    sender_user = sender_user.sudo()

    sender_emp = getattr(sender_user, 'employee_id', False) or env['hr.employee'].sudo().search([('user_id', '=', sender_user.id)], limit=1)
    sender_name = (sender_emp.name if sender_emp else sender_user.name) or 'People Operation Management Directorate'
    sender_ou = (
        (sender_emp.default_operating_unit_id.name if sender_emp and sender_emp.default_operating_unit_id else False)
        or (sender_user.default_operating_unit_id.name if getattr(sender_user, 'default_operating_unit_id', False) else False)
        or default_ou
        or 'People Operation Management Directorate'
    )
    if sender_ou and sender_ou != sender_name:
        return f"{sender_name}\n{sender_ou}"
    return sender_name


def clean_job_position_name(val):
    """
    Cleans raw translated JSON or dictionary representations of job positions
    such as "{'en_US': 'Branch Sales and Service Supervisor-I'}" into pure text
    "Branch Sales and Service Supervisor-I".
    """
    if not val:
        return ""
    if hasattr(val, '_name'):
        if not val.exists() or len(val) == 0:
            return ""
        rec = val[0]
        name_val = rec.display_name if hasattr(rec, 'display_name') else (rec.name if hasattr(rec, 'name') else "")
        if name_val and not hasattr(name_val, '_name'):
            return clean_job_position_name(name_val)
        return ""
    if hasattr(val, 'display_name') and val.display_name and val.display_name != val:
        return clean_job_position_name(val.display_name)
    if hasattr(val, 'name') and val.name and val.name != val:
        return clean_job_position_name(val.name)
    if isinstance(val, dict):
        return str(val.get('en_US') or next(iter(val.values()), '')).strip()
    if isinstance(val, str):
        val_str = val.strip()
        if ('en_US' in val_str or val_str.startswith('{')) and (':' in val_str):
            m = re.search(r"['\"]en_US['\"]\s*:\s*['\"](.*?)['\"](?:\s*\}|$)", val_str)
            if m:
                return m.group(1).strip()
            try:
                parsed = ast.literal_eval(val_str) if val_str.startswith("{'") else json.loads(val_str)
                if isinstance(parsed, dict):
                    return str(parsed.get('en_US') or next(iter(parsed.values()), val_str)).strip()
            except Exception:
                pass
        return val_str
    return str(val).strip()


def get_employee_rejection_cooling_status(env, employee):
    """
    Checks whether an employee is currently within the mandatory cooling-off / waiting period
    (default: 12 months / 1 year) due to:
      1. Rejecting or declining an internal promotion or lateral transfer offer.
      2. Refusing an approved transfer request or having a transfer request rejected/declined.

    Returns:
        (is_ineligible: bool, ineligible_until: date or False, reason: str)
    """
    if not employee:
        return False, False, ""

    if isinstance(employee, int):
        employee = env['hr.employee'].sudo().browse(employee)

    if not employee or not employee.exists():
        return False, False, ""

    ICPSudo = env['ir.config_parameter'].sudo()
    cooling_enabled = ICPSudo.get_param('custom_recruitment.rejection_cooling_enabled', 'True') == 'True'
    if not cooling_enabled:
        return False, False, ""

    try:
        penalty_months = int(ICPSudo.get_param('custom_recruitment.rejection_cooling_months',
                             ICPSudo.get_param('custom_recruitment.transfer_refusal_penalty_months', '12')))
    except (ValueError, TypeError):
        penalty_months = 12

    today = fields.Date.today()
    cutoff_date = today - timedelta(days=penalty_months * 30)

    # 1. Check direct field on employee
    if getattr(employee, 'offer_rejection_ineligible_until', False):
        if employee.offer_rejection_ineligible_until >= today:
            reason = _(
                "Employee is in a mandatory %d-month waiting period (until %s) "
                "following a previously declined or rejected promotion/transfer."
            ) % (penalty_months, employee.offer_rejection_ineligible_until)
            return True, employee.offer_rejection_ineligible_until, reason

    # 2. Check new.internal.recruitment.selected.candidates
    if 'new.internal.recruitment.selected.candidates' in env:
        declined_cand = env['new.internal.recruitment.selected.candidates'].sudo().search([
            ('emp_name', '=', employee.id),
            ('acceptance_status', '=', 'rejected'),
            '|',
            ('acceptance_date', '>=', cutoff_date),
            '&', ('acceptance_date', '=', False), ('write_date', '>=', fields.Datetime.to_datetime(cutoff_date)),
        ], order='acceptance_date desc, write_date desc, id desc', limit=1)
        if declined_cand:
            dec_date = declined_cand.acceptance_date or (declined_cand.write_date.date() if declined_cand.write_date else today)
            until_date = dec_date + timedelta(days=penalty_months * 30)
            if until_date >= today:
                reason = _(
                    "Employee is in a mandatory %d-month waiting period (until %s) "
                    "after declining a promotion or transfer offer on %s."
                ) % (penalty_months, until_date, dec_date)
                return True, until_date, reason

    # 3. Check employee.transfer.request
    if 'employee.transfer.request' in env:
        refused_trans = env['employee.transfer.request'].sudo().search([
            ('employee_id', '=', employee.id),
            '|', ('state', '=', 'refused'), ('acceptance_status', '=', 'rejected'),
            '|',
            ('ineligible_until_date', '>=', today),
            ('write_date', '>=', fields.Datetime.to_datetime(cutoff_date)),
        ], order='ineligible_until_date desc, write_date desc, id desc', limit=1)
        if refused_trans:
            until_date = refused_trans.ineligible_until_date or (
                (refused_trans.write_date.date() if refused_trans.write_date else today) + timedelta(days=penalty_months * 30)
            )
            if until_date >= today:
                reason = _(
                    "Employee is in a mandatory %d-month waiting period (until %s) "
                    "after refusing or declining a transfer request."
                ) % (penalty_months, until_date)
                return True, until_date, reason

    # 4. Check transfer.letter
    if 'transfer.letter' in env:
        refused_letter = env['transfer.letter'].sudo().search([
            ('employee_id', '=', employee.id),
            '|', ('state', 'in', ('refused', 'rejected', 'declined')), ('acceptance_status', '=', 'rejected'),
            '|',
            ('acceptance_date', '>=', fields.Datetime.to_datetime(cutoff_date)),
            ('write_date', '>=', fields.Datetime.to_datetime(cutoff_date)),
        ], order='acceptance_date desc, id desc', limit=1)
        if refused_letter:
            dec_date = (refused_letter.acceptance_date.date() if refused_letter.acceptance_date else (
                refused_letter.write_date.date() if refused_letter.write_date else today
            ))
            until_date = dec_date + timedelta(days=penalty_months * 30)
            if until_date >= today:
                reason = _(
                    "Employee is in a mandatory %d-month waiting period (until %s) "
                    "after declining a lateral transfer letter on %s."
                ) % (penalty_months, until_date, dec_date)
                return True, until_date, reason

    return False, False, ""

