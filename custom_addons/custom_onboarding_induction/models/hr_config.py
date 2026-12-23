# -*- coding: utf-8 -*-

from odoo import api, fields, models, _
from odoo.exceptions import ValidationError


class HrInductionTaskTemplate(models.Model):
    _name = "hr.induction.task.template"
    _description = "Corporate Induction Task / LMS Training Template"
    _order = "sequence, id"

    name = fields.Char(string="Task / Training Title", required=True)
    sequence = fields.Integer(string="Sequence", default=10)
    training_type = fields.Selection(
        [
            ("lms_video", "LMS Video Course"),
            ("document", "Policy Document"),
            ("classroom", "Classroom Orientation"),
            ("system_demo", "System Walkthrough"),
        ],
        string="Training Type",
        required=True,
        default="classroom",
    )
    is_mandatory = fields.Boolean(string="Mandatory?", default=True)
    days_offset = fields.Integer(
        string="Due Date Offset (Days)",
        default=1,
        help="Number of calendar days after the employee's Expected Start Date to set the target due date.",
    )
    employee_category = fields.Selection(
        [
            ("all", "All Job Categories"),
            ("Managerial", "Managerial Only"),
            ("Non Managerial", "Non Managerial Only"),
        ],
        string="Applicable Category",
        default="all",
        required=True,
        help="Specifies whether this induction module applies to managerial or non-managerial recruits.",
    )
    department_ids = fields.Many2many(
        "hr.department",
        "induction_task_tmpl_dept_rel",
        "tmpl_id",
        "dept_id",
        string="Target Departments",
        help="Leave empty if this orientation training applies across all departments in Bunna Bank.",
    )
    active = fields.Boolean(string="Active", default=True)

    @api.constrains("name")
    def _check_unique_name(self):
        for rec in self:
            if rec.name:
                clean_name = rec.name.strip()
                duplicate = self.search([
                    ("id", "!=", rec.id),
                    ("name", "=ilike", clean_name),
                ], limit=1)
                if duplicate:
                    raise ValidationError(_(
                        "Duplicate Induction Task Title Error!\n\n"
                        "An Induction Task Template with the title '%s' already exists.\n\n"
                        "Each orientation training title must be unique to avoid redundant tasks."
                    ) % clean_name)


class HrOnboardingScoreConfig(models.Model):
    _name = "hr.onboarding.score.config"
    _description = "Onboarding Performance Scoring Weight Configuration"
    _rec_name = "name"

    name = fields.Char(string="Configuration Name", default="Bunna Bank Standard Scoring Weights", required=True)
    weight_induction = fields.Float(
        string="Corporate Induction LMS Weight (%)",
        default=20.0,
        required=True,
        help="Percentage weight for Corporate Induction LMS training in overall score (e.g. 20.0).",
    )
    weight_tasks = fields.Float(
        string="Work Unit Tasks Weight (%)",
        default=40.0,
        required=True,
        help="Percentage weight for operational onboarding tasks in overall score (e.g. 40.0).",
    )
    weight_midterm = fields.Float(
        string="Supervisor Mid-Term Rating Weight (%)",
        default=40.0,
        required=True,
        help="Percentage weight for the 4-week supervisor performance rating in overall score (e.g. 40.0).",
    )
    total_weight = fields.Float(
        string="Total Configured Weight (%)",
        compute="_compute_total_weight",
        store=True,
        digits=(5, 2),
    )

    @api.depends("weight_induction", "weight_tasks", "weight_midterm")
    def _compute_total_weight(self):
        for rec in self:
            rec.total_weight = round(rec.weight_induction + rec.weight_tasks + rec.weight_midterm, 2)

    @api.constrains("weight_induction", "weight_tasks", "weight_midterm")
    def _check_total_weight(self):
        for rec in self:
            total = round(rec.weight_induction + rec.weight_tasks + rec.weight_midterm, 2)
            if total != 100.0:
                raise ValidationError(_("The sum of all three scoring weights must equal exactly 100.0%% (Current total: %.2f%%).") % total)

    @api.model
    def get_default_config(self):
        config = self.search([], limit=1)
        if not config:
            config = self.create({
                "name": "Bunna Bank Standard Scoring Weights",
                "weight_induction": 20.0,
                "weight_tasks": 40.0,
                "weight_midterm": 40.0,
            })
        return config


