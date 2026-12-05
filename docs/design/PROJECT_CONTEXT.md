# EEG-Aware Active Retrieval Learning System — Master Project Context

**CPG No. 283 | Thapar Institute of Engineering and Technology, Patiala**
**Mentor: Dr. Rajkumar Tekchandani, Associate Professor, CSED**
**Document version: 1.1 — August 2026**

*Changes in 1.1: added ThinkGear socket protocol and handshake (§4.3); closed the
gap in the classification rules with an INDETERMINATE outcome (§6.3); added the
system-level state machine (§6.7); normalised the concept DAG into a join table
(§9.1); added the class inventory (§9.2) and module layout (§9.3); defined
classifier stability (§12.3).*

---

## 0. How to use this document

This is the single shared context file for the project. If you are an LLM being
given this document, it contains everything currently decided about the system,
the study, and the deliverables. If you are a team member, paste this whole file
into your LLM session before asking it for help with your section.

**Read the status tags carefully. They are not decoration.**

| Tag | Meaning |
|---|---|
| `[DECIDED]` | Agreed by the team. Treat as fixed. Do not redesign around it. |
| `[PROPOSED]` | A reasoned default drafted for the team. Sensible, but nobody has signed off. Can be changed cheaply. |
| `[UNVERIFIED]` | Stated in the design but **not yet confirmed against hardware, data, or literature**. May turn out to be wrong. Do not present as fact in the report without checking. |
| `[OPEN]` | Genuinely undecided. Placeholder. Needs a decision. |

A large share of this document is `[PROPOSED]` or `[UNVERIFIED]`. That is the
honest current state of the project — the design is coherent on paper, but
almost none of it has been tested against a real EEG signal yet. Any section
that ends up in the report as a factual claim needs to be checked first.

---

## 1. Project identity

| Field | Value |
|---|---|
| Title | EEG-Aware Active Retrieval Learning System |
| CPG No. | 283 |
| Degree / Year | BE Third Year, CoSE |
| Department | Computer Science and Engineering, TIET Patiala |
| Mentor | Dr. Rajkumar Tekchandani (Associate Professor) |
| Second Mentor Evaluation | 7–18 August 2026 |
| Panel evaluation / presentation | 22 August 2026 |
| Expected completion | May 2027 |

### Team

| Roll No. | Name |
|---|---|
| 102317082 | Mridul Batra |
| 102203703 | Anmol Kaushal |
| 102317017 | Shikhar Kumar Sanjay |
| 102317232 | Gazal |

### Evaluation history

`[DECIDED]` **Proposal Evaluation:** The project idea was presented and approved
by the panel. Due to time constraints in the session, no specific objectives
were formally recorded and no written feedback was issued.

`[DECIDED]` **Mentor Evaluation I:** Completed. No feedback was received.

**Consequence for the report:** Section 1.7 (Approved Objectives) and Section
5.1 (Work Accomplished) cannot reference formally minuted objectives. Handle
this by stating plainly that the project was approved on initial presentation
without recorded objectives, and discussing progress against the objectives
stated in Section 1.1. Do not invent objectives and present them as
panel-approved.

---

## 2. Problem statement and motivation

### 2.1 The core problem

Learners are poor judges of their own comprehension. The judgement-of-learning
literature consistently shows that subjective fluency — the feeling that
material is being understood — correlates weakly with actual retention. Passive
re-reading feels productive and is a comparatively poor use of study time,
whereas retrieval practice (self-testing) is more effective and feels harder.

This creates a specific failure mode: a learner who is cognitively overloaded
and a learner who has disengaged both look identical from the outside — both are
staring at a page, both are not learning — but they require **opposite**
interventions. The overloaded learner needs the material simplified or broken
down. The disengaged learner needs the material made more demanding or a break.

### 2.2 The gap in existing systems

Existing adaptive learning platforms infer learner state from **behavioural
proxies** — response latency, error rate, time-on-page, click patterns. These
proxies are downstream of the cognitive event: by the time error rate rises, the
learner has already been struggling for some time. The intervention arrives
after the failure rather than before it.

### 2.3 The proposed opportunity

Consumer-grade single-channel EEG (~₹8,000–10,000) has made continuous,
real-time estimation of coarse cognitive state practical outside a laboratory.
If cognitive state can be estimated directly rather than inferred from
behaviour, an adaptive system can intervene at the moment the state changes.

Separately, LLMs have made it practical to **generate** targeted retrieval
practice on demand — a quiz question on the specific paragraph the learner was
reading when overload was detected — rather than selecting from a pre-authored
question bank.

### 2.4 The claimed novelty

`[DECIDED]` The novelty is the **closed loop**, not any individual component.
Neither consumer EEG cognitive state detection nor LLM content generation is
novel in isolation, and the report must not claim otherwise. The contribution
is:

> Physiological state estimation directly triggering LLM-generated retrieval
> practice, in real time, evaluated with delayed recall rather than immediate
> recall alone.

State this claim plainly and defend it as a composition. Overclaiming on the EEG
or the LLM individually is the most likely way to lose credibility at the viva.

---

## 3. System overview

### 3.1 One-paragraph description

A learner wears a NeuroSky MindWave Mobile 2 headset while studying text
material on screen. A background process continuously acquires the raw EEG
signal, filters it, extracts frequency-band power features, and classifies the
learner's cognitive state into one of a small set of states. When the state
indicates overload or disengagement, an intervention engine calls the Claude API
to generate an appropriate response — a simplified explanation, a retrieval
quiz, a flashcard, or a break recommendation — which is presented in a Streamlit
dashboard. All state transitions, interventions, and learner responses are
logged to a SQLite database, which also serves as the inter-process
communication channel. Retention is measured immediately and again after 48
hours.

### 3.2 Architectural layers

```
┌─────────────────────────────────────────────────────────────┐
│ HARDWARE LAYER                                              │
│   NeuroSky MindWave Mobile 2  →  Bluetooth  →  ThinkGear    │
│   Connector (localhost TCP socket, port 13854)              │
└────────────────────────┬────────────────────────────────────┘
                         │ raw EEG stream (512 Hz)
┌────────────────────────▼────────────────────────────────────┐
│ SIGNAL PROCESSING LAYER          [PRODUCER PROCESS]         │
│   EEG Producer → Circular Buffer → Artifact Rejection →     │
│   Bandpass Filter → Epoching → Welch PSD →                  │
│   Feature Extraction → Cognitive State Classifier           │
└────────────────────────┬────────────────────────────────────┘
                         │ writes state + features
┌────────────────────────▼────────────────────────────────────┐
│ PERSISTENCE LAYER (also the IPC boundary)                   │
│   SQLite database in WAL mode                               │
└────────┬───────────────────────────────────┬────────────────┘
         │ polled by                          │ polled by
┌────────▼────────────────────┐   ┌───────────▼────────────────┐
│ ADAPTIVE LEARNING LAYER     │   │ FRONTEND LAYER             │
│   [CONSUMER PROCESS]        │   │   Streamlit Dashboard      │
│   Intervention Engine       │   │   Live state panel         │
│   Concept Ladder            │   │   Quiz / flashcard view    │
│   Spaced Repetition Sched.  │   │   Metacognitive report     │
│   Metacognitive Reporter    │   └────────────────────────────┘
└────────┬────────────────────┘
         │ HTTPS
┌────────▼────────────────────┐
│ EXTERNAL AI SERVICE         │
│   Claude API                │
└─────────────────────────────┘
```

### 3.3 Process model

`[DECIDED]` Two OS-level processes, communicating through the SQLite WAL file:

