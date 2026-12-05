"""Every tunable constant in one place.

Section references (§) point to the team's internal design document. Values marked
PROPOSED are starting values to be revisited after pilot data (docs/STATUS_AND_NEXT_STEPS.md).
"""
import os
from pathlib import Path

# --------------------------------------------------------------------------- paths
PROJECT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_DIR / "data"
RECORDINGS_DIR = DATA_DIR / "recordings"     # real OpenViBE recordings only
SYNTHETIC_DIR = DATA_DIR / "synthetic"       # generated demo signals (eeg_learning/synth.py), never study data
MATERIALS_DIR = DATA_DIR / "materials"
DB_PATH = DATA_DIR / "sessions.db"
OUTPUTS_DIR = PROJECT_DIR / "outputs"


def _dotenv(path=PROJECT_DIR / ".env") -> dict:
    """KEY=VALUE lines of the project's .env file (git-ignored), if there is one."""
    if not path.exists():
        return {}
    pairs = (line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines()
             if "=" in line and not line.lstrip().startswith("#"))
    return {k.strip(): v.strip().strip('"\'') for k, v in pairs}


# Researcher PIN (V3-18) for the monitor, study reports and the visit plan (which shows each
# part's condition). Set EEG_RESEARCHER_PIN in the environment or in .env; never in code.
# If it is not set, the app makes a random PIN at start-up and prints it in its console.
# A configured PIN shorter than RESEARCHER_PIN_MIN_LEN is ignored (with a warning). After
# PIN_MAX_FAILURES wrong PINs, every PIN check is refused for PIN_LOCKOUT_S seconds.
RESEARCHER_PIN = os.environ.get("EEG_RESEARCHER_PIN") or _dotenv().get("EEG_RESEARCHER_PIN", "")
RESEARCHER_PIN_MIN_LEN = 6
PIN_MAX_FAILURES = 5
PIN_LOCKOUT_S = 300

# ------------------------------------------------------------- acquisition (§4)
FS = 512                         # Hz, NeuroSky MindWave Mobile 2
COUNTS_TO_UV = (1.8 / 4096) / 2000 * 1e6   # NeuroSky raw count -> microvolts (~0.22)
SERIAL_PORT = "COM4"             # fallback only; the app auto-detects the headset's outgoing Bluetooth port
SERIAL_BAUD = 57600
SOCKET_HOST = "127.0.0.1"        # ThinkGear Connector (only if you use it instead of COM)
SOCKET_PORT = 13854
HEARTBEAT_TIMEOUT_S = 3.0        # no samples for this long -> reconnect
# Connection robustness: reconnect attempts wait RECONNECT_INTERVAL_S, doubling each time up
# to RECONNECT_BACKOFF_MAX_S (1, 2, 4, 8, 10, 10 ... s; 12 attempts ~ 1.5 min in all).
RECONNECT_INTERVAL_S = 1.0
RECONNECT_BACKOFF_MAX_S = 10.0
RECONNECT_MAX_ATTEMPTS = 12
# A dropout: no samples for DROPOUT_PAUSE_AFTER_S (or a read error). The session shows PAUSED
# (reading timer stops, no cards). If the data comes back within DROPOUT_MAX_GAP_S, the
# partial epoch and the classifier's evidence are kept (buffered across the gap); after a
# longer gap they are discarded (M9). Every dropout is logged for the session report.
DROPOUT_PAUSE_AFTER_S = 1.0
DROPOUT_MAX_GAP_S = 3.0
POOR_SIGNAL_THRESHOLD = 50       # ThinkGear poorSignal 0=good .. 200=no contact (OPEN #14)
# Hybrid batch (4 Dec 2026), Part 3: store NeuroSky's own eSense Attention / Meditation (0-100, ~1 Hz,
# a proprietary index) with each epoch, for an offline comparison with our features. Only the live
# headset sources deliver them; the 12 OpenViBE recordings hold raw samples only. Default True
# (it only stores what the headset sends; nothing in the system uses the values).
ESENSE_CAPTURE = True

