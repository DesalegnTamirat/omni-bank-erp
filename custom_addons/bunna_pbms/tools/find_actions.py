# -*- coding: utf-8 -*-
with open(r"d:\projects\odoo19\custom_addons\bunna_pbms\views\planing_categories_view.xml", "r", encoding="utf-8") as f:
    content = f.read()

import re
matches = re.findall(r'<record id="([^"]+)" model="ir.actions.act_window">[\s\S]*?res_model["\']\s+eval=["\']\'pbms\.plan\.category\.line\'[\s\S]*?</record>', content)
print("Found act_window for pbms.plan.category.line:")
for m in matches:
    print(" ", m)

# Also check without eval
matches2 = re.findall(r'<record id="([^"]+)" model="ir.actions.act_window">[\s\S]*?<field name="res_model">pbms\.plan\.category\.line</field>[\s\S]*?</record>', content)
for m in matches2:
    print(" ", m)