- **Producer process** — owns the socket connection to ThinkGear, runs the
  signal processing pipeline, writes cognitive state and features to the
  database. Must never block on network I/O to the Claude API, because dropping
  EEG packets corrupts the epoch stream.
- **Consumer / UI process** — runs Streamlit, polls the database for new states,
  triggers interventions, calls the Claude API asynchronously, presents content,
  records learner responses.

**Rationale for the split (needed for Section 3.2 of the report):** the
acquisition loop has a hard real-time constraint (a 512 Hz stream cannot be
paused), while intervention generation involves a network call to the Claude API
with latency measured in seconds. Running both in one process means either the
API call blocks acquisition or the code becomes a tangle of callbacks. Separate
processes with a durable queue between them isolates the real-time path
completely.

**Rationale for SQLite WAL as the IPC mechanism:** WAL mode permits concurrent
readers alongside a single writer without the readers blocking. This gives
process isolation, durability (a crash loses nothing), and the session log — all
from one mechanism, with no additional infrastructure. The alternative
considered was Redis or a message queue, rejected because it adds a service
dependency to a system that must run on a student laptop with no setup.

---

## 4. Hardware and signal acquisition

### 4.1 Device

| Property | Value | Status |
|---|---|---|
| Device | NeuroSky MindWave Mobile 2 | `[DECIDED]` — already procured |
| Channels | 1 (single dry electrode) | `[DECIDED]` |
| Electrode position | Fp1 (left prefrontal), per 10–20 system | `[DECIDED]` |
| Reference | Ear clip (A1) | `[DECIDED]` |
| Sampling rate | 512 Hz | `[DECIDED]` |
| Connection | Bluetooth → ThinkGear Connector → TCP socket on localhost:13854 | `[DECIDED]` |

### 4.2 Raw signal vs. eSense — **CRITICAL UNRESOLVED ITEM**

`[UNVERIFIED]` The MindWave exposes two kinds of output:

1. **Raw EEG samples** at 512 Hz — required for this project, since the entire
   feature extraction pipeline (Welch PSD, band powers, ratios) operates on raw
   samples.
2. **eSense values** — NeuroSky's proprietary "Attention" and "Meditation"
   scores, output at 1 Hz. These are computed by an undisclosed algorithm.

The design assumes raw 512 Hz streaming over the ThinkGear socket. **This has
not been confirmed on the actual device.** Some MindWave configurations and some
SDK wrappers expose only the eSense values and the pre-binned power bands.

**This is the highest-priority item to verify, because the entire signal
processing design depends on it.** Nothing downstream can be validated until
raw streaming is confirmed working.

**If raw access turns out to be unavailable**, the fallback is to use the
device's own pre-computed 8-band power output (delta, theta, low-alpha,
high-alpha, low-beta, high-beta, low-gamma, mid-gamma). The pipeline would then
skip filtering, epoching and PSD, and compute ratios directly from those bands.
This is a materially weaker design — the binning is proprietary and
undocumented — and would need to be disclosed as a limitation in the report.
Assign this verification to whoever has the headset, before anything else.

### 4.3 ThinkGear socket protocol — what actually comes over the wire

`[UNVERIFIED]` The ThinkGear Connector is vendor software that must be **running**
before any Python code can connect. It owns the Bluetooth link and republishes
the stream on a local TCP socket.

| Item | Value | Status |
|---|---|---|
| Host / port | `127.0.0.1:13854` | `[UNVERIFIED]` |
| Transport | Plain TCP | `[UNVERIFIED]` |
| Stream format | Newline-delimited JSON objects, one per line | `[UNVERIFIED]` |

**Critical detail: there is a configuration handshake on connect.** The socket
does not emit raw samples by default. The client must send a JSON configuration
message immediately after connecting, enabling raw output and selecting JSON
format. Something of the shape:

```json
{"enableRawOutput": true, "format": "Json"}
```

**Verify the exact key names and value types against NeuroSky's official
ThinkGear Socket Protocol reference before writing the client.** The keys above
are from memory and may be wrong in detail. What matters is knowing the
handshake exists.

**Why this matters more than it looks.** Open item #1 is "confirm raw 512 Hz
streaming is accessible." If someone connects, sees only `eSense` and
`eegPower` objects arriving at 1 Hz, and concludes raw is unavailable on this
device — that conclusion is very likely wrong. They have probably just not sent
the handshake. **Distinguish "raw is not supported" from "raw was not
enabled" before declaring the fallback path in §4.2.**

Expected object types once connected:

- **Raw sample objects** — one field carrying a single integer sample, arriving
  at ~512 Hz. This is what the pipeline consumes.
- **Summary objects** — arriving at ~1 Hz, carrying `eSense` (attention,
  meditation), `eegPower` (the eight pre-binned bands), and `poorSignalLevel`.
  The pipeline ignores the first two but **does** use `poorSignalLevel` for the
  signal-quality gate in §4.4.

`[OPEN]` Confirm the exact field names for raw samples and signal quality from
the vendor reference, and record them here once verified.

### 4.4 Acquisition parameters

| Parameter | Value | Status |
|---|---|---|
| Circular buffer length | 10 seconds (5120 samples) | `[PROPOSED]` |
| Heartbeat timeout | 3 seconds with no packet → flag disconnection | `[PROPOSED]` |
| Reconnection policy | Auto-retry every 5 s, up to 12 attempts, then abort session | `[PROPOSED]` |
| Poor-signal handling | ThinkGear emits a signal-quality value (0 = good, 200 = no contact). Discard epochs where quality exceeds threshold | `[PROPOSED]` — threshold `[OPEN]` |

---

## 5. Signal processing pipeline

Order of operations, Producer process:

```
1.  Receive raw sample from ThinkGear socket
2.  Append to circular buffer
3.  Check signal quality value → discard epoch if poor contact
4.  EMG / artifact rejection (amplitude threshold)
5.  Butterworth bandpass filter, 0.5–40 Hz
6.  Segment into epochs
7.  Compute Welch PSD per epoch
8.  Extract band powers: theta, alpha, beta
9.  Compute ratios: TAR, TBR, ABR
10. Compare against baseline → classify state
11. Apply hysteresis / dwell-time logic
12. Write state + features to SQLite
```

### 5.1 Parameters

| Parameter | Value | Status | Note |
|---|---|---|---|
| Bandpass | Butterworth, 0.5–40 Hz | `[DECIDED]` | Removes DC drift and line noise; standard for this band range |
| Filter order | 4 | `[PROPOSED]` | |
| Epoch length | 4 seconds | `[DECIDED]` | |
| Epoch overlap | 50% (2 s hop) | `[PROPOSED]` | Gives a state update every 2 s while retaining 4 s of frequency resolution |
| Welch window | Hann | `[PROPOSED]` | |
| Welch segment length | 2 s (1024 samples), 50% overlap | `[PROPOSED]` | |
| Theta band | 4–8 Hz | `[DECIDED]` | |
| Alpha band | 8–13 Hz | `[DECIDED]` | |
| Beta band | 13–30 Hz | `[DECIDED]` | |
| Artifact rejection threshold | `[OPEN]` | | Amplitude cut-off in µV; must be set from observed data, not guessed |

### 5.2 Derived features

- **TAR** — Theta / Alpha ratio
- **TBR** — Theta / Beta ratio
- **ABR** — Alpha / Beta ratio

`[UNVERIFIED]` **What these are claimed to index.** Frontal theta is broadly
associated with working-memory load; alpha with relaxed wakefulness and
(inversely) with attentional engagement; beta with active cognitive processing.
Theta/beta ratio is used in the attention literature. These associations are
drawn primarily from **multi-channel, research-grade** studies.

