"""0.1.149: prefs report.language picks the daily report's labels, apart from ui.language."""

import json

import test_report_0152 as lay

KO = json.load(open(lay.base.tf.ROOT + "/defaults/i18n/ko/report.json", encoding="utf-8"))
JA = json.load(open(lay.base.tf.ROOT + "/defaults/i18n/ja/report.json", encoding="utf-8"))


class ReportLanguage(lay.Layout):
    def test_japanese_labels_while_the_ui_stays_korean(self):
        self.foundry("prefs", "set", "ui.language", "ko")
        self.assertIn(f"**{KO['sec_decisions']}**", self.messages()[0])
        self.foundry("prefs", "set", "report.language", "ja")
        parent = self.messages()[0]
        self.assertIn(f"**{JA['sec_decisions']}**", parent)
        self.assertNotIn(KO["sec_decisions"], parent)

    def test_only_known_languages(self):
        self.foundry("prefs", "set", "report.language", "fr", ok=(2,))
