# -*- coding: utf-8 -*-
import re
with open(r"d:\projects\odoo19\custom_addons\bunna_pbms\views\planing_categories_view.xml", "r", encoding="utf-8") as f:
    content = f.read()

pos = content.find('id="view_pbms_plan_category_line_review_list_all"')
if pos != -1:
    end = content.find('</record>', pos)
    block = content[pos:end]
    gb_matches = [m.start() for m in re.finditer(r'<groupby\s', block)]
    for gm in gb_matches:
        print("GROUPBY BLOCK:")
        print(block[gm:gm+1500])
        print("="*60)
