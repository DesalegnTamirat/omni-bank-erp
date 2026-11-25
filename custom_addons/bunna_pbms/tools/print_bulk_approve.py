# -*- coding: utf-8 -*-
with open(r"d:\projects\odoo19\custom_addons\bunna_pbms\models\planing_categories.py", "r", encoding="utf-8") as f:
    lines = f.readlines()

for i, l in enumerate(lines):
    if 'def action_bulk_approve' in l:
        print(f"action_bulk_approve at line {i+1}:")
        for j in range(i, min(len(lines), i + 60)):
            print(f"  {lines[j].rstrip()}")
        break
