# PitchPilot — Sales Pitch Analysis POC

PitchPilot is a browser-based sales rehearsal experience that captures a live
pitch and returns realtime transcription, keyword coverage, delivery signals,
camera-attention estimates, and an end-of-session coaching report.

This repository is a proof of concept. Scores are coaching signals, not
scientific measurements of confidence, emotion, honesty, or job performance.

## Current user flow

1. A setup modal requires the salesperson's name, product/service, and a
   normal product description. An optional key-terms/specifications field lets
   the user identify particular terms they explicitly want to practise.
2. The browser requests camera and microphone access.
3. The salesperson reviews the preview and explicitly starts the pitch.
4. During the pitch, the UI displays:
   - interim and final live transcription;
   - captured product terms and extracted keyphrases;
   - word count, speaking pace, and rule-based delivery score;
   - facial engagement and camera-focus proxies when MediaPipe is enabled;
   - periodic topic-relevance feedback.
5. Ending the pitch flushes buffered transcription and the final evaluation
   window, waits for the server acknowledgement, and then generates the report.

The completed report presents a visual readiness score, icon-led metrics,
on-camera and delivery signals, matched and missing product points, strengths,
actionable coaching, recognition cautions, and an expandable full transcript.
Rolling pace, pause, filler, pitch-order, word-confidence, and experimental
blink analysis remain internal inputs used to choose those coaching messages;
they are not exposed as an additional technical report section.

Hover or keyboard-focus any live/report metric to see its scale, inputs, and
calculation basis.

Live confidence and pace are deliberately withheld while the scorer is
calibrating. A provisional estimate appears only after at least 40 final words,
3 final utterances, and 20 seconds observed from the first final utterance.
In-session estimates remain explicitly provisional; the completed score is
shown only after the user ends the session. Short pitches can still receive a
completed report score after ending, but should be interpreted with less
confidence because less evidence was available.

## Architecture

```text
Browser microphone ──PCM16/16 kHz──> FastAPI WebSocket ──> Deepgram
                                                │              │
                                                │       interim/final text
                                                │              │
                                                ├── keyword/keyphrase extraction
                                                ├── delivery scoring
                                                ├── rolling relevance checks
Browser camera ─────sampled JPEG frames─────────┤
                                                └── MediaPipe worker threads
                                                               │
                                                        PostgreSQL events
                                                               │
                                                        session report API
```

Important files:

- `app/static/`: modal setup, live pitch workspace, and report UI
- `app/api/ws_session.py`: realtime WebSocket orchestration
- `app/api/sessions.py`: session REST endpoints and report aggregation
- `app/services/deepgram_client.py`: streaming speech-to-text client
- `app/realtime/keyword_spotter.py`: configured matching plus keyphrase extraction
- `app/realtime/confidence_scorer.py`: pace/filler-based delivery heuristic
- `app/services/semantic_matcher.py`: embedding coverage with local fallback
- `app/services/product_concepts.py`: atomic note parsing and four-state evidence matching
- `app/services/text_normalization.py`: safe spoken/written specification equivalence
- `app/realtime/facial_worker.py`: MediaPipe blendshape-derived signals
- `app/models/db.py`: PostgreSQL event models

## Transcription and keyword accuracy

Transcription uses Deepgram Nova-2 with smart formatting, interim results, and
final utterances. The product name plus meaningful description terms are sent
as boosted vocabulary, which improves recognition of brands, acronyms, and
model names such as ASUS, TUF, or MIL-STD-810H.

Interim hypotheses are displayed in the browser but are not written to the
database. Deepgram revises interim text frequently; persisting each revision
previously added database latency to its callback and filled reports with
duplicate partial phrases. Only final utterances are now persisted. At session
end, the API sends Deepgram's `Finalize` control message and waits for the
corresponding `from_finalize` result to finish processing before it acknowledges
the browser or builds the report. A timeout is reported visibly instead of
silently returning a truncated transcript.

Facial analysis runs in bounded background tasks so camera inference cannot
pause microphone-chunk ingestion. The browser explicitly resumes its audio
context when the pitch begins.

Keyword capture is hybrid:

1. **Reference matching** treats the description as supporting notes rather
   than a script. Keyword targets come from the product name, optional explicit
   key terms, and only unmistakably technical/high-value description terms
   such as model numbers, acronyms, prices, or recognized feature language.
2. **Keyphrase extraction** surfaces high-signal phrases spoken during the
   pitch, such as rugged/high-performance, advanced cooling, battery,
   durability, processors, warranty, or competitive price language.
3. **Concept coverage** recognizes synonyms. A salesperson does not need to
   literally say "benefit" to receive benefit coverage; performance,
   durability, efficiency, or improvement language can satisfy that concept.
4. **Semantic coverage** uses OpenAI embeddings when available and falls back
   to deterministic token/concept rules if the API is unavailable.