**How much of this transfers to a single dry Fp1 electrode is an open empirical
question, and it is the single biggest scientific risk in this project.**
Whoever writes Section 2.1.1 must ground every one of these claims in a specific
cited paper, and must check whether that paper used single-channel or
multi-channel recording. Do not carry these associations into the report as
established fact for this hardware.

### 5.3 Alpha personalisation

The Eval I documentation refers to "personalised alpha power". Individual alpha
frequency (IAF) varies meaningfully between people (roughly 8–13 Hz), so a fixed
8–13 Hz window is a compromise.

`[OPEN]` Decide whether to (a) detect each participant's IAF during calibration
and set an individualised alpha window around it, or (b) use the fixed 8–13 Hz
band for everyone and note the simplification as a limitation. Option (b) is
much simpler and is defensible for a coarse four-state classifier; option (a) is
more rigorous and is a good answer to a viva question about individual
differences.

---

## 6. Cognitive state classifier

### 6.1 Approach

`[DECIDED]` **Rule-based, threshold-driven, with per-participant baseline
calibration.** Not a trained ML model.

**Justification, for Section 3.1 and the viva:** training a supervised
classifier requires labelled ground truth for cognitive state, and no such
labels exist here — there is no independent measurement of "this participant was
overloaded at second 340". Constructing labels would require either
experimentally inducing each state (a separate study in itself) or using task
performance as a proxy, which reintroduces exactly the behavioural-proxy lag the
project is arguing against. A rule-based classifier is also fully explainable,
which matters when the whole system's behaviour must be justified to an
examiner.

This is a genuine strength of the design, not a compromise — but expect the
question "why not machine learning?" and answer it with the labelling problem.

### 6.2 States

`[PROPOSED]` — **changed from Mentor Evaluation I, see §6.5**

| State | Meaning | Intervention |
|---|---|---|
| `OPTIMAL` | Engaged, load within productive range | Retrieval quiz |
| `OVERLOAD` | Cognitive load exceeding capacity | Simplified explanation |
| `DISENGAGED` | Attention withdrawn from task | Flashcard / re-engagement |
| `BREAK` | Sustained overload or disengagement | Break recommendation |

### 6.3 Classification rules

`[PROPOSED]` `[UNVERIFIED]` — **the specific numeric thresholds below are
illustrative starting values, not derived from literature or data.** They exist
so there is something concrete to implement and tune against. Every threshold
must be revisited after pilot data. Do not present these numbers in the report
as if they were principled.

```
Let  μ_f, σ_f  = baseline mean and standard deviation of feature f,
                  established during per-participant calibration.

Evaluate in this order. First match wins.

1. BREAK        : OVERLOAD or DISENGAGED sustained for 3 consecutive epochs
2. OVERLOAD     : TAR > μ_TAR + 1.0·σ_TAR
3. DISENGAGED   : TBR > μ_TBR + 1.0·σ_TBR  AND  ABR > μ_ABR + 1.0·σ_ABR
4. OPTIMAL      : TAR < μ_TAR + 0.5·σ_TAR  AND  TBR < μ_TBR + 0.5·σ_TBR
5. INDETERMINATE: none of the above — hold the previous state
```

**The rules above do not partition the feature space, and this is deliberate.**
There is a band between the thresholds — for example TAR at μ + 0.7σ with TBR
low — that matches neither OVERLOAD nor OPTIMAL. Rather than widen the rules
until they meet (which would eliminate the hysteresis margin), the classifier
carries a fifth outcome:

**`INDETERMINATE`** — not a cognitive state and never shown to the learner or
used to trigger an intervention. It means "features are in the transition band;
retain whatever state was last confirmed." On the first epochs of a session,
before any state is confirmed, the held state is `OPTIMAL`.

**For the state chart (Figure 4.6):** `INDETERMINATE` is not drawn as a state.
It is the *absence* of a transition condition — the reason a state persists.
Draw the four cognitive states with guarded transitions between them; epochs
falling in the transition band simply fail every guard, so no transition fires.
This is the cleanest way to render it and it is also literally what the code
does.

**For the class diagram:** the classifier's classify method returns either a
state or a "no change" result. Model it as a nullable return or a dedicated
result type — not as a fifth enum member sitting alongside the four states, or
the enum ends up in the database and the analysis breaks.

**Known weakness — must be resolved with pilot data.** OVERLOAD is defined by
high TAR and DISENGAGED by high TBR. Both ratios have theta in the numerator, so
a general rise in theta power pushes both upward simultaneously. On a
single-channel recording these two states may not separate cleanly, and the
system could label a genuinely overloaded learner as disengaged and then deliver
the opposite intervention — which is precisely the failure the project exists to
fix. Check the confusion between these two states explicitly during piloting; if
they do not separate, the honest response is to reduce to three states
(engaged / not-engaged / break) and report the finding rather than force four.

### 6.4 Hysteresis

`[PROPOSED]` Prevents thrashing between states when a feature hovers near a
threshold. With 2-second epoch hops, an unfiltered classifier could change state
every 2 seconds.

```
Enter OVERLOAD / DISENGAGED : 2 consecutive epochs above threshold
Exit  OVERLOAD / DISENGAGED : 2 consecutive epochs below (threshold − 0.5σ)
Enter OPTIMAL               : 4 consecutive epochs within range
Enter BREAK                 : 3 consecutive epochs in OVERLOAD or DISENGAGED
```

The asymmetric exit threshold (0.5σ below the entry threshold) is the dual-
threshold form of hysteresis — it is deliberately harder to leave a state than
to enter it.

**For the state chart diagram (Figure 4.6):** every transition arrow must be
labelled with both its feature condition and its dwell-time requirement. This is
the diagram a panel will probe hardest, because it is the one that exposes
whether the classifier logic is actually specified or merely gestured at.

### 6.5 Divergence from Mentor Evaluation I — blink detection removed

`[PROPOSED]` The Eval I submission listed **blink detection** and a **fatigue
flag** as pipeline components, with BREAK triggered by detected fatigue.

**Recommendation: drop blink-based fatigue detection.** Blinks appear on a
frontal electrode as large transient deflections, but so do jaw clenches, head
movement, and electrode shift. Discriminating blinks from other artifacts on a
single channel with no EOG reference is unreliable, and a blink-rate-based
fatigue measure built on unreliable detection would be a weak link presented as
a feature. BREAK is redefined above as *sustained* overload or disengagement,
which is measurable from features already being computed.

