# -*- coding: utf-8 -*-
with open(r"d:\projects\odoo19\custom_addons\bunna_pbms\models\planing_categories.py", "r", encoding="utf-8") as f:
    for idx, line in enumerate(f):
        if 'def _pbms_get_unit_plans' in line:
            print(f"Line {idx+1}: {line.strip()}")
