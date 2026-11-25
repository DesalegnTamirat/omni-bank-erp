# -*- coding: utf-8 -*-
with open(r"d:\projects\odoo19\custom_addons\bunna_pbms\views\planing_categories_view.xml", "r", encoding="utf-8") as f:
    content = f.read()

import re
matches = re.findall(r'<record id="(action_pbms_review_[^"]+)" model="ir.actions.act_window">[\s\S]*?<field name="context">([^<]+)</field>', content)
for m in matches:
    print(m[0], "-->", m[1])
