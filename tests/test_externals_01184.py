"""0.1.184: work that runs outside foundry (Devin, Claude in Slack...) is an external item shown in its project's
block; foundry only reads it."""

import json
import os
import re
import subprocess
import sys
import unittest

import test_foundry as tf
from test_graph import GraphBase

sys.path.insert(0, tf.SCRIPTS)

FM = ("--by", "foreman")
THREAD = "https://example.slack.com/archives/C0000000001/p1765870000123456"
REPLY = "https://example.slack.com/archives/C0000000001/p1765870100123456?thread_ts=1765870000.123456&cid=C0000000001"
PARENT_TS = "1765870000.123456"
KEY = "slack:C0000000001/1765870000123456"
SEARCH = "search prs --author app/example-bot --involves @me --state open"
REVIEWS = "search prs --review-requested @me --state open"
ISSUES = "search issues --assignee @me --state open"
T0 = "2026-11-18T09:00:00+09:00"


def row(num, title="agent change", updated="2026-11-18T00:00:00Z", repo="acme/app"):
    return {"repository": {"nameWithOwner": repo}, "number": num, "title": title,
            "url": f"https://github.com/{repo}/pull/{num}", "updatedAt": updated}


def view(state="OPEN", review="REVIEW_REQUIRED", updated="2026-11-18T00:30:00Z", merged=None):
    return {"state": state, "reviewDecision": review, "updatedAt": updated, "mergedAt": merged}


