"""Checks every study reading in data/materials the same way. Run with the other tests."""
import re
import unittest

from eeg_learning.learning import ConceptLadder, Material, score_answer

FALLBACK_TYPES = ("quiz", "explanation", "flashcard")


def _wrong_number(text: str, marked: set):
    """Same text with every occurrence of the first *marked* number token changed
    ("3" -> "4", "2n" -> "3n"), or None if the text has no marked token."""
    for m in re.finditer(r"[0-9A-Za-z]*\d[0-9A-Za-z]*", text):
        if m.group().lower() in marked:
            bumped = re.sub(r"\d+", lambda d: str(int(d.group()) + 1), m.group())
            return re.sub(rf"(?<![0-9A-Za-z]){re.escape(m.group())}(?![0-9A-Za-z])", bumped, text)
    return None


def _toks(text):
    return {w[:6] for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 3}


def leaking_items(m: Material):
    """V3-11: outcome-test items that one sentence of the reading, or one pre-written practice
    card (fallback quiz, flashcard, explanation), already answers in full by the automatic
    scorer. [(kind, index, question, [sources])]. Outcome items should be transfer questions
    (new numbers or situations), so that neither the text nor a card can be copied as the answer."""
    sentences = [x.strip() for s in m.sections for x in re.split(r"(?<=[.!?])\s+", s["text"]) if x.strip()]
    cards = ([(f"fallback quiz '{c}'", q["question"] + " " + q["answer_key"]) for c, q in m.fallback["quiz"].items()]
             + [(f"flashcard '{c}'", f["front"] + " " + f["back"]) for c, f in m.fallback["flashcard"].items()]
             + [(f"explanation '{c}'", e["explanation"]) for c, e in m.fallback["explanation"].items()])
    sources = [(f"reading: \"{t}\"", t) for t in sentences] + cards
    out = []
    for kind in ("immediate", "retention"):
        for i, q in enumerate(m.quizzes[kind]):
            hits = [name for name, text in sources
                    if score_answer(text, q["required_elements"], q.get("acceptable_variants", [])) >= 1.0]
            if hits:
                out.append((kind, i, q["question"], hits))
    return out


class MaterialTests(unittest.TestCase):
    def test_outcome_items_are_not_answered_by_the_reading_or_a_card(self):
        found = {mid: leaking_items(Material(mid)) for mid in Material.available()}
        self.assertEqual({mid: [f"{k} Q{i + 1}: {q} <- {src}" for k, i, q, src in v] for mid, v in found.items() if v}, {})

    def test_test_questions_are_not_practice_cards(self):
        """Outcome-test questions must not be (near) copies of the practice cards shown during
        reading - otherwise Adaptive and Random participants see test items in advance."""
        for mid in Material.available():
            m = Material(mid)
            cards = [q["question"] for q in m.fallback["quiz"].values()] + [c["front"] for c in m.fallback["flashcard"].values()]
            for kind in ("immediate", "retention"):
                for q in m.quizzes[kind]:
                    a = _toks(q["question"])
                    worst = max(len(a & _toks(c)) / len(a | _toks(c)) for c in cards)
                    self.assertLess(worst, 0.5, f"{mid} {kind}: too close to a practice card: {q['question']}")

    def test_at_least_three_readings(self):
        self.assertGreaterEqual(len(Material.available()), 3, Material.available())

    def test_each_reading(self):
        for mid in Material.available():
            with self.subTest(material=mid):
                m = Material(mid)
                ladder = ConceptLadder(m)
                ids = set(ladder.nodes)
                # structure: every concept taught in exactly one section, DAG edges point at real concepts
                taught = [c for s in m.sections for c in s.get("concepts", [])]
                self.assertEqual(sorted(taught), sorted(ids))
                for cid, node in ladder.nodes.items():
                    for pre in node.get("prerequisites", []):
                        self.assertIn(pre, ids)
                        self.assertLess(ladder.order.index(pre), ladder.order.index(cid), f"{pre} must be taught before {cid}")
                words = sum(len(s["text"].split()) for s in m.sections)
                self.assertTrue(800 <= words <= 1300, f"{mid}: {words} words")
                self.assertEqual(len(m.quizzes["immediate"]), 7)
                self.assertEqual(len(m.quizzes["retention"]), 5)
                # fallback items exist for every concept and type
                for t in FALLBACK_TYPES:
                    self.assertEqual(set(m.fallback[t]), ids, f"{mid} fallback {t}")
                for c, fc in m.fallback["flashcard"].items():
                    self.assertTrue(fc["front"].strip().endswith("?"), c)
                for c, ex in m.fallback["explanation"].items():
                    self.assertEqual(ex["new_terms_introduced"], [], c)
                # every model answer scores full marks; a wrong number does not
                items = m.quizzes["immediate"] + m.quizzes["retention"] + list(m.fallback["quiz"].values())
                for q in items:
                    key = q["answer_key"]
                    self.assertEqual(score_answer(key, q["required_elements"], q.get("acceptable_variants", [])), 1.0,
                                     f"{mid}: model answer does not score 1.0: {q['question']}")
                    self.assertEqual(score_answer("I don't know", q["required_elements"]), 0.0)
                    marked = {t.lower() for e in q["required_elements"] for t in re.findall(r"[0-9A-Za-z]*\d[0-9A-Za-z]*", e)}
                    if marked:
                        wrong = _wrong_number(key, marked)
                        if wrong:
                            self.assertLess(score_answer(wrong, q["required_elements"]), 1.0, f"{mid}: {wrong}")


if __name__ == "__main__":
    unittest.main()
