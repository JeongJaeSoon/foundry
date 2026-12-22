"""0.1.192: views.card_brief says each thing on an open card once: an option's line and the recommendation move from the
question into the option they are about, and a line that matches no option stays a fact."""

import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts"))

import views  # noqa: E402


def card(question, options=(), **kw):
    return views.card_brief({"question": question, "options": [{"key": k, "label": v} for k, v in options], **kw})


class CardBrief(unittest.TestCase):
    def test_options_and_recommendation_leave_the_facts(self):
        b = card("배포할까요?\n- dev 정상\n\n선택지\n- go: 바로 배포\n- hold: 보류. 하루 더 본다\n  - 내일 다시 묻는다\n"
                 "\n- 추천: hold (로그인 확인 전)\n- 막는 것: 배포만", [("go", "prod 배포"), ("hold", "보류")], recommended="hold")
        self.assertEqual(b["question"], "배포할까요?")
        self.assertEqual([x["text"] for x in b["facts"]], ["dev 정상", "막는 것: 배포만"])
        go, hold = b["options"]
        self.assertEqual((go["text"], go["recommended"], go["why"]), ("prod 배포 · 바로 배포", False, None))
        self.assertEqual((hold["text"], hold["notes"], hold["recommended"], hold["why"]),
                         ("보류. 하루 더 본다", ["내일 다시 묻는다"], True, "로그인 확인 전"))

    def test_labelled_options_and_a_paragraph(self):
        b = card("Pick one? 옵션 A: ship it 옵션 B: hold it 추천: A 막는 것: the release", [("A", "ship it"), ("B", "hold it")])
        self.assertEqual([(o["key"], o["text"], o["recommended"]) for o in b["options"]],
                         [("A", "ship it", True), ("B", "hold it", False)])
        self.assertEqual([x["text"] for x in b["facts"]], ["막는 것: the release"])

    def test_nothing_is_lost(self):
        # A recommendation of something that is no option, one against the card's own, and a word that only starts like a key.
        b = card("Q?\n- 추천: later\n- A/B test: done\n- Again: no", [("A", "x")])
        self.assertEqual([x["text"] for x in b["facts"]], ["추천: later", "A/B test: done", "Again: no"])
        b = card("Q?\n- 추천: B", [("A", "x"), ("B", "y")], recommended="A")
        self.assertEqual([x["text"] for x in b["facts"]], ["추천: B"])
        b = card("Q?\n- A: one\n- A: two", [("A", "x")])
        self.assertEqual(([x["text"] for x in b["facts"]], b["options"][0]["text"]), (["A: two"], "x · one"))
        b = card("Q?\n- A: one\n- 추천: A")  # no options on the card: the text is all there is
        self.assertEqual((len(b["facts"]), b["options"]), (2, []))

    def test_card_fields(self):
        b = views.card_brief({"question": "Merge?", "recommended": "A", "reason": "CI green", "options": [
            {"key": "A", "label": "merge", "description": "squash", "preview": "gh pr merge 1", "pros": "fast", "cons": []}]})
        self.assertEqual(b["options"], [{"key": "A", "text": "merge", "notes": ["squash", "gh pr merge 1"], "pros": ["fast"],
                                         "cons": [], "recommended": True, "why": "CI green"}])
        self.assertEqual(views.card_brief({"question": None, "options": None}), {"question": "", "facts": [], "options": []})

    def test_a_tag_of_digits_is_not_a_sha(self):
        self.assertEqual(views.short_sha("app-rel-20260102030405 at 55307c69ee56679f44e4"), "app-rel-20260102030405 at 55307c6")


if __name__ == "__main__":
    unittest.main()
