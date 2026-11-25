# -*- coding: utf-8 -*-
with open(r"d:\projects\odoo19\custom_addons\bunna_pbms\views\planing_categories_view.xml", "r", encoding="utf-8") as f:
    content = f.read()

for act_id in ['action_pbms_planning_category_lines', 'action_pbms_consolidation_lines']:
    pos = content.find(f'id="{act_id}"')
    if pos != -1:
        end = content.find('</record>', pos)
        print(f"=== {act_id} ===")
        print(content[pos:end+9])