class Base(GraphBase):
    def setUp(self):
        super().setUp()
        self.write_prefs({"external": {"agents": {"devin": {"slack_ids": ["U0000000002"],
                                                            "github_logins": ["example-bot[bot]"]},
                                                  "claude-tag": {"slack_ids": [], "github_logins": []}}}})

    def write_prefs(self, p):
        with open(os.path.join(self.dir, "prefs.json"), "w") as f:
            json.dump(p, f)

    def ext(self, *args, by="dispatcher", ok=(0,)):
        return self.foundry("external", *args, "--by", by, ok=ok)

    def items(self):
        return self.snap()["externals"]

    def only(self):
        (x,) = self.items().values()
        return x

    def ops(self, prefix="external."):
        return [r for r in self.journal() if r["op"].startswith(prefix)]

    def board_json(self, *args):
        r = subprocess.run([sys.executable, os.path.join(tf.SCRIPTS, "board.py"), "json", *args], env=self.env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        m = json.loads(r.stdout)
        return m, {b["id"]: b for b in m["projects"]}

    def project(self, pid="p1"):
        self.foundry("project", "new", pid, "--title", pid.upper(), *FM)


class Sources(Base):
    def test_thread_first_then_pr_links_into_one_item(self):
        _, out = self.ext("add", "--agent", "devin", "--title", "Fix the login", "--thread", THREAD)
        xid = out["external"]
        self.assertRegex(xid, r"^x-devin-[0-9a-f]{6}$")
        _, out = self.ext("add", "--agent", "devin", "--title", "Fix the login", "--thread", THREAD,
                          "--pr", "https://github.com/acme/app/pull/1")
        self.assertEqual(out["linked"], xid)
        x = self.only()
        self.assertEqual((x["threads"], x["prs"], x["thread_url"]), ([KEY], ["acme/app#1"], THREAD))

    def test_pr_first_then_thread_links_into_one_item(self):
        _, out = self.ext("add", "--agent", "claude-tag", "--title", "Tidy", "--pr", "acme/app#1")
        _, again = self.ext("add", "--agent", "claude-tag", "--title", "Tidy", "--pr", "acme/app#1",
                            "--thread", THREAD)
        self.assertEqual(again["linked"], out["external"])
        x = self.only()
        self.assertEqual((x["prs"], x["threads"], x["thread_url"]), (["acme/app#1"], [KEY], THREAD))

    def test_a_reply_permalink_keys_on_the_parent(self):
        _, out = self.ext("add", "--agent", "devin", "--title", "T", "--thread", THREAD)
        _, again = self.ext("add", "--agent", "devin", "--title", "T", "--thread", REPLY, "--thread-ts", PARENT_TS)
        self.assertEqual(again["linked"], out["external"])
        self.assertEqual(self.only()["threads"], [KEY])
        _, fresh = self.ext("add", "--agent", "devin", "--title", "T", "--thread", REPLY.replace("1765870100", "1765870200"),
                            "--thread-ts", "1765870150.000001")
        self.assertNotEqual(fresh.get("external"), out["external"])
        self.assertEqual(len(self.items()), 2)

    def test_bad_input_is_refused_before_any_write(self):
        for args in (("--agent", "nobody", "--title", "T", "--pr", "acme/app#1"),
                     ("--agent", "devin", "--title", "T"),
                     ("--agent", "devin", "--title", "", "--pr", "acme/app#1"),
                     ("--agent", "devin", "--title", "T", "--thread", "https://example.com/x"),
                     ("--agent", "devin", "--title", "T", "--thread", THREAD, "--thread-ts", "nope"),
                     ("--agent", "devin", "--title", "T", "--pr", "not a pr")):
            self.assertEqual(self.run_f("external", "add", *args, "--by", "dispatcher")[0], 2, args)
        rc, _, err = self.run_f("external", "add", "--agent", "nobody", "--title", "T", "--pr", "acme/app#1",
                                "--by", "dispatcher")
        self.assertIn("known: devin, claude-tag, other", err)
        self.assertEqual(self.ops(), [])

    def test_dismissed_items_keep_matching_their_sources(self):
        _, out = self.ext("add", "--agent", "devin", "--title", "T", "--thread", THREAD, "--pr", "acme/app#1")
        self.ext("set", out["external"], "--dismiss")
        _, again = self.ext("add", "--agent", "devin", "--title", "T", "--thread", THREAD)
        self.assertEqual(again["linked"], out["external"])
        _, again = self.ext("add", "--agent", "devin", "--title", "T", "--pr", "acme/app#1")
        self.assertEqual(again["linked"], out["external"])
        self.assertEqual(len(self.items()), 1)
        self.assertTrue(self.only()["dismissed"])
        _, by = self.board_json()
        self.assertEqual(by, {})  # dismissed never renders

    def test_set_changes_and_list_show(self):
        _, out = self.ext("add", "--agent", "devin", "--title", "T", "--thread", THREAD)
        xid = out["external"]
        self.ext("set", xid, "--title", " New title ", "--session", "https://devin.example/session/1",
                 "--pr", "acme/app#7", "--pr", "acme/app#7")
        x = self.only()
        self.assertEqual((x["title"], x["session"], x["prs"]), ("New title", "https://devin.example/session/1",
                                                               ["acme/app#7"]))
        self.assertEqual(self.run_f("external", "set", xid, "--by", "dispatcher")[0], 2)  # nothing to change
        self.assertEqual(self.run_f("external", "set", "x-nope", "--close", "--by", "dispatcher")[0], 2)
        _, ls = self.foundry("external", "list")
        self.assertEqual([i["id"] for i in ls], [xid])
        self.ext("set", xid, "--close")
        self.assertEqual(self.foundry("external", "list")[1], [])
        self.assertEqual(len(self.foundry("external", "list", "--all")[1]), 1)
        self.assertEqual(self.foundry("external", "show", xid)[1]["title"], "New title")


class Activity(Base):
    def setUp(self):
        super().setUp()
        _, out = self.ext("add", "--agent", "devin", "--title", "T", "--thread", THREAD)
        self.xid = out["external"]

    def touch(self, at, **kw):
        args = ["touch", self.xid, "--at", at]
        for k, v in kw.items():
            args += [f"--{k.replace('_', '-')}", v]
        return self.ext(*args)

    def test_activity_is_monotonic_and_an_older_touch_changes_nothing_else(self):
        self.touch(T0, waiting_on="owner", summary="Opened a draft PR")
        self.touch("2026-11-18T08:00:00+09:00", waiting_on="reviewer", summary="Older note")
        x = self.only()
        self.assertEqual((x["last_activity"], x["waiting_on"], x["summary"]), (T0, "owner", "Opened a draft PR"))
        self.touch("1795061530.355009", waiting_on="agent")  # a Slack ts, far in the future of the fixed clock
        self.assertEqual(self.only()["waiting_on"], "agent")
        self.assertTrue(self.only()["last_activity"].startswith("2026-"))
        self.assertEqual(self.run_f("external", "touch", self.xid, "--at", "yesterday", "--by", "dispatcher")[0], 2)

    def test_summary_is_one_line_without_pronouns(self):
        for s in ("", "x" * 121, "She opened a draft PR", "彼は PR を出した"):
            rc, _, err = self.run_f("external", "touch", self.xid, "--at", T0, "--summary", s, "--by", "dispatcher")
            self.assertEqual(rc, 2, s)
        self.assertEqual(len(self.ops("external.activity")), 0)

    def test_newer_activity_reopens_a_closed_item_but_never_a_dismissed_one(self):
        self.touch(T0)
        self.ext("set", self.xid, "--close")  # closed at the fixed clock, 10:00
        self.touch("2026-11-18T09:30:00+09:00")
        self.assertIsNotNone(self.only()["closed"])
        self.touch("2026-11-18T10:30:00+09:00")
        self.assertIsNone(self.only()["closed"])
        self.ext("set", self.xid, "--close")
        self.ext("set", self.xid, "--dismiss")
        self.touch("2026-11-18T11:30:00+09:00")
        self.assertIsNotNone(self.only()["closed"])


class Writers(Base):
    def test_only_owner_foreman_and_dispatcher_write(self):
        self.new("a")
        for by in ("lead", "shop-boss", "hand"):
            env = {"FOUNDRY_ROLE": by if by != "lead" else "line-lead", "FOUNDRY_UNIT": "a"}
            rc, _, err = self.run_f("external", "add", "--agent", "devin", "--title", "T", "--pr", "acme/app#1",
                                    "--by", by, env=env)
            self.assertEqual(rc, 2, by)
            self.assertIn("refused", err)
        self.assertEqual(self.items(), {})
        for by in ("owner", "foreman", "dispatcher"):
            self.ext("add", "--agent", "devin", "--title", "T", "--pr", f"acme/app#{len(by)}", by=by)
        self.assertEqual(len(self.items()), 3)

    def test_filing_into_a_project_is_the_owners_or_the_foremans(self):
        self.project()
        rc, _, err = self.run_f("external", "add", "--agent", "devin", "--title", "T", "--pr", "acme/app#1",
                                "--project", "p1", "--by", "dispatcher")
        self.assertEqual(rc, 2)
        self.assertIn("owner's or the foreman's", err)
        _, out = self.ext("add", "--agent", "devin", "--title", "T", "--pr", "acme/app#1")
        xid = out["external"]
        rc, _, err = self.run_f("external", "set", xid, "--project", "p1", "--by", "dispatcher")
        self.assertEqual(rc, 2)
        self.assertIsNone(self.only()["project"])
        rc, _, err = self.run_f("external", "set", xid, "--project", "nope", "--by", "foreman")
        self.assertEqual(rc, 2)
        self.assertIn("unknown project nope", err)
        self.ext("set", xid, "--project", "p1", by="foreman")
        self.assertEqual(self.only()["project"], "p1")
        self.ext("set", xid, "--no-project", by="owner")
        self.assertIsNone(self.only()["project"])
        self.assertEqual(self.run_f("external", "set", xid, "--no-project", "--by", "dispatcher")[0], 2)


class SlackQuery(Base):
    def test_no_agent_with_slack_ids_gives_a_note(self):
        self.write_prefs({})
        _, out = self.foundry("external", "slack-query")
        self.assertEqual(out["queries"], [])
        self.assertIn("external.agents.<name>.slack_ids", out["note"])

    def test_queries_per_bot_and_the_open_threads_to_reread(self):
        with open(os.path.join(self.dir, "config.json"), "w") as f:
            json.dump({"owner_slack_user_id": "U0000000001"}, f)
        _, a = self.ext("add", "--agent", "devin", "--title", "T", "--thread", THREAD)
        _, b = self.ext("add", "--agent", "devin", "--title", "Done", "--pr", "acme/app#1")
        self.ext("set", b["external"], "--close")
        _, out = self.foundry("external", "slack-query")
        self.assertEqual(out["tool"], "slack_search_public")
        self.assertEqual(out["after"], "2026-11-04")
        self.assertEqual(out["queries"], [{"agent": "devin", "query": "from:<@U0000000001> <@U0000000002> after:2026-11-04"}])
        self.assertEqual(out["threads"], [{"xid": a["external"], "channel": "C0000000001", "ts": PARENT_TS}])
        self.write_prefs({"external": {"slack_private": True, "scan_days": 7,
                                       "agents": {"devin": {"slack_ids": ["U0000000002"]}}}})
        _, out = self.foundry("external", "slack-query")
        self.assertEqual((out["tool"], out["after"]), ("slack_search_public_and_private", "2026-11-11"))

    def test_no_owner_id_is_refused(self):
        rc, _, err = self.run_f("external", "slack-query")
        self.assertEqual(rc, 2)
        self.assertIn("owner_slack_user_id", err)


class Scan(Base):
    def put(self, found=(), views=None, intake=False):
        data = {SEARCH: list(found)}
        data.update({f"acme/app#{n}": v for n, v in (views or {}).items()})
        if intake:
            data.update(intake)
        self.gh(data)

    def test_the_first_scan_seeds_then_new_prs_are_proposed(self):
        self.put([row(1)])
        _, out = self.foundry("external", "scan")
        self.assertEqual((out["seeded"], out["proposed"]), (1, []))
        self.assertEqual(self.items(), {})
        self.put([row(1), row(2, "Add retries")], {2: view()})
        _, out = self.foundry("external", "scan")
        self.assertEqual((out["proposed"], out["refreshed"], out["closed"]), (["acme/app#2"], 0, []))
        x = self.only()
        self.assertEqual((x["agent"], x["project"], x["by"], x["title"], x["prs"], x["threads"]),
                         ("devin", None, "watch-scan", "Add retries", ["acme/app#2"], []))
        self.assertEqual((x["waiting_on"], x["pr_state"]["acme/app#2"]["review"]), ("reviewer", "REVIEW_REQUIRED"))
        _, out = self.foundry("external", "scan")
        self.assertEqual((out["proposed"], out["refreshed"]), ([], 0))
        self.assertEqual(len(self.items()), 1)

    def test_refresh_follows_review_state_and_closes_when_every_pr_is_done(self):
        self.put([])
        self.foundry("external", "scan")
        self.put([row(2)], {2: view()})
        self.foundry("external", "scan")
        for review, who in (("CHANGES_REQUESTED", "agent"), ("APPROVED", "owner")):
            self.put([row(2)], {2: view(review=review, updated="2026-11-18T01:00:00Z" if who == "agent"
                                        else "2026-11-18T02:00:00Z")})
            _, out = self.foundry("external", "scan")
            self.assertEqual(out["refreshed"], 1, review)
            self.assertEqual(self.only()["waiting_on"], who)
        self.assertEqual(self.only()["last_activity"], "2026-11-18T11:00:00+09:00")
        self.put([row(2)], {2: view(state="MERGED", review="APPROVED", updated="2026-11-18T03:00:00Z",
                                    merged="2026-11-18T03:00:00Z")})
        _, out = self.foundry("external", "scan")
        self.assertEqual(out["closed"], [self.only()["id"]])
        self.assertIsNotNone(self.only()["closed"])
        n = len(self.journal())
        self.foundry("external", "scan")
        self.assertEqual([r["op"] for r in self.journal()[n:]], ["external.scan"])  # a closed item is not re-read

    def test_a_finished_pr_closes_the_item_even_after_thread_talk_and_new_talk_reopens_it(self):
        _, out = self.ext("add", "--agent", "devin", "--title", "T", "--thread", THREAD, "--pr", "acme/app#2")
        self.ext("touch", out["external"], "--at", "2026-11-18T09:00:00+09:00")  # later than the merge below
        self.put([], {2: view(state="MERGED", review="APPROVED", updated="2026-11-17T00:00:00Z",
                              merged="2026-11-17T00:00:00Z")})
        _, out2 = self.foundry("external", "scan")
        self.assertEqual(out2["closed"], [out["external"]])  # otherwise it would sit open and stale for good
        self.assertIsNotNone(self.only()["closed"])
        self.ext("touch", out["external"], "--at", "2099-01-01T00:00:00+09:00")
        self.assertIsNone(self.only()["closed"])

    def test_prs_held_by_intake_or_a_unit_are_skipped_whichever_came_first(self):
        self.put([])
        self.foundry("external", "scan")
        self.foundry("intake", "add", "--source", "github", "--ref", "acme/app#2", "--kind", "review", "--title", "held")
        self.foundry("unit", "new", "--id", "mine", "--title", "Mine", "--pr", "acme/app#4")
        self.ext("add", "--agent", "devin", "--title", "Filed", "--pr", "acme/app#6")  # an item holds it too
        self.put([row(2), row(3), row(4), row(6)], {3: view(), 6: view()})
        _, out = self.foundry("external", "scan")
        self.assertEqual(out["proposed"], ["acme/app#3"])

    def test_an_external_item_does_not_stop_intake_from_proposing_the_same_pr(self):
        self.put([], intake={REVIEWS: [], ISSUES: []})
        self.foundry("intake", "scan")
        self.foundry("external", "scan")
        self.put([row(5)], {5: view()}, intake={REVIEWS: [], ISSUES: []})
        _, out = self.foundry("external", "scan")
        self.assertEqual(out["proposed"], ["acme/app#5"])
        self.put([row(5)], {5: view()}, intake={REVIEWS: [row(5)], ISSUES: []})
        _, out = self.foundry("intake", "scan")
        self.assertEqual([x["ref"] for x in out["proposed"]], ["acme/app#5"])  # intake unchanged
        self.assertTrue(self.snap()["units"][out["proposed"][0]["unit"]])
        _, out = self.foundry("external", "scan")
        self.assertEqual(out["proposed"], [])
        self.assertEqual(len(self.items()), 1)

    def test_the_scan_writes_only_external_records(self):
        before = self.snap()
        n = len(self.journal())
        self.put([])
        self.foundry("external", "scan")
        self.put([row(2)], {2: view()})
        self.foundry("external", "scan")
        self.put([row(2)], {2: view(state="MERGED", review="APPROVED", merged="2026-11-18T01:00:00Z")})
        self.foundry("external", "scan")
        recs = self.journal()[n:]
        self.assertTrue(recs and all(r["op"].startswith("external.") for r in recs), [r["op"] for r in recs])
        after = self.snap()
        for key in ("events", "outbox", "units", "decisions", "sends", "cards"):
            self.assertEqual(after.get(key), before.get(key), key)

    def test_no_logins_and_unreadable_search(self):
        self.write_prefs({})
        _, out = self.foundry("external", "scan")
        self.assertIn("external.agents.<name>.github_logins", out["note"])
        self.assertEqual(out["proposed"], [])
        self.write_prefs({"external": {"agents": {"devin": {"github_logins": ["example-bot[bot]"]}}}})
        self.gh({})
        _, out = self.foundry("external", "scan")
        self.assertEqual(out["unread"], ["devin"])
        self.assertIsNone(self.snap()["externals_scan"]["seeded"])  # nothing seen is not "seeded"

    def test_a_rate_pause_skips_the_scan(self):
        import datetime as dt
        import watch
        self.put([row(1)])
        old = os.environ.get("FOUNDRY_STATE_DIR")
        os.environ["FOUNDRY_STATE_DIR"] = self.dir
        os.environ["FAKE_GH_DATA"] = self.env["FAKE_GH_DATA"]
        watch.RATE["until"] = dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5)

        def restore():
            watch.RATE["until"] = None
            os.environ.pop("FAKE_GH_DATA", None)
            if old is None:
                os.environ.pop("FOUNDRY_STATE_DIR", None)
            else:
                os.environ["FOUNDRY_STATE_DIR"] = old
        self.addCleanup(restore)
        import externals
        out = externals.scan()
        self.assertIn("paused_until", out)
        self.assertEqual(out["proposed"], [])
        self.assertEqual(self.ops(), [])
        watch.RATE["until"] = None
        out = externals.scan()
        self.assertEqual(out["seeded"], 1)  # the same call runs once the pause is over


