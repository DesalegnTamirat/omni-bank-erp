from . import controllers
from . import models
from . import wizards
from odoo import api, SUPERUSER_ID

def _pre_init_create_columns(env):
    """Ensure prerequisite columns exist before model init evaluates cross-model dependencies."""
    try:
        cr = env.cr if hasattr(env, 'cr') else env
        cr.execute("""
            ALTER TABLE hr_version ADD COLUMN IF NOT EXISTS employee_category integer;
            ALTER TABLE hr_employee ADD COLUMN IF NOT EXISTS delegated_from_manager_id integer;
            ALTER TABLE hr_employee ADD COLUMN IF NOT EXISTS active_delegation_id integer;
        """)
    except Exception:
        pass

def _post_init_sync_photos(env):
    """Post-init hook executed automatically whenever module is installed/upgraded."""
    try:
        if hasattr(env, 'cr'):
            env['hr.employee'].sudo().action_sync_all_profile_photos()
        else:
            cr = env
            env_obj = api.Environment(cr, SUPERUSER_ID, {})
            env_obj['hr.employee'].sudo().action_sync_all_profile_photos()
    except Exception:
        pass

