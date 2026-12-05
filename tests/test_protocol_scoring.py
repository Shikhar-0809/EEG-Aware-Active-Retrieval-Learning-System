"""Counterbalancing and answer-scoring rules that the study results depend on."""
import unittest
from collections import Counter

from eeg_learning.learning import score_answer
from eeg_learning.protocol import CONDITIONS, READINGS, participant_number, plan


class ProtocolTests(unittest.TestCase):
    def test_yoke_partner_is_earlier_and_read_the_same_text(self):
        """V3-17: every Random part has a fixed earlier partner whose Adaptive part used the same reading."""
        from eeg_learning.protocol import yoke_partner
        self.assertEqual([yoke_partner(n) for n in (1, 2)], [None, None])
        for n in range(3, 61):
            m = yoke_partner(n)
            self.assertLess(m, n)
            self.assertEqual(dict(plan(m))["adaptive"], dict(plan(n))["random"])

    def test_every_block_of_six_is_balanced(self):
        for start in (1, 7, 13):
            cond_pos, read_pos, pairs, orders = Counter(), Counter(), Counter(), set()
            for n in range(start, start + 6):
                p = plan(n)
                self.assertEqual(sorted(c for c, _ in p), sorted(CONDITIONS))
                self.assertEqual(sorted(r for _, r in p), sorted(READINGS))
                orders.add(tuple(c for c, _ in p))
                for pos, (c, r) in enumerate(p):
                    cond_pos[c, pos] += 1
                    read_pos[r, pos] += 1
                    pairs[c, r] += 1
            self.assertEqual(set(cond_pos.values()), {2})
            self.assertEqual(set(read_pos.values()), {2})
            self.assertEqual(set(pairs.values()), {2})
            self.assertEqual(len(orders), 6, "all six condition orders used")

    def test_participant_ids(self):
        for text in ("P07", "p7", "7", " P007 "):
            self.assertEqual(participant_number(text), 7)
        for bad in ("", "P0", "abc", "DEMO-P01"):
            with self.assertRaises(ValueError):
                participant_number(bad)


class ScoringTests(unittest.TestCase):
    def test_numbers_must_match(self):
        self.assertEqual(score_answer("slot 7", ["slot 7"]), 1.0)
        self.assertEqual(score_answer("slot 6", ["slot 7"]), 0.0)
        self.assertEqual(score_answer("it lands in slot seven", ["slot 7"]), 1.0)

    def test_number_letter_tokens(self):
        self.assertEqual(score_answer("at most 2n in total", ["at most 2n"]), 1.0)
        self.assertEqual(score_answer("at most 3n in total", ["at most 2n"]), 0.0)

    def test_vertex_names(self):
        req = ["C is finished next", "smallest dist value"]
        self.assertEqual(score_answer("C is finished next, it has the smallest dist value", req), 1.0)
        self.assertEqual(score_answer("B is finished next, it has the smallest dist value", req), 0.5)
        self.assertEqual(score_answer("c is finished next since smallest dist value", req), 1.0)

    def test_negation_mismatch_in_either_direction_is_a_miss(self):
        """V3-12: "not slot 7" no longer earns the mark for "slot 7"; correct negative answers still pass."""
        self.assertEqual(score_answer("not slot 7", ["slot 7"]), 0.0)
        self.assertEqual(score_answer("it is never slot 7", ["slot 7"]), 0.0)
        self.assertEqual(score_answer("slot 7", ["slot 7"]), 1.0)
        # a negation in another clause of a correct answer does not count against it
        self.assertEqual(score_answer("slot 7, not slot 6", ["slot 7"]), 1.0)
        self.assertEqual(score_answer("it goes to slot 7 because slot 6 is not free", ["slot 7"]), 1.0)
        neg = ["must not be used with negative weights"]
        self.assertEqual(score_answer("it can't be used when weights are negative", neg), 1.0)
        self.assertEqual(score_answer("it must be used with negative weights", neg), 0.0)
        self.assertEqual(score_answer("No: relaxation only ever lowers a distance or leaves it unchanged.",
                                      ["only lowers or leaves unchanged"]), 1.0)

    def test_plural_and_singular_match(self):
        self.assertEqual(score_answer("there are 8 slots", ["8 slot"]), 1.0)
        self.assertEqual(score_answer("8 slot", ["there are 8 slots"]), 1.0)
        self.assertEqual(score_answer("both hashes collide", ["hash collides"]), 1.0)
        self.assertEqual(score_answer("two keys", ["key"]), 1.0)
        self.assertEqual(score_answer("the classes", ["class"]), 1.0)

    def test_partial_and_empty(self):
        req = ["slot depends on m", "key moves to a different slot"]
        self.assertEqual(score_answer("the slot depends on m", req), 0.5)
        self.assertEqual(score_answer("", req), 0.0)
        self.assertEqual(score_answer("no idea", req), 0.0)


if __name__ == "__main__":
    unittest.main()