class BoardBlocks(Base):
    def setUp(self):
        super().setUp()
        self.new("a", at="2026-11-18T09:00:00+09:00")
        self.project("p1")

    def add(self, title, *src, project=None, agent="devin"):
        _, out = self.ext("add", "--agent", agent, "--title", title, *src)
        if project:
            self.ext("set", out["external"], "--project", project, by="foreman")
        return out["external"]

    def test_a_project_with_only_externals_is_shown_with_every_field(self):
        xid = self.add("Fix the login", "--thread", THREAD, "--pr", "acme/app#1", "--pr", "acme/other#2", project="p1")
        self.ext("touch", xid, "--at", "2026-11-18T09:30:00+09:00", "--waiting-on", "reviewer",
                 "--summary", "Opened a PR and asked for review")
        self.ext("set", xid, "--session", "https://devin.example/session/1")
        m, by = self.board_json()
        b = by["p1"]
        self.assertEqual((b["units"], b["complete"], b["collapsed"]), ([], False, False))
        self.assertRegex(b["summary"], r"1$")
        (e,) = b["externals"]
        self.assertEqual(e, {"id": xid, "agent": "devin", "title": "Fix the login", "thread_url": THREAD,
                             "prs": ["acme/app#1", "acme/other#2"], "session": "https://devin.example/session/1",
                             "waiting_on": "reviewer", "who_ko": "리뷰어", "summary": "Opened a PR and asked for review",
                             "last_activity": "2026-11-18T09:30:00+09:00", "stale": False, "closed": False})
        self.assertEqual(b["updated"], "2026-11-18T10:00:00+09:00")  # the item's own update at the fixed clock

    def test_other_shows_open_unfiled_externals_only(self):
        self.foundry("unit", "set", "a", "--status", "done", "--by", "owner")
        _, by = self.board_json()
        self.assertNotIn("_other", by)
        x = self.add("Loose", "--pr", "acme/app#3")
        gone = self.add("Finished", "--pr", "acme/app#4")
        self.ext("set", gone, "--close")
        _, by = self.board_json()
        self.assertEqual([e["id"] for e in by["_other"]["externals"]], [x])
        self.assertEqual((by["_other"]["units"], by["_other"]["complete"]), ([], False))
        self.ext("set", x, "--dismiss")
        _, by = self.board_json()
        self.assertNotIn("_other", by)

    def test_an_open_external_keeps_a_project_from_completing(self):
        self.foundry("project", "add", "p1", "a", *FM)
        self.foundry("unit", "set", "a", "--status", "done", "--by", "owner")
        _, by = self.board_json()
        self.assertTrue(by["p1"]["complete"])
        xid = self.add("Still running", "--pr", "acme/app#1", project="p1")
        _, by = self.board_json()
        self.assertFalse(by["p1"]["complete"])
        self.ext("set", xid, "--close")
        m, by = self.board_json()
        self.assertTrue(by["p1"]["complete"])
        self.assertEqual([e["closed"] for e in by["p1"]["externals"]], [True])  # a finished block keeps its items
        self.ext("set", xid, "--reopen")
        self.foundry("project", "set", "p1", "--close", *FM)
        _, by = self.board_json()
        self.assertTrue(by["p1"]["complete"])  # closed by hand wins over an open external

    def test_open_first_latest_activity_first_closed_after(self):
        old = self.add("Old", "--pr", "acme/app#1", project="p1")
        new = self.add("New", "--pr", "acme/app#2", project="p1")
        done = self.add("Done", "--pr", "acme/app#3", project="p1")
        self.ext("touch", old, "--at", "2026-11-17T09:00:00+09:00")
        self.ext("touch", new, "--at", "2026-11-18T09:00:00+09:00")
        self.ext("touch", done, "--at", "2026-11-18T09:30:00+09:00")
        self.ext("set", done, "--close")
        _, by = self.board_json()
        self.assertEqual([e["id"] for e in by["p1"]["externals"]], [new, old, done])

    def test_stale_is_computed_at_render_from_the_last_activity(self):
        old = self.add("Old", "--thread", THREAD, project="p1")
        fresh = self.add("Fresh", "--pr", "acme/app#2", project="p1")
        shut = self.add("Shut", "--pr", "acme/app#3", project="p1")
        self.ext("touch", old, "--at", "2026-11-14T09:00:00+09:00")
        self.ext("touch", fresh, "--at", "2026-11-18T09:00:00+09:00")
        self.ext("touch", shut, "--at", "2026-11-01T09:00:00+09:00")
        self.ext("set", shut, "--close")
        _, by = self.board_json()
        self.assertEqual({e["id"]: e["stale"] for e in by["p1"]["externals"]}, {old: True, fresh: False, shut: False})
        self.write_prefs({"external": {"stale_days": 10}})
        _, by = self.board_json()
        self.assertFalse(any(e["stale"] for e in by["p1"]["externals"]))

    def test_repo_filter_keeps_externals_with_a_pr_in_that_repo(self):
        mine = self.add("Mine", "--pr", "acme/app#1", project="p1")
        self.add("Other repo", "--pr", "acme/other#2", project="p1")
        self.add("No PR", "--thread", THREAD, project="p1")
        _, by = self.board_json("--repo", "acme/app")
        self.assertEqual([e["id"] for e in by["p1"]["externals"]], [mine])
        _, by = self.board_json("--repo", "all")
        self.assertEqual(len(by["p1"]["externals"]), 3)

    def test_text_and_html_rows(self):
        xid = self.add("Fix the login", "--thread", THREAD, "--pr", "acme/app#1", project="p1")
        self.ext("touch", xid, "--at", "2026-11-14T09:00:00+09:00", "--waiting-on", "owner", "--summary", "Waiting for a look")
        _, text = self.foundry("board")
        block = text.split("\n## P1")[1].split("\n## ")[0]
        self.assertRegex(block, r"\[외부 · devin\] Fix the login — 오너 4d 오래됨")
        self.assertIn("Waiting for a look", block)
        _, path = self.foundry("board", "--format", "html")
        with open(path.strip()) as f:
            page = f.read().split("id=tab-project")[1].split("id=tab-pr")[0]
        for s in ("class='badge'>외부 · devin", f"href='{THREAD}'", "acme/app#1", "오너", "오래됨", "Waiting for a look"):
            self.assertIn(s, page)
        self.write_prefs({"ui": {"language": "en"}})
        _, text = self.foundry("board")
        self.assertIn("[External · devin] Fix the login — owner 4d stale", text)