`[OPEN]` **A camera-based blink detector was raised as an alternative.** It
would work — webcam blink detection via facial landmarks is a solved problem —
but it materially expands the project: a second sensing modality, a second
real-time stream, synchronisation between the two, an additional dependency, and
a new privacy dimension for the ethics protocol (video of participants' faces).
Given the current state of implementation, adding a camera before the EEG path
works at all is very likely to sink both. **Recommendation: note it as future
work in Section 5.4. Do not build it this semester.**

**Action required:** this is a visible change from what was submitted at Eval I.
Tell Dr. Tekchandani before the panel does. A deliberate, justified simplification
presented proactively reads as engineering judgement; the same change discovered
by a panel reads as scope drift.

### 6.6 Baseline calibration protocol

`[PROPOSED]`

| Phase | Duration | Participant task | Purpose |
|---|---|---|---|
| 1 | 2 min | Eyes closed, relaxed, seated | Establishes the high-alpha / low-engagement end of the range |
| 2 | 2 min | Read an easy passage (below study difficulty) | Establishes an engaged, low-load reference |

μ and σ for each feature are computed across the epochs of both phases.

`[OPEN]` **Unresolved concern.** A baseline drawn from *rest* and *easy reading*
contains no high-load reference, so the OVERLOAD threshold is an extrapolation
above the observed range rather than an interpolation within it. Consider adding
a third short calibration phase with a deliberately demanding task — a backward
digit span, an n-back, or a dense unfamiliar passage — to anchor the upper end.
This costs ~2 minutes of session time and makes the OVERLOAD threshold far more
defensible. **Recommended, but not yet decided.**

`[OPEN]` Does calibration need to be repeated at the 48-hour follow-up session?
Electrode placement and skin impedance differ between sessions, so baselines may
not transfer. Likely yes.

---

### 6.7 System state machine — separate from cognitive state

`[PROPOSED]` The panel instruction asks for a state chart of the **overall
system** as well as of significant objects. §6.2–6.4 describe the *cognitive
state* of the learner. That is the significant-object state chart. The system
itself has its own, independent state machine, and it needs its own diagram.

| State | Meaning | Entered from | Exits to |
|---|---|---|---|
| `IDLE` | Application running, no session | start-up, session end | `CONNECTING` |
| `CONNECTING` | Opening ThinkGear socket, handshake, awaiting first packet | `IDLE`, `DISCONNECTED` | `CALIBRATING`, `DISCONNECTED` |
| `CALIBRATING` | Running the two-phase baseline protocol (§6.6) | `CONNECTING` | `STREAMING`, `DISCONNECTED` |
| `STREAMING` | Normal operation — acquiring, classifying, logging | `CALIBRATING`, `INTERVENING`, `PAUSED` | `INTERVENING`, `PAUSED`, `DISCONNECTED`, `ENDING` |
| `INTERVENING` | Intervention generated and displayed, awaiting learner response | `STREAMING` | `STREAMING` |
| `PAUSED` | BREAK accepted by learner; acquisition continues, interventions suppressed | `STREAMING` | `STREAMING` |
| `DISCONNECTED` | Heartbeat timeout or socket loss; retry loop active | any active state | `CONNECTING`, `ENDING` |
| `ENDING` | Flushing writes, generating metacognitive report | `STREAMING`, `DISCONNECTED` | `IDLE` |

Key transition guards:

- `CONNECTING → CALIBRATING` — first valid packet received with acceptable
  signal quality
- `CALIBRATING → STREAMING` — both calibration phases complete and μ, σ computed
  for every feature
- `STREAMING → INTERVENING` — confirmed state transition **and** rate limit
  satisfied (§7.2)
- `INTERVENING → STREAMING` — learner responds, or intervention times out
- any active state `→ DISCONNECTED` — no packet for 3 seconds
- `DISCONNECTED → ENDING` — retry limit exhausted (12 attempts)

**Note for whoever draws this:** classification continues during `INTERVENING`
and `PAUSED` — the producer never stops. What changes is whether the consumer
acts on the result. Open item #19 (whether to suppress classification for N
seconds after an intervention) would add a guard here, so leave room for it.

---

## 7. Intervention engine

### 7.1 Intervention types

| State | Intervention | Content |
|---|---|---|
| `OPTIMAL` | Retrieval quiz | 1–2 questions on recently-read material |
| `OVERLOAD` | Simplified explanation | The current concept restated at lower complexity |
| `DISENGAGED` | Flashcard | Short active-recall prompt to re-engage |
| `BREAK` | Break recommendation | Timed pause suggestion |

### 7.2 Triggering and rate limiting

`[PROPOSED]`

| Rule | Value | Rationale |
|---|---|---|
| Minimum gap between interventions | 2 minutes | Prevents constant interruption |
| Absolute minimum gap | 30 seconds | Hard floor even on rapid state change |
| Trigger condition | Confirmed state transition (post-hysteresis), not raw classification | Avoids acting on transient noise |
| Max interventions per session | `[OPEN]` | |

**Design tension to be aware of:** an intervention is itself a cognitive event.
Presenting a quiz changes the learner's state, which changes the classifier
output, which may trigger another intervention. The rate limit is the only
current mitigation. `[OPEN]` Consider suppressing classification entirely for N
seconds after an intervention is presented, so the system is not reacting to its
own effects.

### 7.3 Claude API integration

| Item | Value | Status |
|---|---|---|
| Provider | Anthropic Claude API | `[DECIDED]` |
| Model | `[OPEN]` — select for latency/cost balance | |
| Call pattern | Asynchronous, from Consumer process only | `[DECIDED]` |
| Timeout | `[OPEN]` | |
| Fallback on failure/timeout | `[OPEN]` — pre-authored generic content, or skip | |
| Data sent | Study material excerpt + concept label + requested intervention type. **Never raw EEG.** | `[DECIDED]` |

`[OPEN]` **Prompt design is not started.** Each intervention type needs a prompt
template producing consistent, parseable output. Requirements: fixed output
schema (JSON) so it can be rendered and scored automatically; a difficulty tag
per generated item; question count bounded; no meta-commentary in the output.

`[OPEN]` **Latency is a real risk to the closed-loop claim.** If generation
takes several seconds, the intervention arrives after the state that triggered
it may have passed. Mitigation to consider: pre-generate likely interventions
for the upcoming section of material during OPTIMAL periods, and cache them.
Measure actual round-trip latency early — this number should appear in the
report's performance requirements rather than an adjective.

---

## 8. Learning intelligence

### 8.1 Concept ladder

`[PROPOSED]` A directed acyclic graph in which nodes are concepts from the study
corpus and edges are prerequisite relationships (`A → B` means A is
prerequisite to B).

Uses:
- Track which concepts the learner has demonstrated understanding of
- When OVERLOAD occurs on concept B, check whether prerequisite A is weak and
  target the intervention at A rather than B
- Constrain quiz generation to concepts the learner has actually reached

Representation: adjacency list, authored manually per reading, stored as JSON.

`[OPEN]` Who authors the concept graphs, and to what granularity? A 2-page
reading might contain 5 concepts or 25 depending on how finely it is cut. This
needs a stated rule, because it directly affects how the system behaves.

### 8.2 Confidence tracking

`[OPEN]` The Eval I task list includes "confidence tracking" but it is
undefined. Decide: is confidence (a) learner self-reported per item, (b) derived
from correctness and response latency, or (c) an SM-2 style ease factor per
concept? Option (c) merges cleanly with §8.3 and is probably the lowest-effort
coherent choice.

### 8.3 Spaced repetition

`[PROPOSED]` SM-2 algorithm. Each concept carries an ease factor, a repetition
count, and a next-review interval. Performance on a retrieval item updates the
ease factor and schedules the next review.

`[OPEN]` **Scope problem that needs resolving.** SM-2 was designed for review
intervals measured in days to months. This study spans a single ~2-hour session
plus one 48-hour follow-up. Within that window, SM-2's scheduling has almost no
room to operate — nearly everything schedules to "review tomorrow", which is
outside the study.

Realistic options:
1. Use SM-2 only for **within-session ordering** — re-present weaker concepts
   sooner, ignoring the day-scale intervals. Effectively a Leitner box.
2. Use a Leitner system outright (3–5 boxes, within-session), which is simpler
   and honest about the timescale.
3. Keep SM-2 as designed but acknowledge in the report that the study duration
   cannot evaluate it, and treat it as implemented-but-unevaluated.

