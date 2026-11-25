# -*- coding: utf-8 -*-
with open(r"d:\projects\odoo19\custom_addons\bunna_pbms\models\planing_categories.py", "r", encoding="utf-8") as f:
    lines = f.readlines()

for j in range(23780, min(len(lines), 23860)):
    print(f"Line {j+1}: {lines[j].rstrip()}")
