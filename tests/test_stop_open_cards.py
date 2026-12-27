"""The Stop hook counts a card or ask that was open before the foreman's session last started (a compaction or an
install restarts it, and cards wait for their ask time): a question about one was blocked as "no decision card is
open". With no open card at all, and for a lead without one of its own unit, a question is still blocked."""

from test_foundry import LEAD, ORCH, Base

QUESTION = "카드가 열려 있습니다.\n두 채널 모두 쓸까요?"


class StopCountsOpenCards(Base):
    def setUp(self):
        super().setUp()
        for uid in ("alpha", "beta"):
            self.foundry("unit", "new", "--id", uid, "--title", uid)

    def stop(self, **who):
        return self.hook("Stop", stop_hook_active=False, last_assistant_message=QUESTION, **who)

    def restart(self, source):
        self.env["FOUNDRY_NOW"] = "2026-11-18T18:00:00+09:00"  # later than every card
        self.hook("SessionStart", session_id="S1", source=source, **ORCH)

    def test_an_ask_opened_before_the_session_restarted_counts(self):
        self.foundry("decision", "ask", "--key", "beta:scope", "--unit", "beta", "--question", "어느 채널로 할까요?", ok=(10,))
        for source in ("compact", "resume", "startup"):
            self.restart(source)
            self.assertIsNone(self.stop(**ORCH), source)

    def test_a_card_counts_the_same_way(self):
        self.foundry("decide", "open", "--key", "beta:card", "--unit", "beta", "--question", "어느 채널로 할까요?",
                     "--option", "A:하나", "--option", "B:둘", "--recommend", "A", "--asked-by", "foreman")
        self.restart("compact")
        self.assertIsNone(self.stop(**ORCH))

    def test_an_answered_ask_backs_nothing(self):
        self.restart("compact")
        self.assertIn("no decision card is open", self.stop(**ORCH)["reason"])  # none at all
        self.foundry("decision", "ask", "--key", "beta:scope", "--unit", "beta", "--question", "어느 채널로 할까요?", ok=(10,))
        self.record("decision.answer", key="beta:scope", answer="A", unit="beta", by="owner")
        self.assertIn("no decision card is open", self.stop(**ORCH)["reason"])

    def test_a_lead_needs_an_open_one_of_its_own_unit(self):
        self.start_lead("alpha")
        self.record("unit.note", id="alpha", note="checkpoint")
        self.foundry("decision", "ask", "--key", "beta:scope", "--unit", "beta", "--question", "어느 채널로 할까요?", ok=(10,))
        self.assertIn("no decision card is open for alpha", self.stop(**LEAD)["reason"])
        self.foundry("decision", "ask", "--key", "alpha:scope", "--unit", "alpha", "--question", "범위는요?", ok=(10,))
        out = self.stop(**LEAD)
        self.assertNotIn("no decision card is open", (out or {}).get("reason", ""))