class BlockedRefs(Base):
    def test_a_blocker_that_is_a_decision_card_is_listed_once_in_any_language(self):
        for uid in "abcd":
            self.new(uid, at=f"2026-11-18T09:0{'abcd'.index(uid)}:00+09:00")
        self.project("p1")
        self.foundry("project", "add", "p1", "a", "c", *FM)
        self.foundry("decide", "open", "--id", "d-1", "--unit", "a", "--key", "a:rollout", "--option", "a:go",
                     "--option", "b:hold", "--question", "Roll out?", "--asked-by", "line-lead")
        self.foundry("unit", "block", "c", "--on", "unit:d")
        for lang in ("en", "ja", "ko"):
            self.write_prefs({"ui": {"language": lang}})
            m, by = self.board_json("--view", "status")
            rows = {r["id"]: r for s in m["sections"] for r in s["rows"]}
            va, vc = rows["a"]["view"], rows["c"]["view"]
            self.assertEqual(len(va["blocked"]), len(va["blocked_refs"]), lang)
            self.assertIn("decision:d-1", va["blocked_refs"], lang)
            self.assertIn("unit:d", vc["blocked_refs"], lang)
            self.assertEqual([x for x in by["p1"]["blocked"] if x.startswith("a:")], [], lang)  # the card lists it
            self.assertEqual(len([x for x in by["p1"]["blocked"] if x.startswith("c:")]), 1, lang)
            self.assertEqual(len(by["p1"]["decisions"]), 1, lang)