Structured description lines are split into atomic concepts before matching.
For example, `Battery: 5000mAh with 45W fast charging — full charge in under
an hour` becomes three independently measurable concepts instead of one phrase.
Each concept is classified as **exact**, **equivalent**, **probable**, or
**missing**, with the nearby transcript evidence retained for probable matches.

Keyword extraction identifies important language; it does **not** prove that a
spoken product claim is correct. Factual verification requires an approved,
structured product knowledge base, which is a planned next step.

Specification matching normalizes natural spoken equivalents such as `12W`,
`12 watts`, and `twelve watts`, plus hyphen and unit variations. Units remain
meaning-sensitive: `12GB RAM` cannot satisfy a `12W` charging target. The raw
transcript is preserved; normalization is used only for matching.

## Report interpretation

- **Overall score** uses accuracy at 40%, correct-pitch coverage at 35%, and
  sales confidence at 25%. Missing components are excluded and the remaining
  weights are normalized. Facial delivery is already part of confidence, so it
  is not counted a second time in the overall score.
- **Accuracy score** evaluates the completed transcript once; rolling live
  windows remain coaching events and are not averaged into the final grade. It
  currently measures topic relevance, clarity, hedging, and
  contradictions or unsupported-looking language. Missing description details
  do not reduce accuracy because the description may be incomplete. The
  evaluator's raw result is multiplied by
  transcript evidence, reaching full evidence at 40 eligible words. Filler and
  humming sounds, immediate repeats, and excessive reuse of the same word do
  not advance this threshold. Product names and model terms remain eligible.
  Topic relevance is evaluated separately, so 40 unrelated English words do
  not imply high accuracy. It is not yet fact-sheet-grounded accuracy.
- **Sales confidence** first blends vocal delivery at 60% and facial delivery
  at 40%. Vocal delivery uses speaking pace at 45% and clarity/filler control at
  55%, with a penalty for immediate word repetition. Facial delivery uses gaze
  at 50%, expressiveness at 30%, and engagement at 20%. The combined raw result
  is multiplied by an evidence factor: eligible word count 70%,
  observed duration 20%, and final utterance count 10%. Full evidence requires
  at least 40 final words, 20 seconds, and 3 final utterances. This prevents a
  silent or very short pitch from receiving an artificially high score. The
  live value remains in a calibrating state until those minimums are met. The
  final result is adjusted by pitch relevance (65% coverage and 35% accuracy),
  so fluent but off-topic speech cannot look highly confident. The raw
  delivery-only result remains available to the report API, while the UI keeps
  the presentation focused on user-friendly coaching.
- **Readiness is gated**, not assigned from the overall average alone. "Pitch
  ready" requires at least 75 accuracy and 65 coverage; "Nearly ready" requires
  at least 60 accuracy and 45 coverage. Short evidence remains ungraded.
- **Transcription confidence** is stored separately from delivery confidence.
  It reflects the speech recognizer's certainty and is not used as a judgment
  of how confidently the salesperson spoke.
- **Coverage** combines conservative product/key-term coverage at 60% with
  semantic sales-point coverage at 40%. Generic grammatical English cannot
  satisfy the product component, while incidental description wording does not
  become a mandatory target.
- **Facial score** is an experimental expression-derived proxy and intentionally
  receives the lowest overall weight.

## Coaching benchmarks used by the POC

These are configurable coaching reference bands, not validated psychological
or hiring standards:

- pace: 120–160 WPM is the comfortable target; above 180 WPM is flagged as rushed;
- fillers: up to 5 per minute is comfortable, 6–12 is noticeable, and above 12 is distracting;
- pauses: 0.6–1.2 seconds is treated as a natural idea-boundary reference;
- camera-facing steadiness is labelled as a webcam proxy, never literal eye contact;
- blink rate is displayed only as an experimental camera signal and is not
  included as a stress, confidence, honesty, or readiness judgment.

Deepgram word timestamps and word confidence are persisted for new sessions.
They support 10-second rolling pace windows, pace variation, pause-duration
distribution, filler rate per minute, and recognition cautions around technical
specifications. Older sessions without word data fall back to utterance-level
metrics and clearly show unavailable values rather than manufacturing precision.

Pitch-order analysis reports the detected sequence of customer need, value,
product proof, pricing, and next step. It can coach value-before-price and a
clear closing ask without requiring the salesperson to recite a fixed script.

## Setup

Copy the environment template and add credentials:

```bash
cp .env.example .env
docker compose up --build
```

Open `http://localhost:8000`. Docker Compose provisions PostgreSQL.
The POC creates tables automatically on API startup.