**Recommendation: option 2 for implementation, and be explicit in the report
that day-scale spaced repetition is out of scope for this study's timeframe.**
Claiming SM-2 and then evaluating it over 48 hours would be a soft spot in the
viva.

### 8.4 Metacognitive report

`[PROPOSED]` Generated at session end. Contents: time spent in each cognitive
state, state timeline, interventions delivered and responses, concepts flagged
weak, retrieval accuracy by concept.

---

## 9. Data model

### 9.1 Database schema

`[PROPOSED]` — SQLite, WAL mode. Indicative schema; refine during implementation.

```sql
participants      (participant_id PK, pseudonym, created_at)
sessions          (session_id PK, participant_id FK, condition,
                   material_id, started_at, ended_at, notes)
baselines         (baseline_id PK, session_id FK, feature_name,
                   mean_value, std_value)
eeg_epochs        (epoch_id PK, session_id FK, timestamp,
                   theta_power, alpha_power, beta_power,
                   tar, tbr, abr, signal_quality, artifact_flag)
state_log         (state_id PK, session_id FK, timestamp,
                   state, triggering_feature, feature_value)
interventions     (intervention_id PK, session_id FK, timestamp,
                   trigger_state, intervention_type, concept_id,
                   generated_content, api_latency_ms)
responses         (response_id PK, intervention_id FK, timestamp,
                   learner_answer, correct, response_latency_ms)
concepts          (concept_id PK, material_id, label)
concept_edges     (concept_id FK, prerequisite_id FK)
                   -- one row per edge; the DAG lives here, NOT as a
                   -- delimited column on `concepts`
concept_state     (participant_id FK, concept_id FK, ease_factor,
                   repetitions, last_reviewed)
quiz_results      (quiz_id PK, session_id FK, quiz_type,
                   score, max_score, administered_at)
nasa_tlx          (tlx_id PK, session_id FK, condition,
                   mental, physical, temporal, performance,
                   effort, frustration, raw_tlx)
```

`quiz_type` distinguishes immediate from 48-hour retention.
`condition` is one of `adaptive`, `random`, `control`.

**Raw EEG samples are not stored per-sample** — only per-epoch features. Storing
512 Hz raw data for 30 participants is large and serves no analysis need here.
`[OPEN]` Confirm this; if any later analysis needs re-processing from raw, that
decision must be made before data collection, not after.

---

### 9.2 Class inventory

`[PROPOSED]` The classes below are the intended decomposition. This is the
source list for the class diagram (Figure 4.4) — attributes and methods are
indicative and can be refined, but the set of classes and their relationships
should hold.

**Producer process**

| Class | Responsibility | Key attributes | Key methods |
|---|---|---|---|
| `ThinkGearClient` | Owns the TCP socket, handshake, packet parsing, reconnection | `host`, `port`, `socket`, `last_packet_time`, `retry_count` | `connect()`, `send_config()`, `read_packet()`, `is_alive()`, `reconnect()` |
| `CircularBuffer` | Fixed-length sample ring | `capacity`, `data`, `write_index` | `append(sample)`, `get_latest(n)`, `is_full()` |
| `ArtifactRejector` | Flags contaminated epochs | `amplitude_threshold`, `quality_threshold` | `is_clean(epoch, signal_quality)` |
| `SignalFilter` | Butterworth bandpass | `low_cut`, `high_cut`, `order`, `fs`, `coefficients` | `apply(epoch)` |
| `FeatureExtractor` | Welch PSD, band powers, ratios | `fs`, `window`, `nperseg`, `bands` | `compute_psd(epoch)`, `band_power(psd, band)`, `extract(epoch) → FeatureSet` |
| `FeatureSet` | Value object for one epoch's features | `timestamp`, `theta`, `alpha`, `beta`, `tar`, `tbr`, `abr` | — |
| `BaselineCalibrator` | Runs the two-phase protocol, computes μ and σ | `phase_durations`, `collected_features` | `run_phase(phase)`, `compute_baseline() → Baseline` |
| `Baseline` | Per-feature μ and σ | `means`, `stds` | `z_score(feature, value)` |
| `CognitiveStateClassifier` | Threshold rules + hysteresis | `baseline`, `thresholds`, `current_state`, `epoch_history` | `classify(FeatureSet) → State \| None`, `_apply_hysteresis()` |
| `EEGProducer` | Orchestrates the pipeline, writes to DB | `client`, `buffer`, `filter`, `extractor`, `classifier`, `repository` | `run()`, `process_epoch()`, `shutdown()` |

**Consumer process**

| Class | Responsibility | Key attributes | Key methods |
|---|---|---|---|
| `InterventionEngine` | Decides whether and what to intervene with | `last_intervention_time`, `min_gap`, `rate_limits` | `should_intervene(state)`, `select_type(state)`, `generate(state, context)` |
| `ClaudeClient` | API calls, prompt assembly, response parsing | `api_key`, `model`, `timeout`, `templates` | `generate_quiz()`, `generate_flashcard()`, `generate_explanation()`, `_parse(response)` |
| `Intervention` | Value object for one generated item | `type`, `concept_id`, `content`, `difficulty`, `latency_ms` | — |
| `ConceptLadder` | The prerequisite DAG | `nodes`, `edges` | `prerequisites_of(concept)`, `weakest_prerequisite(concept, state)`, `is_reachable(concept)` |
| `ConceptState` | Per-concept learner state | `concept_id`, `ease_factor`, `repetitions`, `last_reviewed` | `update(correct)` |
| `ReviewScheduler` | Within-session review ordering (§8.3) | `boxes` or `concept_states` | `record_response(concept, correct)`, `next_due() → concept_id` |
| `SessionRepository` | All DB reads and writes | `db_path`, `connection` | `write_epoch()`, `write_state()`, `write_intervention()`, `read_new_states(since)`, `write_response()` |
| `MetacognitiveReporter` | End-of-session summary | `session_id`, `repository` | `generate() → Report` |
| `DashboardController` | Streamlit orchestration, polling loop | `repository`, `engine`, `poll_interval`, `condition` | `poll()`, `render_state_panel()`, `render_intervention()`, `handle_response()` |

**Relationships worth showing explicitly on the diagram**

- `EEGProducer` composes `ThinkGearClient`, `CircularBuffer`, `SignalFilter`,
  `FeatureExtractor`, `CognitiveStateClassifier` (composition — they do not
  outlive it)
- `CognitiveStateClassifier` holds one `Baseline` (association)
- `BaselineCalibrator` produces `Baseline` (dependency)
- `FeatureExtractor` produces `FeatureSet` (dependency)
- `InterventionEngine` uses `ClaudeClient` and `ConceptLadder` (association),
  produces `Intervention` (dependency)
- `ConceptLadder` aggregates many `ConceptState` (aggregation, 1..*)
- Both `EEGProducer` and `DashboardController` depend on `SessionRepository` —
  **this is the process boundary.** Two separate instances, one per process,
  pointing at the same database file. Showing this correctly is what makes the
  Producer–Consumer claim legible on the diagram.

### 9.3 Module layout

`[PROPOSED]` Suggested file structure, so implementation can start without
first agreeing on organisation.

```
eeg_learning/
├── acquisition.py      ThinkGearClient, CircularBuffer
├── processing.py       SignalFilter, FeatureExtractor, ArtifactRejector,
│                       FeatureSet
├── classifier.py       CognitiveStateClassifier, Baseline,
│                       BaselineCalibrator, State enum
├── db.py               SessionRepository, schema creation
├── producer.py         EEGProducer — entry point for the producer process
├── interventions.py    InterventionEngine, ClaudeClient, Intervention
├── learning.py         ConceptLadder, ConceptState, ReviewScheduler
├── reporting.py        MetacognitiveReporter
├── app.py              Streamlit entry point, DashboardController
├── config.py           Constants: bands, epoch length, thresholds, ports
└── data/
    ├── materials/      The three readings + calibration passage
    ├── concepts/       Concept graphs as JSON
    └── sessions.db     SQLite WAL database
```

