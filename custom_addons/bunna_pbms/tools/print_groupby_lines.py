# -*- coding: utf-8 -*-
with open(r"d:\projects\odoo19\custom_addons\bunna_pbms\views\planing_categories_view.xml", "r", encoding="utf-8") as f:
    lines = f.readlines()

for i, l in enumerate(lines):
    if '<groupby name="source_unit_id">' in l:
        print(f"Groupby at line {i+1}:")
        for j in range(i, min(len(lines), i + 40)):
            print(f"  {lines[j].rstrip()}")
        print("-" * 50)
