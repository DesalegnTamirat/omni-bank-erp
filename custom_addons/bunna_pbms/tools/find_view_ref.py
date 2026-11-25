# -*- coding: utf-8 -*-
with open(r"d:\projects\odoo19\custom_addons\bunna_pbms\views\planing_categories_view.xml", "r", encoding="utf-8") as f:
    content = f.read()

pos = content.find('id="action_pbms_planning_category_lines"')
if pos != -1:
    # search around for ir.actions.act_window.view
    pos2 = content.find('action_pbms_planning_category_lines', pos + 40)
    print("Next mention of action_pbms_planning_category_lines:", pos2)
    if pos2 != -1:
        print(content[pos2-100:pos2+300])
