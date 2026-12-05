"""Study protocol (§12): which condition and reading each participant gets, in which order.

Participant number n (P01 -> 1) fixes a visit of three parts. The plan uses two
orthogonal 3x3 Latin squares (Graeco-Latin square): one for conditions, one for
readings. Rows 0-2 are the squares; rows 3-5 are the same rows in reverse order,
so every block of 6 participants is balanced on:

* condition x position   (each condition appears in each position twice)
* reading x position     (each reading appears in each position twice)
* condition x reading    (each condition is paired with each reading twice)
* sequence direction     (each row is also run backwards)

Recruit in multiples of 6 so the balance holds (§12.2).
"""
from __future__ import annotations

import re
from typing import List, Optional, Tuple

CONDITIONS = ("adaptive", "random", "control")
READINGS = ("hashing", "shortest_paths", "amortised")


def participant_number(pseudonym: str) -> int:
    """'P07' / 'p7' / '7' -> 7."""
    m = re.fullmatch(r"\s*[Pp]?\s*0*(\d+)\s*", pseudonym or "")
    if not m or int(m.group(1)) < 1:
        raise ValueError("Participant ID must look like P01, P02, ... (a number from 1)")
    return int(m.group(1))


def pseudonym_for(n: int) -> str:
    return f"P{n:02d}"


def plan(n: int) -> List[Tuple[str, str]]:
    """[(condition, reading)] for the three parts of participant n's visit."""
    row = (n - 1) % 6
    base, reverse = row % 3, row >= 3
    parts = [(CONDITIONS[(base + pos) % 3], READINGS[(2 * base + pos) % 3]) for pos in range(3)]
    return parts[::-1] if reverse else parts


def yoke_partner(n: int) -> Optional[int]:
    """V3-17: the fixed Adaptive partner of participant n's Random part - the latest earlier
    participant whose Adaptive part used the same reading as n's Random part, so the copied
    card times belong to the same text. With this plan it is n - 2; P01 and P02 have none."""
    reading = dict((c, r) for c, r in plan(n))["random"]
    return max((m for m in range(1, n) if dict((c, r) for c, r in plan(m))["adaptive"] == reading), default=None)
