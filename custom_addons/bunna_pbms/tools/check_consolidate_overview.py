# -*- coding: utf-8 -*-
with open(r"d:\projects\odoo19\custom_addons\bunna_pbms\models\pbms_workflow_mixin.py", "r", encoding="utf-8") as f:
    lines = f.readlines()

for i, l in enumerate(lines):
    if 'def action_consolidate_district_overview' in l:
        print(f"action_consolidate_district_overview at line {i+1}:")
        for j in range(i, min(len(lines), i + 40)):
            print(f"  {lines[j].rstrip()}")
        break
