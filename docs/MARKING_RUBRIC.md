# Marking rubric for quiz answers (blind marking)

You will receive `answers_to_mark.csv`. Each row is one answer to one question, in random
order. You will not know who wrote it or under which condition, and you must not try to
find out. Mark each answer on its own.

For every row, fill the `mark` column with **0, 0.5 or 1**:

| Mark | When |
|---|---|
| **1** | Every idea in `required_ideas` is present and correct, in any wording. |
| **0.5** | At least one required idea is present and correct, but not all; or all are present with a minor error (for example an arithmetic slip with the right method). |
| **0** | No required idea is present, the answer is wrong or contradicts a required idea, or it is blank. |

Rules:

* Judge meaning, not wording. Synonyms and paraphrases count; spelling does not matter.
* Numbers must be right. "Slot 6" for "slot 7" is wrong, even if the reasoning is close.
* A required idea stated negatively must be negative in the answer: "Dijkstra must **not**
  be used" is not met by "Dijkstra must be used".
* Extra correct information neither adds nor removes marks; a clearly wrong extra claim
  that contradicts a required idea makes that idea count as missing.
* Use the `model_answer` as a guide to what is correct, not as the only acceptable wording.
* When unsure between two marks, choose the lower one and move on. Do not discuss
  individual answers with the other marker until both have finished.

Two markers should mark the whole file independently (`--marker M1`, `--marker M2`).
The analysis averages them and reports agreement with the automatic marker.