# ---------------------------------------------------------- processing (§5)
BANDPASS = (0.5, 40.0)
FILTER_ORDER = 4
LINE_FREQ = 50                   # mains notch (India: 50 Hz); set None to disable
EPOCH_SECONDS = 4
HOP_SECONDS = 2                  # 50 % overlap -> a state update every 2 s
# Welch PSD from 1 s Hann segments (50 % overlap). Short segments let a blink or movement
# bump be cut out of the spectrum without throwing away the whole 4 s epoch (changed 3 Dec;
# was 2 s segments). Frequency resolution stays 1 Hz - four bins in the theta band.
WELCH_NPERSEG = 512
WELCH_NOVERLAP = 256
EDGE_S = 0.25                    # ignore filter edge transients at both ends of an epoch
# Large slow deflections at Fp1 - blinks, eye/head movement, electrode shifts (on one
# channel these cannot be told apart) - add power below 8 Hz and fake "overload".
# Any 1 s segment where the 0.5-6 Hz signal exceeds this is left out of the spectrum.
# FROZEN 4 Dec 2026 by development tuning (python -m eeg_learning.tune, docs/TUNING_SPLIT.md):
# 40 uV (was 60). Chosen on the 4 TUNING recordings only, by the rule in tune.py; it costs
# 6-10 points of accepted epochs (eyes-open 93 -> 87 %, reading 92 -> 82 %). Recordings of
# unknown provenance: to be confirmed on the validation recordings.
SLOW_ARTIFACT_UV = 40.0
SLOW_ARTIFACT_PAD_S = 0.1        # widen each detected bump by this much on both sides
MIN_CLEAN_SEGMENTS = 2           # an epoch needs at least this many clean 1 s segments
BANDS = {"theta": (4.0, 8.0), "alpha": (8.0, 13.0), "beta": (13.0, 30.0)}
DELTA_BAND = (1.0, 4.0)          # not a classifier feature: used only by TAR_DELTA_REGRESSION
# V3-1 option: blinks and eye movement that survive the segment mask add 1-4 Hz power that
# spills into theta. When True, the slope of log TAR on log delta power is fitted on the
# calibration reference phase and TAR is corrected by it before classification:
# TAR_adj = TAR * (delta / delta_ref) ** -slope. Off by default.
# FROZEN 4 Dec 2026 by development tuning: True (was False). Without it, TAR followed the kept-
# segment amplitude (Spearman 0.61 on the tuning tasks; 0.01 with it) and eyes-closed rest came
# out OPTIMAL 16 % of the time (0 % with it). To be confirmed on the validation recordings.
TAR_DELTA_REGRESSION = True
# Peak-to-peak amplitude (after band-pass) above which a 1 s segment is left out
# (muscle, large movement). Set from the recorded data (OPEN #13).
ARTIFACT_P2P_UV = 150.0
# Hybrid batch, Part 1.1 - attention cues from the same detector (stored with every epoch):
# a slow (0.5-6 Hz) excursion above SLOW_ARTIFACT_UV lasting at most BLINK_MAX_S is counted as
# a blink; a longer one as movement. A definition from the blink literature (a blink lasts about
# 0.1-0.4 s), fixed before any data was looked at for this purpose and NOT tuned. On one Fp1
# channel a short eye or head jerk can still look like a blink, and a smooth drift slower than the
# 0.5 Hz high-pass leaves only short edge transients that are counted as blinks: blink counts are an estimate.
BLINK_MAX_S = 0.5