class HrOnboardingTaskTemplate(models.Model):
    _name = "hr.onboarding.task.template"
    _description = "Workplace Onboarding Task Template"
    _order = "sequence, id"

    name = fields.Char(string="Task Description", required=True)
    sequence = fields.Integer(string="Sequence", default=10)
    period = fields.Selection(
        [
            ("day_1", "Day 1 (Immediate Arrival)"),
            ("week_1", "Week 1 (Orientation & SOPs)"),
            ("week_2", "Week 2 (Initial Assignment)"),
            ("week_3", "Week 3 (Process Execution)"),
            ("month_1", "Month 1 (4-Week Mid-Term)"),
            ("month_2", "Month 2 (Final Closure)"),
        ],
        string="Onboarding Period",
        required=True,
        default="day_1",
    )
    assigned_to_role = fields.Selection(
        [
            ("supervisor", "Immediate Supervisor"),
            ("employee", "New Hire Employee"),
            ("buddy", "Assigned Onboarding Buddy"),
            ("hr_officer", "HR Officer / POMD"),
        ],
        string="Assigned Role",
        required=True,
        default="supervisor",
    )
    days_offset = fields.Integer(
        string="Due Date Offset (Days)",
        default=1,
        help="Number of calendar days after the employee's Expected Start Date to set the target due date.",
    )
    employee_category = fields.Selection(
        [
            ("all", "All Job Categories"),
            ("Managerial", "Managerial Only"),
            ("Non Managerial", "Non Managerial Only"),
        ],
        string="Applicable Category",
        default="all",
        required=True,
        help="Specifies whether this induction module applies to managerial or non-managerial recruits.",
    )
    department_ids = fields.Many2many(
        "hr.department",
        "onboarding_task_tmpl_dept_rel",
        "tmpl_id",
        "dept_id",
        string="Target Departments",
        help="Leave empty if this task applies across all departments in Bunna Bank.",
    )
    active = fields.Boolean(string="Active", default=True)

    @api.constrains("name")
    def _check_unique_name(self):
        for rec in self:
            if rec.name:
                clean_name = rec.name.strip()
                duplicate = self.search([
                    ("id", "!=", rec.id),
                    ("name", "=ilike", clean_name),
                ], limit=1)
                if duplicate:
                    raise ValidationError(_(
                        "Duplicate Onboarding Task Description Error!\n\n"
                        "An Onboarding Task Template with the description '%s' already exists.\n\n"
                        "Each workplace onboarding task description must be unique to avoid redundant tasks."
                    ) % clean_name)


class ResGroupsOnboardingSync(models.Model):
    _inherit = "res.groups"

    @api.model
    def _ensure_onboarding_implied_groups(self):
        """Ensure base/default onboarding group memberships without triggering redundant writes on upgrade."""
        imd = self.env["ir.model.data"].sudo()
        cr = self.env.cr

        def _ref_id(xmlid):
            return imd._xmlid_to_res_id(xmlid, raise_if_not_found=False)

        onb_user_id = _ref_id("custom_onboarding_induction.group_onboarding_induction_user")
        onb_officer_id = _ref_id("custom_onboarding_induction.group_onboarding_induction_officer")
        onb_it_id = _ref_id("custom_onboarding_induction.group_onboarding_induction_it")
        onb_fac_id = _ref_id("custom_onboarding_induction.group_onboarding_induction_facility")
        onb_mgr_id = _ref_id("custom_onboarding_induction.group_onboarding_induction_manager")
        base_user_id = _ref_id("base.group_user")
        sys_id = _ref_id("base.group_system")
        erp_id = _ref_id("base.group_erp_manager")
        root_uid = _ref_id("base.user_root")
        admin_uid = _ref_id("base.user_admin")

        implied_pairs = []
        if onb_officer_id and onb_user_id:
            implied_pairs.append((onb_officer_id, onb_user_id))
        if onb_it_id and onb_user_id:
            implied_pairs.append((onb_it_id, onb_user_id))
        if onb_fac_id and onb_user_id:
            implied_pairs.append((onb_fac_id, onb_user_id))
        if onb_mgr_id and onb_officer_id:
            implied_pairs.append((onb_mgr_id, onb_officer_id))
        if base_user_id and onb_user_id:
            implied_pairs.append((base_user_id, onb_user_id))
        if sys_id and onb_mgr_id:
            implied_pairs.append((sys_id, onb_mgr_id))
        if erp_id and onb_mgr_id:
            implied_pairs.append((erp_id, onb_mgr_id))

        for gid, hid in implied_pairs:
            cr.execute(
                "SELECT 1 FROM res_groups_implied_rel WHERE gid = %s AND hid = %s LIMIT 1",
                (gid, hid),
            )
            if not cr.fetchone():
                self.sudo().browse(gid).write({"implied_ids": [(4, hid)]})

        if onb_mgr_id:
            missing_uids = []
            for uid in filter(None, (root_uid, admin_uid)):
                cr.execute(
                    "SELECT 1 FROM res_groups_users_rel WHERE gid = %s AND uid = %s LIMIT 1",
                    (onb_mgr_id, uid),
                )
                if not cr.fetchone():
                    missing_uids.append(uid)
            if missing_uids:
                self.sudo().browse(onb_mgr_id).write({"user_ids": [(4, uid) for uid in missing_uids]})
