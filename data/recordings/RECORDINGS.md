# Recording inventory

All files: NeuroSky MindWave Mobile 2, one channel (Fp1, left forehead; reference left
earlobe), 512 samples/s, recorded with OpenViBE Acquisition Server + CSV writer. The
`Electrode` column holds raw device counts (x 0.22 = microvolts). Durations below are
measured from the files.

**To be filled in by the team (unknown to the code):** who was recorded (as a code, e.g.
T1 = a team member), the date, and exactly what they were doing. Until this is filled in,
these recordings are pipeline checks only, not evidence that the states are valid.

| File | Length | Used as | What they were doing | Who | Date |
|---|---|---|---|---|---|
| `eyes_closed.csv` | 127 s | calibration: eyes-closed rest | eyes closed, seated (poor contact: 39 % clean epochs) | ? | ? |
| `eyes_closed2.csv` | 130 s | calibration: eyes-closed rest (used by replay) | eyes closed, seated | ? | ? |
| `eyes_open.csv` | 153 s | calibration: reading reference | eyes open - rest or easy reading? | ? | ? |
| `eyes_open2.csv` | 134 s | calibration: reading reference (used by replay) | eyes open - rest or easy reading? | ? | ? |
| `reading_task.csv` | 104 s | task | reading (material?) | ? | ? |
| `reading_task2.csv` | 108 s | task | reading (material?) | ? | ? |
| `retrieval_task.csv` | 142 s | task | answering questions from memory? | ? | ? |
| `retrieval_task2.csv` | 144 s | task | answering questions from memory? | ? | ? |
| `cognitive_tasks/easy_learning/easy_learning_1.csv` | 295 s | task | easy learning material (what?) | ? | ? |
| `cognitive_tasks/difficult_learning/difficult_learning_1.csv` | 180 s | task | difficult learning material (what?) | ? | ? |
| `cognitive_tasks/disengagement/disengagement_1.csv` | 149 s | task | an intended disengagement task (what exactly?) | ? | ? |
| `eeg_recording.csv` | 128 s | excluded | unknown | ? | ? |

Generated demo signals are kept separately in `data/synthetic/` and are never real data.

For new recordings made for validation, use the app's Validation tab instead: it labels
each block automatically and stores the raw signal (see `docs/VALIDATION_PROTOCOL.md`).