# ---------------------------------------------------------- classifier (§6)
FEATURES = ("tar", "tbr", "abr", "eng")
# Validation sessions (app > Validation tab; docs/VALIDATION_PROTOCOL.md): guided blocks with
# a known expected state, used to check and set the thresholds (python -m eeg_learning.validate).
VALIDATION_BLOCKS = {            # block -> expected state (None = reported, not scored)
    "rest_eyes_closed": None,
    "easy_reading": "OPTIMAL",
    "two_back": "OVERLOAD",
    "vigilance": "DISENGAGED",
}
VALIDATION_BLOCK_S = 300
# Short-block pilot validation on team members (docs/VALIDATION_PROTOCOL.md): four 2.5-min
# blocks, each saved as its own labelled recording (OpenViBE-style CSV) in
# VALIDATION_BLOCKS_DIR/<V-id>/, so a Bluetooth dropout loses only the block it hit (that block
# is offered again). The eyes-open and eyes-closed blocks give the person's baseline; the
# live calibration before the blocks is shortened to VALIDATION_SHORT_CALIBRATION_S per phase.
# Hybrid Part 5: VALIDATION_LAPSE_BLOCKS (default True) adds two blocks for the lapse cues: deliberate
# frequent blinking (vs the relaxed blinking of the eyes_open fixation block) and light fidgeting.
# The eyes-closed block checks the eyes_closed cue. Each is 2.5 min and saved separately like the others.
VALIDATION_LAPSE_BLOCKS = True
VALIDATION_SHORT_BLOCKS = (("eyes_open", "rest_eyes_closed", "easy_reading", "two_back")
                           + (("frequent_blinking", "fidgeting") if VALIDATION_LAPSE_BLOCKS else ()))
VALIDATION_SHORT_BLOCK_S = 150
VALIDATION_SHORT_CALIBRATION_S = 60
RAW_DIR = DATA_DIR / "raw"       # raw EEG of validation sessions (float32 counts + timing sidecar)
VALIDATION_BLOCKS_DIR = DATA_DIR / "validation_blocks"   # short-block recordings (git-ignored)

# Calibration: both phases are recorded, but the personal baseline (mean, SD of every
# feature) comes from the READING phase only - the state of interest is reading, and mixing
# in eyes-closed rest inflated the SDs so much that real data rarely crossed a threshold.
# The same BaselineCalibrator is used live (producer) and offline (offline.py, synth.py).
CALIBRATION_REFERENCE_PHASE = "easy_reading"
MIN_CLEAN_EPOCHS_PER_PHASE = 15  # of ~59 per 2-min phase; fewer -> recalibrate (check contact)
# Recordings that stand in for the two calibration phases in demo replay, synth.py and the
# offline analysis - one list, so all three use the same personal baseline (V3-14).
BASELINE_RECORDINGS = (("eyes_closed", "eyes_closed2.csv"), ("easy_reading", "eyes_open2.csv"))
CALIBRATION_PHASES = (           # (key, seconds, instruction shown to the learner)
    ("eyes_closed", 120, "Close your eyes, relax and stay still."),
    ("easy_reading", 120, "Read the easy passage at a comfortable pace."),
)
OVERLOAD_ENTRY_SD = 1.0          # TAR > mu + 1.0 sd
# DISENGAGED: engagement index beta/(alpha+theta) below mu - 0.5 sd while TAR is not in the
# overload range (overload is checked first). Using beta keeps it separate from OVERLOAD, which
# is theta-driven - the original TBR+ABR rule shared theta with OVERLOAD and fired on 1 of ~370
# clean epochs in the recordings. Confirm it fires during a deliberately boring task in the pilot.
DISENGAGED_ENTRY_SD = 0.5        # eng < mu - 0.5 sd
OPTIMAL_ENTRY_SD = 0.5           # TAR and TBR < mu + 0.5 sd
OPTIMAL_ALPHA_SD = 1.0           # ... and ABR < mu + 1 sd: high alpha (e.g. eyes closed) is not "focused"
EXIT_OFFSET_SD = 0.75            # hysteresis mode: exit needs value < entry - 0.75 sd, i.e. stricter
                                 # than OPTIMAL entry (mu + 0.5 sd) - at 0.5 the exit gate had no effect
