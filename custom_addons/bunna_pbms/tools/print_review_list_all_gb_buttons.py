# -*- coding: utf-8 -*-
with open(r"d:\projects\odoo19\custom_addons\bunna_pbms\views\planing_categories_view.xml", "r", encoding="utf-8") as f:
    content = f.read()

pos = content.find('id="view_pbms_plan_category_line_review_list_all"')
if pos != -1:
    gb = content.find('<groupby name="source_unit_id">', pos)
    gb_end = content.find('</groupby>', gb)
    print(content[gb:gb_end+10])
