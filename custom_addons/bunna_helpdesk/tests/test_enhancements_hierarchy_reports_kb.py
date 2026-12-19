# -*- coding: utf-8 -*-
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestEnhancements(TransactionCase):

    def test_team_hierarchy_order_and_depth(self):
        Team = self.env["helpdesk.ticket.team"]
        head = Team.create({"name": "ZZ Head Office"})
        child = Team.create({"name": "AA Division", "parent_id": head.id})
        self.assertEqual(child.hierarchy_depth, head.hierarchy_depth + 1)
        ordered = Team.with_context(hierarchical_order=True).search(
            [("id", "in", (head | child).ids)]
        )
        self.assertEqual(ordered.ids, [head.id, child.id], "parent must precede child")
        shown = child.with_context(hierarchical_display=True).display_name
        self.assertTrue(shown.startswith("\u00a0"))
        self.assertIn(child, head.child_team_ids)

    def test_resolution_kpis(self):
        Ticket = self.env["helpdesk.ticket"]
        kpis = Ticket.get_resolution_kpis()
        self.assertEqual(kpis["total"], Ticket.search_count([]))
        self.assertLessEqual(kpis["first"] + kpis["second"] + kpis["pending"], kpis["total"])
        self.assertLessEqual(kpis["first_pct"] + kpis["second_pct"] + kpis["pending_pct"], 100.01)

    def test_rating_levels(self):
        levels = {5: "excellent", 4: "good", 3: "average", 2: "poor", 1: "very_poor"}
        sel = dict(self.env["rating.rating"]._fields["rating_level"].selection)
        for value in levels.values():
            self.assertIn(value, sel)

    def test_kb_duplicate_key(self):
        Article = self.env["helpdesk.knowledge.article"]
        text = "Ask the customer to retry the transfer after five minutes and confirm the balance."
        a = Article.create({"name": "A2A Incoming", "agent_response": text})
        b = Article.create({"name": "Uni-Cash Payment", "agent_response": text.upper()})
        self.assertTrue(a.duplicate_key)
        self.assertEqual(a.duplicate_key, b.duplicate_key)
        self.assertEqual(a.duplicate_count, 1)