# How a state is decided. "window" (default): features are measured every 2 s, but the
# state is decided from the last 30 s together - see classifier._update_window. This stops
# the state flickering (the old per-epoch hysteresis changed state 1-3 times a minute on the
# recordings and reached BREAK after ~10 s). "hysteresis" restores the original §6.4 rules.
STATE_DECISION = "window"
STATE_WINDOW_S = 30              # decision window
STATE_MAJORITY = 0.6             # share of clean epochs in the window a state needs
MIN_DWELL_S = 30                 # a confirmed state lasts at least this long
# Documented alternative (item 14): STATE_WINDOW_S = 16, STATE_MAJORITY = 0.5, MIN_DWELL_S = 16 -
# a state change is confirmed after ~16 s instead of ~30 s, at the cost of more changes per
# minute. Compare both offline:  python -m eeg_learning.offline --window 16 --majority 0.5 --dwell 16
BREAK_AFTER_S = 120              # OVERLOAD/DISENGAGED this long -> BREAK
BREAK_MAX_S = 180                # a BREAK ends after this long even if the signal stays noisy
# --- original per-epoch hysteresis, used only when STATE_DECISION = "hysteresis"
ENTER_UNPRODUCTIVE_EPOCHS = 2    # OVERLOAD / DISENGAGED
EXIT_UNPRODUCTIVE_EPOCHS = 2
ENTER_OPTIMAL_EPOCHS = 4
BREAK_EPOCHS = 3                 # sustained OVERLOAD/DISENGAGED after confirmation
# Four states as designed: OPTIMAL / OVERLOAD / DISENGAGED / BREAK. Set False for the
# three-state fallback (OPTIMAL / OVERLOAD / BREAK) if the pilot shows DISENGAGED never fires.
ENABLE_DISENGAGED = True
# V3-3: state held before the first confirmed decision, and after a BREAK times out. "UNKNOWN"
# (default since 4 Dec 2026): OPTIMAL must be confirmed by a window majority like any other
# state, and the UNKNOWN -> OPTIMAL confirmation does not trigger a quiz (the quiz timer still
# runs). "OPTIMAL" restores the old assumption that a learner is focused until shown otherwise.
START_STATE = "UNKNOWN"
# M2: epochs recorded while a card or a break is on screen are stored with on_screen = 1.
# The learner is answering or resting, not reading, so by default they count as rejected
# epochs for state confirmation (time still runs, e.g. for the BREAK timeout) and are left
# out of the study analysis. False = treat them like any other epoch (the old behaviour).
EXCLUDE_ON_SCREEN_EPOCHS = True
# Two-state mode: OPTIMAL vs NOT_OPTIMAL (+ BREAK after BREAK_AFTER_S of NOT_OPTIMAL, with the
# same BREAK_MAX_S timeout). Any clean epoch that fails the OPTIMAL rule is NOT_OPTIMAL, so
# ENABLE_DISENGAGED and the OVERLOAD/DISENGAGED split are not used. For when the pilot shows
# OVERLOAD and DISENGAGED do not separate on one Fp1 channel. Off by default.
TWO_STATE_MODE = False

# ---------------------------------------------------------- hybrid layer (4 Dec 2026, docs/HYBRID_LOG.md)
# Part 1.2 - attention-lapse detector (eeg_learning/attention.py): eyes closed, blink rate well
# above the person's reading baseline, movement bursts, signal lost - over a rolling window.
# LAPSE_DETECTION only computes and logs the cues (every epoch, cue_log); cards: LAPSE_CARDS.
LAPSE_DETECTION = True
LAPSE_WINDOW_S = 30              # = STATE_WINDOW_S; not tuned
LAPSE_MAJORITY = 0.6             # = STATE_MAJORITY: share of the window a cause must hold in; not tuned
# FROZEN 4 Dec 2026 by development tuning (python -m eeg_learning.tune_cues; rule committed in
# 63866f5 before the run; TUNING recordings only; grid: outputs/tuning/lapse_grid.csv). Each value is
# the most sensitive one keeping its cause at <= 5 % of the epochs of every eyes-open/task TUNING file.
# Recordings of unknown provenance: provisional until the validation blocks (Part 5) confirm them.
LAPSE_EYES_CLOSED_Z = 0.5        # eyes closed: alpha/beta z vs the reading baseline. Weak: the eyes-closed
                                 # TUNING recording is flagged in only 19.4 % of its epochs at this value
