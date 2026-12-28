"""0.1.205: the status view splits 팀 대기 by what a unit waits for (board.lanes: 진행 중, 오늘 할 일, 리뷰·다른 팀 대기, 날짜 예약)
and shows 보류 apart from 대기열, the same in the text board, board.html and the pane's model. Display only: sections,
counts and unit statuses stay. The PR line's parts add up to its total, and a merge seen late keeps GitHub's time."""

import json
import os
import sys
import unittest
from unittest import mock

from test_foundry import SCRIPTS, Base

sys.path.insert(0, SCRIPTS)
import board  # noqa: E402
import factory  # noqa: E402
import foundrylib as cl  # noqa: E402
import views  # noqa: E402

NOW = "2026-11-18T10:00:00+09:00"
TODAY, LATE_TODAY = "2026-11-18T15:30:00+09:00", "2026-11-18T23:59:00+09:00"
MIDNIGHT, NEXT = "2026-11-19T00:00:00+09:00", "2026-11-25T09:00:00+09:00"
REVIEW = ("pr-review", "example-org/x#1", None)


def time(until):
    return ("time", None, until)


class Lanes(Base):
    CREW = False

    def setUp(self):
        super().setUp()
        self.journal = [{"ts": "2026-11-18T09:50:00+09:00", "op": "foreman.state", "alive": True}]
        p = mock.patch.dict(os.environ, FOUNDRY_NOW=NOW)
        p.start()
        self.addCleanup(p.stop)

    def add(self, op, **kw):
        self.journal.append({"ts": "2026-11-18T09:00:00+09:00", "op": op, **kw})

    def unit(self, uid, *waits, status="waiting_others", session=None):
        self.add("unit.new", id=uid, title=uid)
        if session:
            self.add("session.launch", name=f"lead-{uid}", unit=uid, role="line-lead", bg_id=uid)
            self.add("session.state", name=f"lead-{uid}", state=session)
        for i, (kind, ref, until) in enumerate(waits):
            self.add("wait.add", id=uid, wid=f"w{i}", kind=kind, ref=ref, until=until, note=f"note {uid} {i}")
        self.add("unit.status", id=uid, status=status)

    def model(self):
        return board.model(cl.replay(self.journal))

    def lanes(self, m=None):
        return {uid: x["key"] for x in (m or self.model())["lanes"] for uid in x["units"]}

    def test_each_rule(self):
        self.unit("run", status="in_progress")
        self.unit("today", time(TODAY))
        self.unit("window", ("deploy-window", None, TODAY))
        self.unit("overdue", time("2026-11-17T09:00:00+09:00"))
        self.unit("review", REVIEW)
        self.unit("team", ("team", "infra", NEXT))
        self.unit("team-today", ("team", "infra", TODAY))
        self.unit("later", time(NEXT))
        self.unit("deploy-ref", ("deploy-window", "deploy:app@prod", None))
        self.unit("no-wait")
        self.unit("unknown", ("fax", "x", None))
        self.unit("ci", ("ci", "example-org/x#1", None))
        self.unit("stuck", status="blocked")
        self.assertEqual(self.lanes(), {
            "run": "in_progress", "today": "due_today", "window": "due_today", "overdue": "due_today",
            "review": "waiting_people", "team": "waiting_people", "team-today": "waiting_people", "later": "dated",
            "deploy-ref": "waiting_people", "no-wait": "waiting_people", "unknown": "waiting_people",
            "ci": "waiting_people", "stuck": "waiting_people"})

    def test_precedence_one_unit_once(self):
        self.unit("working", REVIEW, time(TODAY), session="running")
        self.unit("due-and-review", REVIEW, time(TODAY), time(NEXT))
        self.unit("review-and-later", REVIEW, time(NEXT))
        m = self.model()
        self.assertEqual(self.lanes(m), {"working": "in_progress", "due-and-review": "due_today",
                                         "review-and-later": "waiting_people"})
        self.assertEqual(sum(len(x["units"]) for x in m["lanes"]), 3)

    def test_only_a_running_turn_is_working_and_only_while_the_stream_collects(self):
        for state in ("idle", "launching", "stopped", "lost", "done"):
            self.unit(state, time(NEXT), session=state)
        self.unit("busy", time(NEXT), session="running")
        got = self.lanes()
        self.assertEqual(got.pop("busy"), "in_progress")
        self.assertEqual(set(got.values()), {"dated"})
        self.add("foreman.state", alive=False)  # nobody refreshes the session states: they may be old
        self.assertEqual(self.lanes()["busy"], "dated")

    def test_idle_working_is_not_a_running_turn(self):
        import launcher
        self.assertEqual(launcher.classify({"status": "idle", "state": "working"})[0], "idle")
        self.assertEqual(launcher.classify({"status": "busy", "state": "working"})[0], "running")

    def test_midnight_in_the_owners_zone(self):
        self.unit("tonight", time(LATE_TODAY))
        self.unit("midnight", time(MIDNIGHT))
        self.unit("utc", time("2026-11-18T15:30:00+00:00"))  # 00:30 on the 19th in the owner's zone
        self.assertEqual(self.lanes(), {"tonight": "due_today", "midnight": "dated", "utc": "dated"})
        with mock.patch.dict(os.environ, FOUNDRY_NOW=MIDNIGHT):
            self.journal[0]["ts"] = "2026-11-18T23:50:00+09:00"
            self.assertEqual(set(self.lanes().values()), {"due_today"})

    def test_sorted_by_date_and_the_date_is_shown(self):
        self.unit("b", time("2026-11-18T18:00:00+09:00"))
        self.unit("a", time(NEXT), time("2026-11-18T11:00:00+09:00"))
        self.unit("d", time(NEXT))
        self.unit("c", time(MIDNIGHT))
        lanes = {x["key"]: x for x in self.model()["lanes"]}
        self.assertEqual((lanes["due_today"]["units"], lanes["due_today"]["when"]),
                         (["a", "b"], {"a": "11:00", "b": "18:00"}))
        self.assertEqual((lanes["dated"]["units"], lanes["dated"]["when"]),
                         (["c", "d"], {"c": "11-19 00:00", "d": "11-25 09:00"}))

    def test_parked_apart_from_a_queued_or_held_unit(self):
        self.unit("parked", status="parked")
        self.unit("next", status="queue")
        self.unit("held", status="queue")
        self.add("launch.held", id="held", reason="max_concurrent reached")  # it waits for a slot, nobody paused it
        m = self.model()
        self.assertEqual(self.lanes(m), {"parked": "parked", "next": "queue", "held": "queue"})
        self.assertEqual(m["counts"]["queue"], 3)

    def test_a_finished_unit_with_a_pr_recorded_open_is_not_open_work(self):
        self.unit("fin", REVIEW, status="done", session="running")
        self.add("pr.opened", unit="fin", repo="example-org/x", number=1)
        m = self.model()
        self.assertEqual(self.lanes(m), {"fin": "done"})
        text = board.text_of(m)
        self.assertIn("완료 · PR #1 열려 있음", text)
        self.assertEqual(m["counts"]["waiting_others"], 1)  # the section, and so the archive rule, stays

    def test_sections_and_counts_stay_and_no_unit_is_lost(self):
        self.unit("run", status="in_progress")
        self.unit("busy", REVIEW, session="running")
        self.unit("today", time(TODAY))
        self.unit("later", time(NEXT))
        self.unit("parked", status="parked")
        self.unit("ask", status="waiting_owner")
        self.unit("fin", status="done")
        self.unit("gone", status="cancelled")
        m = self.model()
        self.assertEqual([s["key"] for s in m["sections"]], list(board.SECTION_KEYS))
        self.assertEqual(m["summary"]["counts"], {"in_progress": 1, "waiting_owner": 1, "waiting_others": 3, "queue": 1,
                                                  "release_wait": 0, "released": 0, "done": 1, "cancelled": 1})
        self.assertEqual(sorted(uid for x in m["lanes"] for uid in x["units"]),
                         sorted(r["id"] for s in m["sections"] for r in s["rows"]))
        self.assertEqual(m["summary"]["lanes"], {x["key"]: x["count"] for x in m["lanes"]})
        self.assertEqual(sum(m["summary"]["lanes"].values()), sum(m["summary"]["counts"].values()))

    def test_text_html_and_model_agree_in_each_language(self):
        self.unit("run", status="in_progress")
        self.unit("today", time(NEXT), REVIEW, time(TODAY))
        self.unit("review", REVIEW)
        self.unit("later", time(NEXT))
        self.unit("parked", status="parked")
        want = {"ko": ["진행 중", "오늘 할 일", "리뷰·다른 팀 대기", "날짜 예약", "보류"],
                "ja": ["進行中", "今日やること", "レビュー・他チーム待ち", "後日の予定", "保留"],
                "en": ["In progress", "Due today", "Review · other teams", "Scheduled", "On hold"]}
        import i18n
        for lang, labels in want.items():
            with mock.patch.object(i18n, "lang", return_value=lang):
                m = self.model()
                text, page = board.text_of(m), board.html_of(m)
            shown = [x["label"] for x in m["lanes"] if x["units"]]
            self.assertEqual(shown, labels)
            band = text.splitlines()[1]
            for x in m["lanes"]:
                self.assertIn(f"## {x['label']} ({x['count']})", text)
                self.assertIn(f"<section class='{x['key']}'><h2>{x['label']} <span>{x['count']}</span>", page)
                if x["key"] != "waiting_owner":
                    self.assertIn(f"{x['label']} {x['count']}", band)
            for shown_at in ("15:30 · pr-review example-org/x#1 · note today 2", "11-25 09:00 · note later 0"):
                self.assertIn(shown_at, text)
                self.assertIn(shown_at, page)
        self.assertNotIn("팀 대기 (", board.text_of(self.model()).replace("다른 팀 대기 (", ""))

    def test_a_repo_filter_narrows_the_lanes(self):
        self.unit("a", REVIEW)
        self.unit("b", REVIEW)
        self.add("unit.keys", id="a", pr=["example-org/x#1"])
        m = board.model(cl.replay(self.journal), "status", "example-org/x")
        self.assertEqual(self.lanes(m), {"a": "waiting_people"})


