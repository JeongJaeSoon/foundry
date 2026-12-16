"""0.1.183: projects group units above them; `foundry board` draws one block per project by default."""

import json
import os
import unittest

from test_graph import GraphBase

FM = ("--by", "foreman")


class Projects(GraphBase):
    def setUp(self):
        super().setUp()
        self.new("a", at="2026-11-18T09:00:00+09:00")
        self.new("b", at="2026-11-18T09:10:00+09:00")
        self.new("c", at="2026-11-18T09:20:00+09:00")

    def ops(self, prefix="project."):
        return [r for r in self.journal() if r["op"].startswith(prefix)]

    def test_new_add_remove_and_move(self):
        _, out = self.foundry("project", "new", "checkout-sso", "--title", " Checkout SSO ", "--unit", "a", *FM)
        self.assertEqual((out["title"], out["units"]), ("Checkout SSO", ["a"]))
        self.foundry("project", "new", "billing-alerts", "--title", "Billing alerts", *FM)
        _, out = self.foundry("project", "add", "billing-alerts", "a", "b", *FM)
        self.assertEqual((out["added"], out["moved"]), (["a", "b"], {"a": "checkout-sso"}))
        self.assertEqual(self.ops("project.add")[-1]["moved"], {"a": "checkout-sso"})
        self.assertEqual([self.unit(x)["project"] for x in "abc"], ["billing-alerts", "billing-alerts", None])
        _, out = self.foundry("project", "remove", "billing-alerts", "b", "c", *FM)
        self.assertEqual((out["removed"], out["not_in_project"]), (["b"], ["c"]))
        self.assertIsNone(self.unit("b")["project"])
        _, out = self.foundry("project", "set", "billing-alerts", "--title", "Billing", "--close", "--by", "owner")
        p = self.snap()["projects"]["billing-alerts"]
        self.assertEqual((p["title"], bool(p["closed"])), ("Billing", True))
        self.foundry("project", "set", "billing-alerts", "--reopen", *FM)
        self.assertIsNone(self.snap()["projects"]["billing-alerts"]["closed"])

    def test_lead_shop_boss_and_hand_refused(self):
        rc, _, err = self.run_f("project", "new", "checkout-sso", "--title", "T", "--by", "lead", env=self.as_lead("a"))
        self.assertEqual(rc, 2)
        self.assertIn("refused: projects are the owner's or the foreman's", err)
        for by in ("shop-boss", "hand"):
            self.assertEqual(self.run_f("project", "new", "checkout-sso", "--title", "T", "--by", by)[0], 2)
        self.assertEqual(self.run_f("unit", "origin", "a", "--epic", "PROJ-1", "--by", "hand")[0], 2)
        self.foundry("project", "new", "checkout-sso", "--title", "T", *FM)
        self.assertEqual(self.run_f("project", "add", "checkout-sso", "a", "--by", "lead", env=self.as_lead("a"))[0], 2)
        self.assertEqual([r["op"] for r in self.ops()], ["project.new"])
        self.assertIsNone(self.unit("a")["project"])

    def test_unknown_unit_or_project_writes_nothing(self):
        rc, _, err = self.run_f("project", "add", "nope", "a", *FM)
        self.assertEqual(rc, 2)
        self.assertIn("unknown project nope", err)
        rc, _, err = self.run_f("project", "new", "checkout-sso", "--title", "T", "--unit", "zzz", *FM)
        self.assertEqual(rc, 2)
        self.assertIn("unknown unit zzz", err)
        self.assertEqual(self.run_f("project", "new", "_other", "--title", "T", *FM)[0], 2)
        self.assertEqual(self.ops(), [])

    def test_unit_new_with_project_and_origin(self):
        self.foundry("project", "new", "checkout-sso", "--title", "Checkout SSO", *FM)
        _, out = self.foundry("unit", "new", "--id", "d", "--title", "D", "--project", "checkout-sso",
                              "--epic", "PROJ-10", "--thread", "slack:C1/1700000000.1", *FM)
        self.assertEqual(out["project"], "checkout-sso")
        u = self.unit("d")
        self.assertEqual((u["project"], u["origin"]), ("checkout-sso", {"epic": "PROJ-10", "thread": "slack:C1/1700000000.1"}))
        rc, _, err = self.run_f("unit", "new", "--id", "e", "--title", "E", "--project", "nope", *FM)
        self.assertEqual(rc, 2)
        self.assertIn("unknown project nope", err)
        rc, _, _ = self.run_f("unit", "new", "--id", "e", "--title", "E", "--project", "checkout-sso", "--by", "lead",
                              env=self.as_lead("a"))
        self.assertEqual(rc, 2)
        self.assertNotIn("e", self.snap()["units"])

    def test_import_with_project(self):
        self.foundry("project", "new", "checkout-sso", "--title", "Checkout SSO", *FM)
        path = os.path.join(self.dir, "items.json")
        with open(path, "w") as f:
            json.dump([{"id": "i1", "title": "I1", "project": "checkout-sso", "epic": "PROJ-10"},
                       {"id": "i2", "title": "I2", "project": "nope"}, {"id": "i3", "title": "I3"}], f)
        _, out = self.foundry("unit", "import", path, *FM)
        self.assertEqual(out["imported"], ["i1", "i3"])
        self.assertIn("unknown project nope", out["skipped"][0]["error"])
        u = self.unit("i1")
        self.assertEqual((u["project"], u["origin"]["epic"]), ("checkout-sso", "PROJ-10"))
        self.assertNotIn("i2", self.snap()["units"])

    def test_origin_and_suggest_never_assign(self):
        self.foundry("unit", "origin", "a", "--epic", "PROJ-10", *FM)
        self.foundry("unit", "origin", "b", "--epic", "PROJ-10", *FM)
        self.foundry("unit", "origin", "a", "--thread", "slack:C1/1", *FM)
        self.foundry("unit", "origin", "c", "--thread", "slack:C1/1", *FM)
        self.assertEqual(self.unit("a")["origin"], {"epic": "PROJ-10", "thread": "slack:C1/1"})
        self.foundry("unit", "keys", "b", "--topic", "sso")
        self.foundry("unit", "keys", "c", "--topic", "sso")
        self.foundry("unit", "new", "--id", "kid", "--title", "Kid", "--parent", "a")
        n = len(self.journal())
        _, out = self.foundry("project", "suggest")
        self.assertEqual(len(self.journal()), n)
        got = {(x["signal"], x["key"]): x["units"] for x in out}
        self.assertEqual(got, {("epic", "PROJ-10"): ["a", "b"], ("thread", "slack:C1/1"): ["a", "c"],
                               ("topic", "sso"): ["b", "c"], ("parent", "a"): ["a", "kid"]})
        self.assertTrue(all(x["hint"].startswith("foundry project new ") for x in out))
        self.foundry("project", "new", "checkout-sso", "--title", "Checkout SSO", "--unit", "a", "--unit", "b", *FM)
        _, out = self.foundry("project", "suggest")
        by = {x["signal"]: x for x in out}
        self.assertNotIn("epic", by)  # all of them in one project already
        self.assertEqual(by["parent"]["hint"], "foundry project add checkout-sso kid")
        self.assertEqual(by["parent"]["projects"], {"a": "checkout-sso", "kid": None})
        self.assertIsNone(self.unit("kid")["project"])


