# -*- coding: utf-8 -*-
with open(r"d:\projects\odoo19\custom_addons\bunna_pbms\views\planing_categories_view.xml", "r", encoding="utf-8") as f:
    for idx, line in enumerate(f):
        if '<button' in line and 'name="action_' in line:
            print(f"Line {idx+1}: {line.strip()}")