class PrParts(unittest.TestCase):
    def test_the_parts_add_up_to_the_total(self):
        states = ["review", "changes", "approved", "merge-wait", "release-wait", "deployed-dev", "deployed-dev",
                  "prod-waiting", "draft", "something-new", None]
        c = views.pr_counts([{"state": s} for s in states])
        self.assertEqual(sum(b["n"] for b in c["buckets"]), c["total"])
        self.assertEqual({b["key"]: b["n"] for b in c["buckets"]},
                         {"review": 1, "changes": 1, "merge": 2, "release": 1, "dev": 3, "draft": 1, "other": 2})
        self.assertIn("dev만 배포됨 3", c["text"])


class MergedTime(Base):
    CREW = False

    def pr(self, **kw):
        snap = cl.replay([{"ts": "2026-11-10T09:00:00+09:00", "op": "unit.new", "id": "u", "title": "u"},
                          {"ts": NOW, "op": "pr.state", "unit": "u", "repo": "example-org/x", "number": 1,
                           "state": "MERGED", **kw}])
        return snap, snap["units"]["u"]["prs"][0]

    def test_github_s_merge_time_is_recorded(self):
        snap, p = self.pr(merged_at="2026-11-14T05:36:25Z")
        self.assertEqual(cl.parse_ts(p["merged"]), cl.parse_ts("2026-11-14T14:36:25+09:00"))
        # The handover's changes still name it: they are what foundry learned after the snapshot.
        since = cl.parse_ts("2026-11-18T08:00:00+09:00")
        [row] = factory.pr_changes(snap, {}, since, cl.parse_ts(NOW), {})
        self.assertEqual(row["ref"], "example-org/x#1")

    def test_an_old_record_without_it_keeps_the_time_it_was_seen(self):
        self.assertEqual(self.pr()[1]["merged"], NOW)

    def test_the_reader_asks_github_for_it(self):
        import watch
        import watchers
        self.assertIn("mergedAt", watch.PR_FIELDS)
        pr = watch._view({"state": "MERGED", "mergedAt": "2026-11-14T05:36:25Z"})
        self.assertEqual(watchers.pr_state_record("u", "example-org/x#1", pr)["merged_at"], "2026-11-14T05:36:25Z")


if __name__ == "__main__":
    unittest.main()