**Build order for the prototype (§20):** `acquisition.py` first — it is the
only module gated on the hardware unknown. Then `processing.py`, which can be
developed and tested against a synthetic sine-wave signal before the headset
works at all. `classifier.py` needs real data to tune but can be written
against synthetic features. `interventions.py` and `ClaudeClient` are fully
independent of the EEG path and can be built in parallel by someone without
the headset.

---

## 10. Frontend

`[PROPOSED]` Streamlit application, Consumer process.

Panels:
- **Live state panel** — current cognitive state, feature values, signal quality
  indicator, connection status
- **Study material view** — current reading, section marker
- **Intervention area** — quiz / flashcard / explanation / break prompt
- **Session controls** — start, calibrate, pause, end
- **Metacognitive report** — end-of-session summary

`[OPEN]` During the *control* condition the state panel must be hidden, or
participants will see their own cognitive state and behaviour changes. Confirm
what is visible in each condition — this is an experimental validity issue, not
a UI preference.

Update mechanism: poll SQLite on a fixed interval (Streamlit's rerun model does
not lend itself to push updates).

---

## 11. Study corpus

`[PROPOSED]` Fixed corpus supplied by the researchers. Participants do not bring
their own material — topic, difficulty and format would all become uncontrolled
variables.

| Property | Value | Status |
|---|---|---|
| Domain | Data structures and algorithms | `[PROPOSED]` |
| Number of readings | 3 (one per condition) + 1 easy passage for calibration | `[PROPOSED]` |
| Length per reading | 1–2 pages, ~800–1200 words | `[PROPOSED]` |
| Level | Undergraduate, unfamiliar-but-approachable | `[PROPOSED]` |
| Candidate topics | e.g. balanced trees, hashing and collision resolution, graph shortest paths, amortised analysis, dynamic programming | `[PROPOSED]` |

**Requirement the design depends on:** the three readings must be **matched in
difficulty**, because they are rotated across conditions. If one reading is
harder, that difficulty is confounded with whichever condition it appears in.

`[OPEN]` How is difficulty matching established? Options: word count and
readability index matching, expert judgement, or a small pre-pilot where
participants read all three and score comparably. At minimum, match length and
concept count and state the limitation.

`[OPEN]` Readings not yet written or sourced. Blocks quiz authoring and concept
graph authoring, both of which block piloting.

`[OPEN]` Participants must not already know the material. Add a
familiarity-screening question per topic at recruitment.

---

## 12. Experimental design

### 12.1 Design

`[PROPOSED]` Within-subjects, three conditions, counterbalanced.

| Condition | Description | Purpose |
|---|---|---|
| **Adaptive** | Interventions triggered by EEG classifier state | The system under test |
| **Random** | Same interventions, same average frequency, delivered at times unrelated to EEG state | Isolates *adaptivity* from *presence of interventions* |
| **Control** | No interventions; plain reading | Baseline |

The Random condition is what makes the central claim testable. Without it, any
benefit could be attributed simply to being interrupted and made to retrieve —
which is a known effect independent of EEG. The predicted ordering is
Adaptive > Random > Control; if Adaptive ≈ Random, the EEG component is adding
nothing, and that is a real finding worth reporting honestly.

### 12.2 Counterbalancing

`[PROPOSED]` 3×3 Latin square over (condition × reading). Six orderings cover all
condition sequences; participant count should ideally be a multiple of 6.

### 12.3 Measures

| Measure | When | Type |
|---|---|---|
| Immediate quiz score | After each condition | Primary DV |
| 48-hour retention quiz score | 48 h later | Primary DV |
| NASA-TLX (raw) | After each condition | Secondary DV |
| Time in each cognitive state | Continuous | Descriptive |
| Intervention count and response accuracy | Continuous | Descriptive |
| Classifier stability | Continuous | System evaluation |

`[PROPOSED]` **Classifier stability** is measured as: (a) mean dwell time per
state in seconds, (b) state transitions per minute, and (c) proportion of epochs
returning `INDETERMINATE`. Report all three. Very short dwell times or a high
transition rate indicate the hysteresis parameters are too permissive; a high
`INDETERMINATE` proportion indicates the thresholds are too far apart and the
transition band is swallowing the session.

### 12.4 Participants

`[PROPOSED]` Target 24 (multiple of 6 for counterbalancing). Minimum 18.

`[OPEN]` No power analysis has been done. 24 participants in a within-subjects
design is reasonable for detecting a medium effect, but this should be stated
with a calculation rather than asserted. If the effect is small, this study
will not detect it — say so in the limitations rather than treating a null
result as a failure.

Inclusion: undergraduate students, 18+, normal or corrected vision, no prior
familiarity with the study topics, no hair product interfering with dry
electrode contact.

### 12.5 Session structure — **NEEDS RESOLUTION**

`[OPEN]` **A significant scheduling problem.** Three conditions at ~25 minutes
each, plus calibration, consent, three quizzes, three TLX administrations and
setup, gives roughly:

```
Consent + setup + electrode fitting     15 min
Baseline calibration                      5 min
Condition A (reading + quiz + TLX)       35 min
Condition B (reading + quiz + TLX)       35 min
Condition C (reading + quiz + TLX)       35 min
Debrief + scheduling follow-up            5 min
                                       ─────────
                                        ~2 h 10 min
```

Two hours of continuous dry-electrode wear is a lot to ask, both for recruitment
and for data quality — dry electrodes become uncomfortable, and fatigue late in
the session confounds the condition presented last (counterbalancing distributes
this but does not remove it).

Options:
1. **Shorten each condition to 12–15 minutes.** Total ~90 min. Risk: less time
   for state variation to appear, fewer interventions per condition.
2. **Split across two sessions**, plus the 48-hour follow-up — three visits per
   participant. Better data, materially harder recruitment.
3. **Move to between-subjects**, one condition per participant. Sessions become
   ~45 min, but participant requirement roughly triples (need ~20 per condition)
   and between-subject variance in EEG features is large.

**Recommendation: option 1.** 15-minute conditions, ~90-minute total session.
Verify during piloting that 15 minutes produces enough state transitions to
generate a meaningful number of interventions — if it does not, the design needs
to change, and it is much cheaper to learn that in piloting.

### 12.6 48-hour follow-up

`[PROPOSED]` Retention quiz covering all three readings, no EEG, ~20 minutes.

`[OPEN]` Attrition is the main threat — participants who do not return produce
incomplete within-subject data. Plan for ~20% attrition and over-recruit.

### 12.7 Analysis

`[PROPOSED]` Repeated-measures ANOVA across the three conditions on immediate
score, retention score and raw TLX, with post-hoc pairwise comparisons.
Non-parametric equivalents (Friedman) if assumptions fail.

`[OPEN]` Pre-register the analysis plan — decide the tests before seeing the
data, and write them into the report now. This is cheap to do and is a
meaningful credibility marker at a viva.

---

## 13. NASA-TLX

`[PROPOSED]`

- **Raw TLX** (unweighted) — six subscales, no pairwise weighting procedure
- Subscales: Mental Demand, Physical Demand, Temporal Demand, Performance,
  Effort, Frustration
