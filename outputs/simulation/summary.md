# Simulated evaluation (seed 0)

Scripted learner on recorded EEG; the real producer and app decision code on a fake clock. Cards are the pre-written ones. Means per run. Random is yoked to the Adaptive run on the same recording. Trigger sources: `n_eeg_triggered` = eeg_state, `n_lapse_*` = eeg_lapse by cause, `n_behaviour_*` = behaviour by rule, `n_timer` = quiz timer, `n_random` = random_schedule. State shares are of clean reading epochs (card/break time excluded); lapse shares are of all task epochs. This tests the intervention logic on development data; it says nothing about learning.

## At each recording's real length (1.5-5 min): the evaluation

| variant | condition | runs | runs_with_a_card | cards | n_eeg_triggered | n_lapse_eyes_closed | n_lapse_movement | n_behaviour_slow_wrong | n_behaviour_repeated_misses | n_behaviour_fast_correct | n_timer | n_random | time_to_first_card_s | OPTIMAL_pct | OVERLOAD_pct | lapse_eyes_closed_pct | lapse_blink_rate_pct |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| native | adaptive | 7 | 5 | 0.71 | 0.43 | 0.14 | 0.0 | 0.0 | 0.0 | 0.0 | 0.14 | 0.0 | 121.7 | 70.94 | 2.99 | 0.61 | 8.59 |
| native | random | 7 | 5 | 0.71 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.71 | 122.2 | 70.94 | 2.99 | 0.61 | 8.59 |
| native | control | 7 | 0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | - | 66.89 | 8.61 | 0.83 | 9.57 |

## Looped to the planned reading length: system/timing test only

A looped run repeats a short real recording (not new data); the seam where it restarts is a jump in the signal that can itself look like a blink or movement. Use these rows only to check that the timing rules hold over 15 minutes, never as evidence about detection.

| variant | condition | runs | runs_with_a_card | cards | n_eeg_triggered | n_lapse_eyes_closed | n_lapse_movement | n_behaviour_slow_wrong | n_behaviour_repeated_misses | n_behaviour_fast_correct | n_timer | n_random | time_to_first_card_s | OPTIMAL_pct | OVERLOAD_pct | lapse_eyes_closed_pct | lapse_blink_rate_pct |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| looped_900s | adaptive | 7 | 7 | 5.29 | 3.57 | 0.43 | 0.0 | 0.14 | 0.14 | 0.0 | 1.0 | 0.0 | 137.07 | 70.51 | 14.66 | 1.11 | 7.7 |
| looped_900s | random | 7 | 7 | 5.29 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 5.29 | 137.57 | 69.71 | 14.66 | 1.11 | 7.7 |
| looped_900s | control | 7 | 0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | - | 72.47 | 14.99 | 0.51 | 9.44 |

## Per run, real length

| recording | set | condition | duration_s | cards | n_eeg_triggered | n_lapse_eyes_closed | n_lapse_movement | n_behaviour_slow_wrong | n_behaviour_repeated_misses | n_behaviour_fast_correct | n_timer | n_random | lapse_eyes_closed_pct | lapse_blink_rate_pct |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| reading_task.csv | tuning | adaptive | 102.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 16.0 |
| reading_task.csv | tuning | random | 102.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 16.0 |
| reading_task.csv | tuning | control | 102.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 16.0 |
| retrieval_task.csv | tuning | adaptive | 140.0 | 1 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 4.3 | 0.0 |
| retrieval_task.csv | tuning | random | 140.0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 4.3 | 0.0 |
| retrieval_task.csv | tuning | control | 140.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 5.8 | 0.0 |
| reading_task2.csv | holdout | adaptive | 106.0 | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0.0 |
| reading_task2.csv | holdout | random | 106.0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0.0 | 0.0 |
| reading_task2.csv | holdout | control | 106.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0.0 |
| retrieval_task2.csv | holdout | adaptive | 142.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0.0 |
| retrieval_task2.csv | holdout | random | 142.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0.0 |
| retrieval_task2.csv | holdout | control | 142.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0.0 |
| cognitive_tasks/easy_learning/easy_learning_1.csv | holdout | adaptive | 292.0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0.0 | 44.1 |
| cognitive_tasks/easy_learning/easy_learning_1.csv | holdout | random | 292.0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0.0 | 44.1 |
| cognitive_tasks/easy_learning/easy_learning_1.csv | holdout | control | 292.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 51.0 |
| cognitive_tasks/difficult_learning/difficult_learning_1.csv | holdout | adaptive | 178.0 | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0.0 |
| cognitive_tasks/difficult_learning/difficult_learning_1.csv | holdout | random | 178.0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0.0 | 0.0 |
| cognitive_tasks/difficult_learning/difficult_learning_1.csv | holdout | control | 178.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0.0 |
| cognitive_tasks/disengagement/disengagement_1.csv | holdout | adaptive | 146.0 | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0.0 |
| cognitive_tasks/disengagement/disengagement_1.csv | holdout | random | 146.0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0.0 | 0.0 |
| cognitive_tasks/disengagement/disengagement_1.csv | holdout | control | 146.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0.0 |

