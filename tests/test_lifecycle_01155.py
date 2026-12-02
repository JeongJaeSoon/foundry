"""0.1.155: a release unit that covers a PR another unit holds learns the PR's release tag from the stream's
pr.released record, so the prod approve check and `foundry release tag` see the release tag."""

import sys

import test_foundry as tf

sys.path.insert(0, tf.SCRIPTS)
import gitpolicy  # noqa: E402

TAG = "side-rel-20261202180123"


class CoveringReleaseUnit(tf.Base):
    def setUp(self):
        super().setUp()
        self.foundry("unit", "new", "--id", "holder", "--title", "Holder")
        self.record("pr.state", unit="holder", repo="o/r", number=760, state="MERGED")
        self.foundry("unit", "new", "--id", "rel", "--title", "Release")
        self.record("release.unit", id="rel", repo="o/r", prs=["o/r#759", "o/r#760"], procedure="p", dev_app="core")

    def rel(self):
        return self.snap()["units"]["rel"]

    def test_stream_record_on_the_holder_reaches_the_release_unit(self):
        self.record("pr.released", unit="holder", repo="o/r", number=760, tag=TAG)
        self.assertEqual(self.rel()["release"]["released"], {"o/r#760": TAG})
        self.assertIn(TAG, gitpolicy.release_tags(self.rel()))

    def test_dev_deploy_of_the_release_tag_completes_the_dev_stage_either_order(self):
        self.record("deploy.done", unit="rel", app="side", env="dev", tag=TAG)
        self.assertIsNone(self.rel()["release"]["dev_deployed"])  # tag not known as this release's yet
        self.record("pr.released", unit="holder", repo="o/r", number=760, tag=TAG)
        self.assertEqual(self.rel()["release"]["dev_deployed"], TAG)

    def test_dev_deploy_after_the_tag(self):
        self.record("pr.released", unit="holder", repo="o/r", number=760, tag=TAG)
        self.record("deploy.done", unit="rel", app="side", env="dev", tag=TAG)
        self.assertEqual(self.rel()["release"]["dev_deployed"], TAG)

    def test_another_apps_unrelated_dev_tag_does_not_count(self):
        self.record("pr.released", unit="holder", repo="o/r", number=760, tag=TAG)
        self.record("deploy.done", unit="rel", app="other", env="dev", tag="other-rel-20261202000000")
        self.assertIsNone(self.rel()["release"]["dev_deployed"])

    def test_a_corrected_record_is_not_overwritten_by_the_stream(self):
        self.record("pr.released", unit="rel", repo="o/r", number=760, tag="fixed-rel-1", corrected=True)
        self.record("pr.released", unit="holder", repo="o/r", number=760, tag=TAG)
        self.assertEqual(self.rel()["release"]["released"]["o/r#760"], "fixed-rel-1")