- Scale: 0–100 in increments of 5
- Administered immediately after each condition, before the immediate quiz
- Overall score = mean of the six subscales

Raw TLX is chosen over weighted TLX because the pairwise weighting step adds
~5 minutes per administration (×3 conditions) for a modest gain, and raw TLX is
widely accepted. State this choice and its justification in the report.

---

## 14. Pilot testing

`[PROPOSED]` 3–5 participants, full procedure.

Pilot must answer:

| Question | Why it matters |
|---|---|
| Does raw EEG stream reliably for a full session? | Blocks everything |
| Do the four states actually occur, and in what proportion? | If OVERLOAD never triggers, thresholds are wrong |
| **Do OVERLOAD and DISENGAGED separate, or do they co-fire?** | The known weakness in §6.3 |
| How many interventions occur per condition? | Too few = no effect measurable; too many = disruption |
| What is Claude API round-trip latency in practice? | Determines whether the loop is genuinely real-time |
| Are quiz scores in a usable range (~60–85%)? | Floor/ceiling effects destroy the comparison |
| Is dry-electrode contact stable across the full session? | Determines whether session length is feasible |
| Does anything about the procedure confuse participants? | Cheap to fix now, expensive later |

Readiness criteria before the main study: states trigger at plausible rates,
OVERLOAD and DISENGAGED are distinguishable, quiz scores are off floor and
ceiling, no session-blocking technical failures across three consecutive runs.

Pilot data is **not** pooled with main study data.

---

## 15. Recruitment, consent and data handling

### 15.1 Recruitment

`[PROPOSED]` Campus flyers, email to CSE/related departments, in-class
announcements with instructor permission. Recruitment material states purpose,
eligibility, time commitment (two visits), location, compensation, and contact.

`[OPEN]` Compensation — decide whether any, and budget for it.

### 15.2 Ethics — what this means

The project collects physiological data from human participants. Standard
research practice requires that participants understand what is being collected
and agree to it freely, and that their data is handled so it cannot be traced
back to them.

Formally this is done through an **institutional ethics committee / review
board**, which reviews the protocol before data collection begins.

`[OPEN]` **Ask Dr. Tekchandani whether TIET requires ethics committee approval
for a student project involving human physiological data collection, and what
the process and timeline are.** This is a direct question with a definite
answer, and it should be asked immediately — if approval is required and takes
weeks, it constrains the entire study schedule. Do not assume it is not
required.

Minimum position if no formal committee process applies: a written informed
consent form, signed before participation.

### 15.3 Informed consent form — required contents

`[PROPOSED]`

- Study title, researchers, mentor, department, contact details
- Purpose, in plain language
- Procedure: what participants will do, duration, both visits
- What is collected: EEG signal, quiz responses, workload ratings
- Risks: minimal — dry electrode discomfort, mental fatigue; no medical risk;
  **the device is not a medical instrument and results are not diagnostic**
- Benefits: no direct benefit; contribution to research
- Voluntary participation; right to withdraw at any point without giving a
  reason and without consequence
- Confidentiality: pseudonymisation, storage, access, retention, deletion
- Statement that data will be reported in aggregate only
- Signature and date, participant and researcher

### 15.4 Data handling

`[PROPOSED]`

- Each participant assigned a pseudonymous ID; the ID↔name mapping is stored
  separately from all data files, access restricted to the team
- All research data files reference the pseudonym only
- Raw EEG and derived features stored **locally**; never transmitted to any
  external service
- The Claude API receives **only study material text and concept labels** —
  never EEG data, never participant identifiers
- ID mapping deleted after analysis is complete
- API keys stored in environment variables, never committed to the repository

---

## 16. Requirements

### 16.1 Functional

1. Acquire raw EEG in real time from the MindWave over the ThinkGear socket
2. Detect and reject artifact-contaminated epochs
3. Extract band-power features via Welch PSD
4. Establish per-participant baselines through a calibration procedure
5. Classify cognitive state into the defined state set
6. Apply hysteresis to state transitions
7. Trigger interventions on confirmed state transitions, subject to rate limits
8. Generate intervention content via the Claude API
9. Present interventions and capture learner responses
10. Maintain a concept ladder and update per-concept state from responses
11. Schedule within-session review of weak concepts
12. Log all epochs, states, interventions and responses
13. Generate an end-of-session metacognitive report
14. Administer immediate and 48-hour retention quizzes
15. Record NASA-TLX responses
16. Export session data for statistical analysis

### 16.2 Non-functional

- Low-latency processing on the acquisition path
- Classifier stability (no thrashing between states)
- Fault tolerance for Bluetooth disconnection, with automatic recovery
- Graceful degradation when the Claude API is unavailable
- Modular architecture permitting component replacement
- Data persistence reliability across process crash
- Maintainability and documentation
- Local-only handling of physiological data

### 16.3 Performance

`[OPEN]` — **these must become measured numbers, not adjectives, before the
report is submitted.**

| Requirement | Target | Status |
|---|---|---|
| EEG acquisition | Sustained 512 Hz with no dropped epochs | `[UNVERIFIED]` |
| Epoch close → state written | `[OPEN]` ms | Measure during piloting |
| State written → intervention displayed | `[OPEN]` ms | Dominated by API latency |
| Claude API round-trip | `[OPEN]` ms | Measure early |
| Concurrent DB read/write under WAL | No reader blocking | `[UNVERIFIED]` |

---

## 17. Technology stack and environment

| Layer | Technology | Purpose |
|---|---|---|
| Language | Python 3.12+ | Core runtime |
| Acquisition | ThinkGear Connector (NeuroSky), socket | EEG stream over TCP |
| Numerics | NumPy | Buffers, arrays, band power |
| Signal processing | SciPy (`signal.butter`, `signal.welch`) | Filtering, PSD |
| Concurrency | `multiprocessing`, `asyncio` / threading | Producer–Consumer split |
| Database | SQLite (WAL mode), `sqlite3` | Persistence + IPC |
| AI | `anthropic` Python SDK | Intervention generation |
| Frontend | Streamlit | Dashboard and interaction |
| Analysis | Pandas, SciPy.stats, statsmodels | Statistical testing |
| Plotting | Matplotlib | Figures for the report |
| Diagrams | draw.io / PlantUML / Mermaid | UML for Chapter 4 |
| Version control | Git + GitHub | Collaboration |

**Required software installs, in order:**

1. NeuroSky ThinkGear Connector (vendor software — must be running for the
   socket to exist)
2. Python 3.12+
3. `pip install numpy scipy pandas matplotlib streamlit anthropic statsmodels`
4. Anthropic API key in an environment variable
5. Bluetooth pairing of the MindWave with the host machine

---

## 18. Work allocation

`[PROPOSED]` — for team agreement, not imposed.

| Owner | Scope |
|---|---|
| **Shikhar** | 1.1 Project Overview, 1.2 Need Analysis, 1.4 Problem Definition & Scope, 1.8 Methodology text, 1.10 Novelty, Chapter 5 |
| **Gazal** | 2.2 SRS (all), 1.5 Assumptions & Constraints, 1.6 Standards, 2.3 Cost Analysis, 2.4 Risk Analysis, abbreviations |
| **Mridul** | 2.1 Literature Survey (papers, table, synthesis), 1.3 Research Gaps, 2.1.4, 2.1.5, IEEE reference list |
| **Anmol** | All UML diagrams, 3.1–3.3, prototype evidence for 4.4 |
| **Shikhar + Gazal (shared)** | Running-text explanation for every figure in Chapter 4 |
| `[OPEN]` | Final assembly: merging drafts, figure/table numbering, TOC update, plagiarism report |