class ProjectBoard(GraphBase):
    def setUp(self):
        super().setUp()
        for uid, at in (("a", "09:00"), ("b", "09:10"), ("c", "09:20"), ("d", "09:30"), ("e", "09:40")):
            self.new(uid, at=f"2026-11-18T{at}:00+09:00")
        self.foundry("project", "new", "checkout-sso", "--title", "Checkout SSO", "--unit", "a", *FM)
        self.foundry("project", "new", "billing-alerts", "--title", "Billing alerts", "--unit", "c", *FM)
        self.foundry("project", "new", "audit-log", "--title", "Audit log", "--unit", "b", "--unit", "e", *FM)
        for uid in ("b", "e"):
            self.foundry("unit", "set", uid, "--status", "done", "--by", "owner")

    def blocks(self, *args):
        _, m = self.foundry("board", "--format", "json", *args)
        return m, {b["id"]: b for b in m["projects"]}

    def test_order_open_other_then_complete(self):
        m, by = self.blocks()
        self.assertEqual(m["view"], "project")
        self.assertEqual([b["id"] for b in m["projects"]], ["billing-alerts", "checkout-sso", "_other", "audit-log"])
        self.assertEqual([x["id"] for x in by["_other"]["units"]], ["d"])
        self.assertTrue(by["_other"]["other"])
        self.assertFalse(by["_other"]["complete"])
        self.assertTrue(by["audit-log"]["complete"] and by["audit-log"]["collapsed"])
        self.assertEqual(by["audit-log"]["counts"], {"done": 2})
        self.assertFalse(by["checkout-sso"]["complete"])
        u = by["checkout-sso"]["units"][0]
        self.assertEqual((u["id"], u["closed"], u["group"]), ("a", False, "queue"))
        self.assertTrue(u["line"])

    def test_closed_by_hand_and_archived_member_still_counted(self):
        self.foundry("project", "set", "checkout-sso", "--close", *FM)
        self.foundry("board", "archive", "--all-done", "--by", "owner")
        self.assertTrue(self.unit("b")["archived"])
        m, by = self.blocks()
        self.assertTrue(by["checkout-sso"]["complete"])
        self.assertEqual([b["id"] for b in m["projects"]], ["billing-alerts", "_other", "audit-log", "checkout-sso"])
        self.assertEqual(sorted(x["id"] for x in by["audit-log"]["units"]), ["b", "e"])
        self.assertTrue(all(x["closed"] for x in by["audit-log"]["units"]))

    def test_status_view_json_keeps_sections_and_projects(self):
        m, by = self.blocks("--view", "status")
        self.assertEqual(m["view"], "status")
        self.assertIn("checkout-sso", by)
        self.assertEqual({r["id"] for s in m["sections"] for r in s["rows"]}, {"a", "b", "c", "d", "e"})

    def test_text_board_defaults_to_projects(self):
        _, text = self.foundry("board")
        self.assertIn("view project", text)
        self.assertIn("\n## Checkout SSO (1)", text)
        self.assertRegex(text, r"\n## Audit log \(\S+\)  ")  # complete: one line
        self.assertNotIn("\n  b ", text)
        _, status = self.foundry("board", "--view", "status")
        self.assertIn("view status", status)
        self.assertNotIn("Checkout SSO", status)
        self.assertIn("\n  b ", status)

    def test_html_has_the_project_tab_by_default(self):
        _, path = self.foundry("board", "--format", "html")
        with open(path.strip()) as f:
            page = f.read()
        for s in ("id=t-project", "id=tab-project", "id=tab-main", "id=tab-pr", "Checkout SSO", "else tab('project')",
                  "<details class=project>"):
            self.assertIn(s, page)

    def test_text_and_html_blocks_carry_every_field(self):
        self.foundry("unit", "set", "a", "--status", "waiting_owner", "--by", "owner")
        self.foundry("decide", "open", "--id", "d-1", "--unit", "a", "--key", "a:rollout", "--option", "a:go",
                     "--option", "b:hold", "--question", "Roll out the SSO login?", "--asked-by", "line-lead")
        self.foundry("owner", "todo", "add", "--unit", "a", "--by", "foreman", "--kind", "go", "--text",
                     "Confirm the rollout window", "--why-owner", "a real choice between options")
        self.foundry("unit", "block", "c", "--on", "unit:d")
        _, by = self.blocks()
        sso, bill = by["checkout-sso"], by["billing-alerts"]
        self.assertEqual([d["key"] for d in sso["decisions"]], ["d-1"])  # a card by its id, as `decide show` takes
        self.assertEqual([x["text"] for x in sso["owner_todos"]], ["Confirm the rollout window"])
        self.assertTrue(any("unit:d" in x or "d" in x for x in bill["blocked"]), bill["blocked"])
        a = sso["units"][0]
        self.assertTrue(a["next"] and a["who_ko"], a)
        _, text = self.foundry("board")
        block = text.split("\n## Checkout SSO")[1].split("\n## ")[0]
        self.assertIn(f"→ {a['next']} ({a['who_ko']})", block)
        self.assertIn("Roll out the SSO login?", block)
        self.assertIn("Confirm the rollout window", block)
        self.assertEqual(text.count("d-1 "), 1)  # the card's id only under 결정 필요
        self.assertIn(bill["blocked"][0], text.split("\n## Billing alerts")[1])
        _, path = self.foundry("board", "--format", "html")
        with open(path.strip()) as f:
            page = f.read().split("id=tab-project")[1].split("id=tab-pr")[0]
        for s in ("Roll out the SSO login?", "Confirm the rollout window", a["who_ko"], bill["blocked"][0]):
            self.assertIn(s, page)

    def test_show_and_list(self):
        _, out = self.foundry("project", "show", "audit-log")
        self.assertEqual((out["title"], out["block"]["complete"]), ("Audit log", True))
        _, out = self.foundry("project", "list")
        self.assertEqual({x["id"]: (x["units"], x["open"], x["complete"]) for x in out},
                         {"billing-alerts": (1, 1, False), "checkout-sso": (1, 1, False), "audit-log": (2, 0, True)})


class SlashVerb(unittest.TestCase):
    def test_owner_can_type_foundry_project(self):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks", "slash.ts")
        with open(path, encoding="utf-8") as f:
            self.assertIn("'project'", f.read().split("SLASH_VERBS", 1)[1].split("\n", 1)[0])


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(cls(n) for cls in (Projects, ProjectBoard, SlashVerb) for n in sorted(vars(cls))
                              if n.startswith("test_"))
