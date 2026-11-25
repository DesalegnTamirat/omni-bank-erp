# -*- coding: utf-8 -*-
with open(r"d:\projects\odoo19\custom_addons\bunna_pbms\views\planing_categories_view.xml", "r", encoding="utf-8") as f:
    content = f.read()

import re
matches = re.findall(r'<menuitem[^>]*action=["\']action_pbms_planning_category_lines["\'][^>]*>', content)
for m in matches:
    print("MENU:", m)