LAPSE_MOVEMENT_SHARE = 0.8       # share of 1 s segments lost to movement / muscle in the window
LAPSE_BLINK_FACTOR = 4.0         # blink rate above this multiple of the reading-phase rate. The 5 % budget
                                 # could NOT be met (reading_task 17.6 % even at 4x, the largest value tried)
# Which lapse causes may trigger a card (Part 1.4, LAPSE_CARDS). blink_rate is left out because it
# failed its false-alarm budget on TUNING (decided 4 Dec 2026 from TUNING results, before any
# hold-out run); it is still detected and logged. signal_lost never triggers a card.
LAPSE_CARD_CAUSES = ("eyes_closed", "movement")
# Part 1.4 - lapse cards in the Adaptive condition (default ON; Random and Control unaffected: Random
# is yoked to the Adaptive cards, Control gets none). eyes_closed / drowsy -> a break card, which is
# also the check-in (the learner can decline it and go on); movement or blinking -> a flashcard (a
# short re-engagement prompt). Cards obey MIN_GAP_S, the cap and POST_INTERVENTION_SUPPRESS_S like
# any other. While a signal_lost lapse holds, EEG-based cards (state and lapse) are held back.
LAPSE_CARDS = True
LAPSE_TO_TYPE = {"eyes_closed": "break", "movement": "flashcard", "blink_rate": "flashcard"}
# Part 2.2-2.3 - behaviour-driven cards in the Adaptive condition (eeg_learning/behaviour.py; default
# ON, Adaptive only). Card precedence: EEG state change > EEG lapse > behaviour rule > quiz timer;
# while contact is poor only the EEG-based cards wait. Cut-offs are relative to the learner's own
# session; the values below are design choices, NOT tuned (no recording has behaviour data).
BEHAVIOUR_POLICY = True
BEHAVIOUR_MIN_HISTORY = 2        # other answered quizzes (or interaction gaps) before slow/fast/idle is judged
BEHAVIOUR_REPEATED_MISSES = 2    # misses on one concept (wrong quiz or missed flashcard) -> flashcard on it
BEHAVIOUR_WRONG_STREAK = 2       # wrong quiz answers in a row (any concepts) -> explanation of the last one (4 Dec)
BEHAVIOUR_IDLE_FACTOR = 3.0      # idle: no interaction for 3 x the learner's median gap ...
BEHAVIOUR_IDLE_MIN_S = 120       # ... and at least 2 min (reading a section can be silent for a while)
# Part 4 - within-session trend detector (attention.TrendDetector), OFF by default. The feature
# ("tar": log TAR as classified, or "eci": the eyes-closed index) is standardised by the learner's
# own first TREND_REF_S seconds of reading; its least-squares slope over the last TREND_WINDOW_S
# (computed once TREND_MIN_SPAN_S of data follow the reference) is flagged when |slope| exceeds
# TREND_SLOPE_SD_PER_MIN for TREND_MIN_S. It only flags (cue_log); it triggers no card.
# The recordings are 1.5-5 min long, so the detector can hardly be tuned or evaluated on them.
TREND_DETECTION = False
TREND_FEATURE = "tar"
TREND_REF_S = 60
TREND_WINDOW_S = 180
TREND_MIN_SPAN_S = 60
TREND_MIN_S = 30
# FROZEN 4 Dec 2026 (tune_cues.py, TUNING only): 0.5, the smallest value tried - nothing was flagged at
# any value, but only 2 of the 4 TUNING recordings are long enough to give any slope (25 epochs in all),
# so this is barely tuned. outputs/tuning/trend_grid.csv
TREND_SLOPE_SD_PER_MIN = 0.5

