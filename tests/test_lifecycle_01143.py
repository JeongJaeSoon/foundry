"""0.1.143: review asks follow the owner's line layout, and an outbox text filed from a file keeps its line breaks."""

import os
import sys
import unittest

import test_foundry as tf

sys.path.insert(0, tf.SCRIPTS)
import outbox  # noqa: E402

ASK = ("<@U0FAKEREV01>\n\nn8n の通知先を移す変更のレビューをお願いします\n（dev の Secret の 1 値だけを差し替えています）\n"
       "github.com/example-org/infra/pull/12\n\n:robot_face: Claude Code が作成")


class ReviewAskLayout(tf.Base):
    def setUp(self):
        super().setUp()
        self.foundry("unit", "new", "--id", "alpha", "--title", "Alpha", "--repo", "app")

    def write(self, text):
        path = os.path.join(self.dir, "ask.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def add(self, *how, ok=(0,)):
        return self.foundry("outbox", "add", "alpha", "--channel", "C0123456789", "--kind", "review-ask",
                            "--pr", "example-org/infra#12", "--to", "U0FAKEREV01", *how, ok=ok)

    def test_a_text_file_keeps_every_line_break(self):
        _, out = self.add("--text-file", self.write(ASK + "\n\n"))
        items = self.foundry("outbox", "list")[1]
        self.assertEqual([o["text"] for o in items], [ASK])  # trailing blank lines trimmed, inner ones kept
        self.assertEqual(items[0]["oid"], out["oid"])

    def test_text_and_text_file_are_one_or_the_other(self):
        self.add("--text", "x", "--text-file", self.write(ASK), ok=(2,))
        self.add("--text-file", self.write("\n \n"), ok=(1, 2))  # an empty file is refused
        self.assertEqual(self.foundry("outbox", "list")[1], [])

    def test_the_batch_says_the_layout(self):
        self.add("--text-file", self.write(ASK))
        (batch,) = self.foundry("outbox", "batches")[1]
        self.assertIn(outbox.REVIEW_ASK_LAYOUT, batch["how"])
        self.assertTrue(outbox.REVIEW_ASK_LAYOUT.startswith("<@reviewer>\n\n<ask in one line>\n(<what changed"))
        self.assertIn("<what it does> : " + outbox.PR_LINK, outbox.REVIEW_ASK_LAYOUT)
        self.assertIn("|https://github.com/<owner>/<repo>/pull/<n>>", outbox.PR_LINK)  # a link showing the full URL  # several PRs: no bullets
        self.assertIn("keep every line break", outbox.REVIEW_ASK_LAYOUT)
        with open(os.path.join(tf.ROOT, "agents", "dispatcher.md"), encoding="utf-8") as f:
            self.assertIn("Never fold those lines into one", f.read())


if __name__ == "__main__":
    unittest.main()