class Defaults(unittest.TestCase):
    def test_shipped_prefs_carry_the_external_block_and_schedule(self):
        with open(os.path.join(tf.ROOT, "defaults", "prefs.json")) as f:
            p = json.load(f)
        self.assertEqual(p["external"], {
            "agents": {"devin": {"slack_ids": [], "github_logins": []},
                       "claude-tag": {"slack_ids": [], "github_logins": []}},
            "stale_days": 3, "scan_days": 14, "slack_private": False})
        s = next(x for x in p["schedules"] if x["name"] == "external-scan")
        self.assertEqual(s["cron"], "45 9-19 * * 1-5")
        self.assertTrue(s["run"].startswith("foundry external scan"))

    def test_prefs_validation_takes_any_agent_name(self):
        sys.path.insert(0, tf.SCRIPTS)
        import prefs
        self.assertEqual(prefs.validate({"external": {"agents": {"other-bot": {"slack_ids": ["U0000000002"]}}}}), [])
        errs = prefs.validate({"external": {"agents": {"x": {"slack_ids": "U1"}}, "stale_days": "3"}})
        self.assertEqual(len(errs), 2, errs)
        self.assertEqual(prefs.validate({"external": {"agents": []}})[0], "external.agents: must be an object")

    def test_every_i18n_key_exists_in_all_languages(self):
        keys = ("project_externals", "external_marker", "external_stale", "external_wait_owner",
                "external_wait_reviewer", "external_wait_agent", "external_wait_none")
        for lang in ("en", "ja", "ko"):
            with open(os.path.join(tf.ROOT, "defaults", "i18n", lang, "board.json"), encoding="utf-8") as f:
                words = json.load(f)
            for k in keys:
                self.assertIn(k, words, (lang, k))
        for lang in ("en", "ja", "ko"):
            with open(os.path.join(tf.ROOT, "defaults", "i18n", lang, "pane.json"), encoding="utf-8") as f:
                words = json.load(f)
            for k in keys[1:]:  # the pane takes the block summary from the model: no count key of its own
                self.assertIn(k, words, (lang, "pane", k))


def load_tests(loader, tests, pattern):
    return unittest.TestSuite(cls(n) for cls in (Sources, Activity, Writers, SlackQuery, Scan, BoardBlocks,
                                                 BlockedRefs, Defaults) for n in sorted(vars(cls))
                              if n.startswith("test_"))
