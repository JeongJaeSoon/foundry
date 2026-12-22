"""0.1.183: projects group units above them; `foundry board` draws one block per project by default. 0.1.191: a block's
items sit under fixed headings, each open thing the board knows exactly once."""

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
        self.assertTrue(all(b["collapsed"] for b in m["projects"]))  # queued or done only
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
        self.assertIn("\n▸ Checkout SSO  · 대기 1", text)  # only a queued unit: nothing moving, folded
        self.assertIn("\n▸ Audit log  ✓ 완료 2", text)
        self.assertNotIn("결정 필요 (", text)
        _, status = self.foundry("board", "--view", "status")
        self.assertIn("view status", status)
        self.assertNotIn("Checkout SSO", status)
        self.assertIn("\n  b ", status)

    def test_html_has_the_project_tab_by_default(self):
        _, path = self.foundry("board", "--format", "html")
        with open(path.strip()) as f:
            page = f.read()
        for s in ("id=t-project", "id=tab-project", "id=tab-main", "id=tab-pr", "Checkout SSO", "else tab('project')",
                  "<details class=project>", "class='chip2 h-wait'"):
            self.assertIn(s, page)

    def groups(self, *args):
        """{project id: {heading: [row titles]}} and the model."""
        m, by = self.blocks(*args)
        return m, {pid: {g["key"]: [x["title"] for x in g["rows"]] for g in b["groups"]} for pid, b in by.items()}

    def pr(self, uid, n, **over):
        self.foundry("unit", "keys", uid, "--pr", f"acme/app#{n}")
        self.record("pr.state", unit=uid, repo="acme/app", number=n, **{"state": "OPEN", "title": f"PR {n}",
                                                                       "created": "2026-11-18T09:00:00+09:00", **over})

    def test_an_item_sits_under_one_heading_and_the_totals_add_up(self):
        for uid in "acd":
            self.foundry("unit", "set", uid, "--status", "in_progress", "--by", "owner")
        self.pr("c", 1, review="CHANGES_REQUESTED")
        self.pr("d", 2, review="REVIEW_REQUIRED", reviewers=["alex"])
        self.foundry("unit", "set", "d", "--status", "waiting_others", "--by", "owner")
        self.foundry("wait", "add", "d", "--kind", "pr-review", "--ref", "acme/app#2")
        m, g = self.groups()
        self.assertEqual((g["checkout-sso"], g["billing-alerts"], g["_other"]), ({"doing": ["A"]}, {"fixing": ["C"]}, {"review": ["D"]}))
        d = next(x for b in m["projects"] if b["id"] == "_other" for x in b["groups"][0]["rows"])
        self.assertEqual((d["state"], d["who_ko"], d["refs"][0]["text"]), ("리뷰 의뢰함", "alex", "app#2"))
        self.assertEqual(d["info"], "alex")  # 0.1.192: beside the badge, only what the badge does not say
        self.assertEqual({t["key"]: t["n"] for t in m["project_totals"] if t["n"]}, {"doing": 1, "fixing": 1, "review": 1, "done": 2})
        ids = [(x["kind"], x["id"]) for b in m["projects"] for h in b["groups"] for x in h["rows"]]
        self.assertEqual(len(ids), len(set(ids)))

    def test_a_review_ask_not_out_yet_says_so(self):
        self.pr("a", 1, review="REVIEW_REQUIRED", reviewers=["alex"])
        self.foundry("wait", "add", "a", "--kind", "pr-review", "--ref", "acme/app#1")
        state = lambda: next(x["state"] for b in self.blocks()[0]["projects"] if b["id"] == "checkout-sso"  # noqa: E731
                             for h in b["groups"] for x in h["rows"])
        self.assertEqual(state(), "리뷰 의뢰함")
        self.pr("d", 5, review="REVIEW_REQUIRED")
        self.assertIn("의뢰 안 함", [x["state"] for b in self.blocks()[0]["projects"] for h in b["groups"] for x in h["rows"]])
        _, out = self.foundry("outbox", "add", "a", "--channel", "C0000000001", "--kind", "review-ask", "--text", "please",
                              "--pr", "acme/app#1", "--to", "U0000000001")
        self.assertEqual(state(), "의뢰 발송 전")
        self.foundry("outbox", "done", out["oid"], "--ts", "Q0000000001", "--post-at", "2026-11-19T09:00:00+09:00")
        self.assertEqual(state(), "의뢰 예약됨 · 11-19 09:00 발송")

    def test_everything_waiting_on_the_owner_is_there_and_matches_owner_wait(self):
        self.foundry("unit", "set", "a", "--status", "waiting_owner", "--by", "owner")
        self.foundry("decide", "open", "--id", "d-1", "--unit", "c", "--key", "c:rollout", "--option", "a:go",
                     "--option", "b:hold", "--question", "Roll out the alerts?", "--asked-by", "line-lead")
        todo = ("owner", "todo", "add", "--by", "foreman", "--kind", "go", "--why-owner", "a real choice between options")
        self.foundry(*todo, "--unit", "d", "--text", "Confirm the rollout window")
        self.foundry(*todo, "--unit", "b", "--text", "Look at the audit result")  # its unit is done
        self.foundry(*todo, "--none", "--text", "Renew the certificate")
        self.foundry("unit", "set", "d", "--status", "done", "--by", "owner")  # done, and in no project
        m, g = self.groups()
        self.assertEqual(g["checkout-sso"]["owner"], ["A"])
        self.assertEqual(g["billing-alerts"]["decide"], ["Roll out the alerts?"])
        self.assertEqual(g["audit-log"]["owner"], ["Look at the audit result"])
        self.assertEqual(sorted(g["_other"]["owner"]), ["Confirm the rollout window", "Renew the certificate"])
        n = sum(len(x.get("owner", [])) for x in g.values())
        self.assertEqual((n, m["summary"]["owner_wait"]), (4, 4))
        self.assertEqual(next(t["n"] for t in m["project_totals"] if t["key"] == "owner"), 4)
        _, text = self.foundry("board")
        self.assertLess(text.index("## 기타"), text.index("\n\n▸") if "\n\n▸" in text else len(text))
        self.assertEqual(text.count("Roll out the alerts?"), 1)
        self.assertNotIn("d-1", text)  # no ids in this view

    def test_a_merged_pr_waits_under_deploy_until_production_has_it(self):
        self.pr("b", 7, state="MERGED")
        m, g = self.groups()
        self.assertEqual(g["audit-log"], {"deploy": ["B"], "done": []})
        row = next(x for b in m["projects"] if b["id"] == "audit-log" for x in b["groups"][0]["rows"])
        self.assertEqual((row["state"], row["info"]), ("머지됨 · 릴리스 전",) * 2)

    def test_projects_with_something_for_the_owner_come_first(self):
        self.foundry("unit", "set", "c", "--status", "in_progress", "--by", "owner")
        self.foundry("unit", "set", "a", "--status", "waiting_owner", "--by", "owner")
        m, _ = self.blocks()
        self.assertEqual([(b["id"], b["collapsed"]) for b in m["projects"]],
                         [("checkout-sso", False), ("billing-alerts", False), ("_other", True), ("audit-log", True)])

    def test_html_draws_a_bar_per_project_a_badge_per_item_and_the_card_under_its_row(self):
        self.foundry("decide", "open", "--id", "d-1", "--unit", "c", "--key", "c:rollout", "--option", "go:ship", "--option",
                     "hold:wait", "--recommend", "hold", "--asked-by", "line-lead", "--question",
                     "Roll out <the alerts>?\n- dev is green\n- go: ship today\n- hold: wait a day\n- 추천: hold (no login yet)")
        _, path = self.foundry("board", "--format", "html")
        with open(path.strip()) as f:
            page = f.read()
        tab = page.split("id=tab-project", 1)[1].split("id=tab-pr", 1)[0]
        self.assertIn("<span class='chip2 h-decide'>◆ 결정</span>", tab)
        self.assertNotIn("<h3", tab)  # no line per heading
        card = tab.split("<div class=brief>", 1)[1].split("</div></td>", 1)[0]
        for once in ("Roll out &lt;the alerts&gt;?", "dev is green", "ship today", "wait a day", "no login yet", "추천</span>"):
            self.assertEqual(card.count(once), 1, once)
        self.assertNotIn("<the alerts>", tab)

    def test_heading_colours_read_on_both_themes(self):
        import sys
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))
        import board
        import projects

        def lum(h):
            c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            r, g, b = [x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
            return 0.2126 * r + 0.7152 * g + 0.0722 * b
        for theme in (board.HEADING_LIGHT, board.HEADING_DARK):
            self.assertEqual(set(theme), set(projects.HEADINGS))
            self.assertEqual(len({fg for fg, _ in theme.values()}), len(theme))
            for k, (fg, bg) in theme.items():
                hi, lo = sorted((lum(fg), lum(bg)), reverse=True)
                self.assertGreaterEqual((hi + 0.05) / (lo + 0.05), 4.5, k)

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