# ---------------------------------------------------------- interventions (§7)
MIN_GAP_S = 120                  # at least 2 min of reading between any two cards
HARD_MIN_GAP_S = 120             # same 2 min for overload/break cards too: no faster exception (changed 29 Nov)
# M1: for this long after a card closes (answered, dismissed or timed out) no new card is
# started - neither state-triggered nor timer/random. Transitions are NOT ignored: a state
# change in this window stays pending and is served afterwards if the state still holds (OPEN #19).
POST_INTERVENTION_SUPPRESS_S = 20
MAX_INTERVENTIONS_PER_SESSION = 6   # per 15-min part: cards take at most ~1/4 of the reading time
DEMO_MAX_INTERVENTIONS = 12      # interactive Demo tab only (4 Dec), so late lapse cards still show; study unchanged
INTERVENTION_TIMEOUT_S = 180     # INTERVENING -> STREAMING if no response (OPEN #26)
BREAK_SECONDS = 180
# Quiz timer (Adaptive): a learner who simply stays focused still gets a quiz this often.
# The EEG adjusts timing (no timer quiz during OVERLOAD/DISENGAGED/BREAK; state-triggered
# cards come first) and difficulty (easier within EASIER_AFTER_S of an unproductive state).
QUIZ_EVERY_S = 240
EASIER_AFTER_S = 120
# Random condition is yoked to a previous participant's Adaptive part (same card count,
# times and types). Until one exists, a seeded schedule with this many cards is used.
RANDOM_DEFAULT_COUNT = 4

# Participants in a study visit never see their own cognitive state or session report:
# seeing it is feedback, i.e. an intervention, which would confound adaptive vs random.
# The researcher watches it on /monitor instead. Demo sessions (setup > Demo) show everything.
SHOW_STATE_PANEL_IN_DEMO = True
READING_MINUTES = 15                 # fixed time-on-task per study part (accepted pauses and dropouts excluded)
REUSE_BASELINE_WITHIN_VISIT = True   # calibrate once per visit; parts 2 and 3 reuse part 1's baseline
# v2 N7: a baseline is reused only from the same participant and only if its session started
# less than this long ago (one visit is ~1.5 h); otherwise the part calibrates again.
BASELINE_MAX_AGE_MIN = 120
MIN_RETENTION_DELAY_H = 40           # the retention quiz is refused (409) sooner than this after a part

# ---------------------------------------------------------- LLM (§7.3)
LLM_PROVIDER = "gemini"              # "gemini" (GEMINI_API_KEY) or "claude" (ANTHROPIC_API_KEY)
# Tried in order; the next is used when one is overloaded/unavailable. Lifecycle checked 4 Dec 2026 on
# Google's deprecations page (aistudio.google.com/docs/deprecations): gemini-3.1-flash-lite is stable, earliest
# shutdown 7 May 2027 (replacement gemini-3.5-flash-lite - switch before then); gemini-3.5-flash is no longer
# served and routes to gemini-3.6-flash, its named replacement. Latency of 3.6-flash NOT measured yet (no key here).
GEMINI_MODELS = ["gemini-3.1-flash-lite", "gemini-3.6-flash"]
CLAUDE_MODEL = "claude-haiku-5-5"    # ~$0.10 / $0.50 per million tokens: the whole study costs well under $1
CLAUDE_EFFORT = "low"                # short, constrained outputs: low effort keeps latency down
CLAUDE_TIMEOUT_S = 20.0
LLM_START_ANOTHER_WITHIN_S = 3.0     # retry / next model only if the first try failed this fast (caps the wait ~13 s)
# M10: one overall deadline for producing a card, across retries and fallback models; past
# it the pre-written card is shown (the late reply is discarded). Per-request timeouts below.
# 22 s (was 20 s, 4 Dec): after a ~10-11 s timeout of the first model there is room for one full
# request to the backup model before the pre-written card is shown.
LLM_DEADLINE_S = 22.0
LLM_TIMEOUT_S = 10.0                 # per Gemini request (Google rejects < 10 s); then the backup model, then the pre-written card
# Output caps. Haiku 5.5 thinks by default and its thinking counts against max_tokens, so a small cap could
# cut the JSON off (-> fallback card). A cap is a ceiling, not a cost: outputs here are a few hundred tokens.
CLAUDE_MAX_TOKENS = 16000
GEMINI_MAX_OUTPUT_TOKENS = 4096      # Gemini runs with "minimal" thinking
USE_PREGENERATED_CACHE = False       # True = serve from data/materials/<id>/pregenerated.json
