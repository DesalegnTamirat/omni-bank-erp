# -*- coding: utf-8 -*-
with open(r"d:\projects\odoo19\custom_addons\bunna_pbms\models\pbms_workflow_mixin.py", "r", encoding="utf-8") as f:
    lines = f.readlines()

for j in range(2820, min(len(lines), 2880)):
    print(f"Line {j+1}: {lines[j].rstrip()}")
