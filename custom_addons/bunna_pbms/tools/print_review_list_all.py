# -*- coding: utf-8 -*-
with open(r"d:\projects\odoo19\custom_addons\bunna_pbms\views\planing_categories_view.xml", "r", encoding="utf-8") as f:
    content = f.read()

pos = content.find('id="view_pbms_plan_category_line_review_list_all"')
if pos != -1:
    end = content.find('</record>', pos)
    print(content[pos:min(pos+3500, end+9)])