**Dependencies:** Anmol's diagrams must be complete by ~17 August so the
explanatory text can be written. Mridul's literature survey feeds Section 1.3,
so gaps cannot be drafted until the survey is substantially done.

**Note on balance:** the literature survey is the heaviest single item in the
report, and it is currently on one person. The template's own sample table for
Section 2.1.3 has a Roll Number column with per-member row blocks, which
suggests the department expects the survey to be divided across the team.
Splitting the papers 4 ways with Mridul owning synthesis is the more realistic
arrangement.

---

## 19. Deliverables and dates

| Date | Deliverable |
|---|---|
| 7–18 Aug 2026 | Second Mentor Evaluation window |
| **22 Aug 2026** | **Panel evaluation / presentation** |
| — | Finalised design model incorporating Eval I changes |
| — | Mid-semester technical report (TIET template, IEEE references) |
| — | Prototype / components, if developed |

**Report formatting (from the guidelines):** A4 portrait, single side, coloured;
margins 1″ top/bottom/right and 1.5″ left; Times New Roman; 16 pt bold chapter
names, 14 pt bold headings, 12 pt body; 1.5 line spacing throughout; page number
bottom centre; table content and all captions 10 pt; references single-spaced,
justified, numbered in square brackets, two spaces below the REFERENCES heading.

**Panel instructions carrying explicit mark deductions:**
- Every diagram needs a detailed explanation and must be referenced by
  figure/table number in the running text. Pasted diagrams without discussion
  lose marks.
- Each UML diagram type should be drawn for the overall system **and** for the
  significant cases in the project.
- Section 2.1 must close by explaining how this work builds on and differs from
  prior work.

---

## 20. Current status

`[DECIDED]` **No implementation has begun.** The project is at design stage.
Nothing in this document has been run against a real EEG signal.

**Consequence for Section 4.4 (Snapshots of Working Prototype):** there is
nothing to show. The brief marks this "if developed", so it is not strictly
mandatory, but a design-only submission at mid-semester, against a Gantt that
plans implementation for months 3–8, invites the question of why nothing has
started.

Highest-value use of the remaining days: get *any* real data into 4.4. In
priority order —

1. Confirm raw 512 Hz streaming works (§4.2) — this is the project's single
   biggest unknown and blocks everything
2. Capture and plot a raw EEG segment from the headset
3. Apply the bandpass filter and plot before/after
4. Compute and plot a Welch PSD with theta/alpha/beta bands marked
5. Make one Claude API call generating a sample quiz from a passage

Items 1–4 are a few hours' work with the headset. Item 5 is independent of the
hardware and can be done by anyone tonight. Even one of these converts 4.4 from
a liability into evidence.

---

## 21. Open items — consolidated

Ordered by how much else is blocked behind them.

| # | Item | Section | Blocks |
|---|---|---|---|
| 1 | **Confirm raw EEG streaming is accessible** | §4.2 | The entire signal processing design |
| 2 | Ask mentor about ethics committee requirement | §15.2 | Study schedule |
| 3 | Write / source the 3 study readings + easy passage | §11 | Quiz authoring, concept graphs, piloting |
| 4 | Resolve session length (~2 h is too long) | §12.5 | Recruitment, protocol |
| 5 | Tell mentor blink detection is being dropped | §6.5 | Panel expectations |
| 6 | Add high-load phase to calibration? | §6.6 | Threshold validity |
| 7 | Resolve OVERLOAD/DISENGAGED separability | §6.3 | Whether four states are viable |
| 8 | Spaced repetition: SM-2 vs Leitner | §8.3 | Learning intelligence module |
| 9 | Define confidence tracking | §8.2 | Learning intelligence module |
| 10 | Concept graph authoring rules and owner | §8.1 | Intervention targeting |
| 11 | Claude prompt templates + output schema | §7.3 | Intervention engine |
| 12 | Model selection, timeout, fallback behaviour | §7.3 | Intervention engine |
| 13 | Artifact rejection threshold (from data) | §5.1 | Pipeline correctness |
| 14 | Signal-quality cut-off value | §4.4 | Epoch validity |
| 15 | IAF personalisation vs fixed alpha band | §5.3 | Feature definition |
| 16 | Difficulty matching across the 3 readings | §11 | Experimental validity |
| 17 | Power analysis for participant count | §12.4 | Study credibility |
| 18 | What the UI shows in the control condition | §10 | Experimental validity |
| 19 | Suppress classification after intervention? | §7.2 | Feedback-loop artefact |
| 20 | Max interventions per session | §7.2 | Protocol |
| 21 | Re-calibrate at 48-hour follow-up? | §6.6 | Protocol |
| 22 | Compensation for participants | §15.1 | Budget, recruitment |
| 23 | Owner for final report assembly | §18 | Submission |
| 24 | Store raw EEG or features only | §9.1 | Irreversible once collection starts |
| 25 | Confirm ThinkGear handshake keys against vendor reference | §4.3 | Whether item #1 can even be answered correctly |
| 26 | Intervention display timeout (INTERVENING → STREAMING) | §6.7 | System state machine |

---

## 22. Known risks

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Raw EEG not accessible on this device | Medium | Critical | Verify immediately; fallback to device band output, disclosed as limitation |
| OVERLOAD and DISENGAGED not separable on one channel | **High** | High | Test in pilot; fall back to three states and report the finding |
| Single-channel SNR insufficient for any reliable state discrimination | Medium | Critical | Pilot early; a null result honestly reported is a valid outcome |
| Claude API latency breaks the real-time claim | Medium | High | Measure early; pre-generate and cache during OPTIMAL |
| Bluetooth dropout mid-session | High | Medium | Auto-reconnect; discard affected epochs; log gaps |
| Dry electrode contact degrades over a long session | High | Medium | Shorten sessions; monitor signal quality continuously |
| Participant attrition before 48-hour follow-up | Medium | High | Over-recruit; reminders at 24 h and 1 h |
| Insufficient sample for statistical significance | Medium | Medium | Power analysis up front; report effect sizes and CIs regardless |
| Implementation not started with limited time remaining | **Realised** | High | Prioritise §20 items 1–5 |
| Quiz floor/ceiling effects | Medium | Medium | Calibrate difficulty in pilot |
| API cost overrun | Low | Low | Estimate tokens/session × sessions; cap spend |

---

## 23. Glossary

| Term | Meaning |
|---|---|
| ABR | Alpha/Beta ratio |
| BCI | Brain–Computer Interface |
| Dwell time | Number of consecutive epochs a condition must hold before a state change is accepted |
| eSense | NeuroSky's proprietary attention/meditation scores |
| Epoch | A fixed-length window of EEG samples analysed as a unit (4 s here) |
| Fp1 | Left prefrontal electrode position in the 10–20 system |
| Hysteresis | Making a state harder to leave than to enter, to prevent thrashing |
| IAF | Individual Alpha Frequency |
| NASA-TLX | NASA Task Load Index — subjective workload instrument |
| PSD | Power Spectral Density |
| Retrieval practice | Active recall of studied material; the effect the system exploits |
| SM-2 | SuperMemo-2 spaced repetition algorithm |
| TAR | Theta/Alpha ratio |
| TBR | Theta/Beta ratio |
| ThinkGear | NeuroSky's protocol and connector software |
| WAL | Write-Ahead Logging — SQLite mode allowing concurrent reads during a write |
| Welch's method | PSD estimation by averaging periodograms of overlapping windows |
