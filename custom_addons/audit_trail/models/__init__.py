# -*- coding: utf-8 -*-
from . import audit_archived_record
from . import audit_delete_policy
from . import audit_module_access_policy
from . import audit_rule
from . import audit_log
from . import audit_log_archive
from . import audit_cron_history
from . import audit_privacy_acceptance
from . import audit_profile_confirmation
from . import audit_log_unified_report
from . import audit_config
from . import audit_login_lock_rule
from . import audit_login_lock
from . import audit_faq
from . import res_config_settings
from . import res_users
from . import ir_module
from . import ir_ui_menu
from . import ir_http
from . import base_patch   # must be last — patches BaseModel after other models load
