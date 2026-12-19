from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Remove the deleted HR Feedback Handler group and its access/rule records."""
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    for xmlid in (
        'custom_bunna_survey.access_bunna_feedback_handler',
        'custom_bunna_survey.access_bunna_feedback_category_handler',
        'custom_bunna_survey.access_bunna_feedback_status_log_handler',
        'custom_bunna_survey.rule_feedback_handler',
        'custom_bunna_survey.rule_feedback_status_log_handler',
    ):
        record = env.ref(xmlid, raise_if_not_found=False)
        if record:
            record.sudo().unlink()
    group = env.ref('custom_bunna_survey.group_bunna_feedback_handler', raise_if_not_found=False)
    if group:
        group.sudo().unlink()