Environment variables:

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | Async PostgreSQL connection |
| `DEEPGRAM_API_KEY` | Live transcription |
| `OPENAI_API_KEY` | Embedding coverage and richer relevance checks |
| `ENABLE_FACIAL_ANALYSIS` | Enables MediaPipe processing |
| `FACIAL_MODEL_PATH` | Path to `face_landmarker.task` |

The MediaPipe model is intentionally ignored by Git. Place it at
`models/face_landmarker.task` or update `FACIAL_MODEL_PATH`.

## Deploy from GitHub on Render

The included `render.yaml` creates a Docker web service that connects to a
Supabase PostgreSQL database. Render supports the WebSocket used for live audio
and serves the site over HTTPS, which browsers require for camera and
microphone access outside localhost.

Create a Supabase project first. In its **Connect** dialog, choose
**Connection string**, select the shared **Session pooler** on port `5432`, and
copy its URI. Do not use the Next.js/client-library instructions or the
transaction pooler on port `6543` for this persistent SQLAlchemy application.

1. Push the latest repository changes to GitHub.
2. In Render, choose **New > Blueprint** and connect this repository.
3. Select the `main` branch and apply the detected `render.yaml` Blueprint.
4. Enter the Supabase Session pooler URI as `DATABASE_URL` and enter
   `DEEPGRAM_API_KEY` when prompted. Enter `OPENAI_API_KEY` to enable the
   optional AI evaluation, or leave it blank to use the local fallback.
5. Wait for the `pitchsense` service to become available.
6. Open the assigned `https://...onrender.com` URL. Confirm that `/health`
   returns `{"status":"ok"}`, then run a test pitch.

Never commit the Supabase URI, database password, or `.env`. Add secrets only
through the Render dashboard. The application converts Supabase's standard
`postgresql://` URI to the async SQLAlchemy driver automatically.

The Blueprint uses Render's free web plan for evaluation. Free web services
spin down after inactivity and can take time to wake. Supabase free projects
can pause after low activity and do not include production backup guarantees.
The POC has no authentication, rate limiting, retention policy, or production
migrations and is not production-ready for sensitive or unrestricted traffic.

Facial analysis is disabled in the hosted Blueprint because the ignored
`face_landmarker.task` model is not in the repository. Transcription, delivery
scoring, keyword coverage, and reports still work. To enable facial analysis
later, package the model and set `ENABLE_FACIAL_ANALYSIS=true`.

Every push to the connected branch triggers a new deployment. The Docker start
command listens on Render's injected `PORT` value.

## Local development

With PostgreSQL available:

```bash
uvicorn app.main:app --reload
```

The developer-only manual transcript field is hidden from the user-facing UI.
`scripts/mock_ws_client.py` provides a lightweight WebSocket smoke-test client.

## Working versus incomplete

Working:

- modal setup and device-readiness flow;
- browser PCM audio streaming and Deepgram transcription;
- product vocabulary boosting;
- atomic product-note parsing and exact/equivalent/probable/missing matching;
- natural specification equivalence such as `12W` and `twelve watts`;
- synonym-aware talking-point coverage;
- Deepgram word timestamp/confidence persistence for new sessions;
- rolling pace, filler-rate, and pause-duration coaching;
- pitch-order analysis and friendly evidence-based coaching;
- experimental informational blink-rate reporting;
- rule-based delivery metrics;
- sampled MediaPipe facial processing;
- persistence of transcript, keyword, facial, and accuracy events;
- an independent periodic accuracy task plus report-time local fallback;
- synchronous end-of-session report aggregation.

Incomplete or intentionally provisional:

- approved product fact sheets and evidence-grounded claim verification;
- validated scoring weights and thresholds;
- Alembic database migrations;
- authentication, authorization, rate limits, and retention controls;
- automated benchmark and regression test suites.

Two-way sales metrics—including talk-to-listen ratio, objection handling,
question cadence, customer mirroring, and speaker adaptation—remain outside the
solo-pitch architecture. A later AI-customer mode should implement those with a
separate interactive rubric rather than mixing them into solo readiness.

## Accuracy roadmap

The recommended next milestone is a structured product profile containing
approved claims, required talking points, prohibited claims, aliases, and
domain terminology. Evaluation should then extract atomic spoken claims,
retrieve supporting product evidence, classify each claim as supported,
contradicted, or unverifiable, and calculate scores deterministically.

Before presenting scores as validated, build a labeled set of at least 30–50
pitches and measure transcription word error rate, keyword precision/recall,
claim-classification precision/recall, and score difference from human
reviewers.

## Known limitations

- Background noise, microphone quality, accent, and uncommon terminology can
  affect every downstream metric through transcription errors.
- Dynamic keyphrase extraction is deliberately conservative but may still
  surface an awkward phrase or miss an unseen domain term.
- OpenAI calls currently use a synchronous client and should be moved off the
  async request path before concurrency testing.
- Facial formulas need calibration against recordings and must not be used to
  infer honesty or personality.
