# -*- coding: utf-8 -*-
with open(r"d:\projects\odoo19\custom_addons\bunna_pbms\views\planing_categories_view.xml", "r", encoding="utf-8") as f:
    content = f.read()

import re
matches = [m.start() for m in re.finditer(r'<groupby\s+name=["\']source_unit_id["\']', content)]
for m in matches:
    start = max(0, m - 200)
    end = min(len(content), m + 1200)
    print("MATCH AT", m)
    print(content[start:end])
    print("="*60)