## Per run, looped (system/timing test)

| recording | set | condition | duration_s | cards | n_eeg_triggered | n_lapse_eyes_closed | n_lapse_movement | n_behaviour_slow_wrong | n_behaviour_repeated_misses | n_behaviour_fast_correct | n_timer | n_random | lapse_eyes_closed_pct | lapse_blink_rate_pct |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| reading_task.csv | tuning | adaptive | 898.0 | 6 | 5 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0.2 | 15.8 |
| reading_task.csv | tuning | random | 898.0 | 6 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 6 | 0.2 | 15.8 |
| reading_task.csv | tuning | control | 898.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 16.1 |
| retrieval_task.csv | tuning | adaptive | 898.0 | 6 | 2 | 3 | 0 | 0 | 0 | 0 | 1 | 0 | 7.6 | 0.0 |
| retrieval_task.csv | tuning | random | 898.0 | 6 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 6 | 7.6 | 0.0 |
| retrieval_task.csv | tuning | control | 898.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 3.6 | 0.0 |
| reading_task2.csv | holdout | adaptive | 898.0 | 6 | 6 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0.0 |
| reading_task2.csv | holdout | random | 898.0 | 6 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 6 | 0.0 | 0.0 |
| reading_task2.csv | holdout | control | 898.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0.0 |
| retrieval_task2.csv | holdout | adaptive | 898.0 | 3 | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 0 | 0.0 | 2.2 |
| retrieval_task2.csv | holdout | random | 898.0 | 3 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 0.0 | 2.2 |
| retrieval_task2.csv | holdout | control | 898.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 2.7 |
| cognitive_tasks/easy_learning/easy_learning_1.csv | holdout | adaptive | 898.0 | 4 | 0 | 0 | 0 | 1 | 0 | 0 | 3 | 0 | 0.0 | 35.9 |
| cognitive_tasks/easy_learning/easy_learning_1.csv | holdout | random | 898.0 | 4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 4 | 0.0 | 35.9 |
| cognitive_tasks/easy_learning/easy_learning_1.csv | holdout | control | 898.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 47.3 |
| cognitive_tasks/difficult_learning/difficult_learning_1.csv | holdout | adaptive | 898.0 | 6 | 6 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0.0 |
| cognitive_tasks/difficult_learning/difficult_learning_1.csv | holdout | random | 898.0 | 6 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 6 | 0.0 | 0.0 |
| cognitive_tasks/difficult_learning/difficult_learning_1.csv | holdout | control | 898.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0.0 |
| cognitive_tasks/disengagement/disengagement_1.csv | holdout | adaptive | 898.0 | 6 | 6 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0.0 |
| cognitive_tasks/disengagement/disengagement_1.csv | holdout | random | 898.0 | 6 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 6 | 0.0 | 0.0 |
| cognitive_tasks/disengagement/disengagement_1.csv | holdout | control | 898.0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | 0.0 |
