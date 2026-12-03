"""0.1.162: intake unit ids no longer collide. A ref whose slug is longer than the cut keeps a readable prefix plus a
short stable hash of the full ref; a Slack archive URL becomes `slack-<channel>-<ts>`; an id that already belongs to
a unit holding a different intake ref is disambiguated, never attached to."""

import os
import sys
import unittest

import test_foundry as tf

sys.path.insert(0, tf.SCRIPTS)
import foundrylib as cl  # noqa: E402
import intake  # noqa: E402

THREAD_A = "https://example.slack.com/archives/C0123ABCD/p1764800000123456"
THREAD_B = "https://example.slack.com/archives/C0123ABCD/p1764800999654321?thread_ts=1764800000.123456"
LONG_A = "https://example.com/some/very/long/path/that/goes/well/past/forty/characters/item-1"
LONG_B = "https://example.com/some/very/long/path/that/goes/well/past/forty/characters/item-2"


class UnitIds(unittest.TestCase):
    def test_slack_archive_urls_use_channel_and_ts(self):
        self.assertEqual(intake.unit_id_for("slack", THREAD_A), "slack-c0123abcd-p1764800000123456")
        self.assertEqual(intake.unit_id_for("slack", THREAD_B), "slack-c0123abcd-p1764800999654321")

    def test_long_refs_keep_a_prefix_and_a_stable_hash(self):
        a, b = intake.unit_id_for("jira", LONG_A), intake.unit_id_for("jira", LONG_B)
        self.assertNotEqual(a, b)
        self.assertEqual(a, intake.unit_id_for("jira", LONG_A))
        self.assertTrue(a.startswith("jira-https-example-com-some-very-lo"), a)
        for uid in (a, b):
            self.assertIsNone(cl.unit_id_error(uid))

    def test_short_refs_keep_their_old_id(self):
        self.assertEqual(intake.unit_id_for("github", "example-org/app#7"), "github-example-org-app-7")
        self.assertEqual(intake.unit_id_for("jira", "PROJ-12"), "jira-proj-12")


class Collision(tf.Base):
    def add(self, source, ref):
        old = os.environ.get("FOUNDRY_STATE_DIR")
        os.environ["FOUNDRY_STATE_DIR"] = self.dir
        try:
            return intake.add(source, ref, "t", "message")
        finally:
            if old is None:
                os.environ.pop("FOUNDRY_STATE_DIR")
            else:
                os.environ["FOUNDRY_STATE_DIR"] = old

    def test_two_slack_threads_get_two_units(self):
        a, b = self.add("slack", THREAD_A), self.add("slack", THREAD_B)
        self.assertNotEqual(a["unit"], b["unit"])
        self.assertEqual(self.add("slack", THREAD_A)["unit"], a["unit"])  # the same ref again: the same unit

    def test_an_id_taken_by_another_intake_ref_is_disambiguated(self):
        # What an earlier version stored: a cut id for another ref.
        taken = intake.unit_id_for("slack", THREAD_A)
        self.record("unit.new", id=taken, title="older")
        self.record("intake.item", key="slack:https://example.slack.com/archives/C9/p1", source="slack",
                    ref="https://example.slack.com/archives/C9/p1", kind="message", tier="B", unit=taken)
        item = self.add("slack", THREAD_A)
        self.assertNotEqual(item["unit"], taken)
        self.assertTrue(item["unit"].startswith(taken + "-"), item["unit"])
        self.assertEqual(self.snap()["units"][taken]["title"], "older")

    def test_stored_ids_do_not_change(self):
        cut = "slack-https-example-slack-com-archives-c0123abcd"  # a pre-0.1.162 id stored with its item
        self.record("unit.new", id=cut, title="kept")
        self.record("intake.item", key=f"slack:{THREAD_A}", source="slack", ref=THREAD_A, kind="message", tier="B",
                    unit=cut)
        item = self.add("slack", THREAD_A)
        self.assertTrue(item["duplicate"])
        self.assertEqual(item["unit"], cut)


if __name__ == "__main__":
    unittest.main()
