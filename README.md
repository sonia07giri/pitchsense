# Sales Pitch Analysis POC

Real-time capture and scoring of a salesperson's video pitch: live transcript,
keyword usage, rule-based confidence, facial engagement signals, and periodic
LLM-based factual accuracy against a product fact sheet.

## Setup

```bash
cp .env.example .env   # fill in DEEPGRAM_API_KEY, OPENAI_API_KEY, S3 creds
docker compose up --build
```

API comes up on `localhost:8000`. Postgres and Redis are provisioned by
compose. Tables are created automatically on API startup (`init_db()`) —
swap for Alembic once past the POC stage.

## What's stubbed vs. working

Working now, no external keys needed:
- DB models and schema (`app/models/db.py`)
- Keyword spotting (`app/realtime/keyword_spotter.py`)
- Confidence scoring (`app/realtime/confidence_scorer.py`)
- Session create/end REST endpoints (`app/api/sessions.py`)
- WebSocket transport + video frame sampling loop (`app/api/ws_session.py`)

Stubbed, needs wiring (marked `TODO` in each file):
- Deepgram streaming connection (`app/services/deepgram_client.py`)
- MediaPipe model file + validated landmark math (`app/realtime/facial_worker.py`)  


- LLM accuracy check response parsing + end-of-session report (`app/services/llm_eval.py`)
- S3/Supabase upload (`app/storage/object_store.py`)
- arq report job (`worker.py`)

## Build order

Each step should produce something you can actually run and see working
before moving to the next — don't build steps 5-6 on top of an unverified
step 3.

1. **Product KB** — `app/services/product_kb.py` already has one hardcoded
   product. Add your real product(s), real fact sheets, real keyword lists
   before anything else — every downstream step depends on this data existing.

2. **WebSocket transport smoke test** — confirm a client can connect to
   `/ws/session/{id}`, send a fake `video_frame` message, and get a `facial`
   event back (even with dummy data). Proves the loop works before any real
   analysis logic is trusted.

3. **Deepgram streaming** — wire `deepgram_client.py` into `ws_session.py`'s
   `audio_chunk` branch. Get live transcripts flowing to the client. This is
   the single most important step — everything else (keywords, confidence,
   accuracy) depends on transcript text existing.

4. **Keyword spotting + confidence scoring** — already implemented, just
   needs real transcript text from step 3. This is your fastest path to a
   visibly working demo: live transcript + keyword highlights + a confidence
   number, no ML model required yet.

5. **Facial analysis** — download a MediaPipe Face Landmarker `.task` model
   file into `models/`, validate `facial_worker.py`'s blendshape math against
   a few test recordings before trusting the engagement/expressiveness
   numbers. Treat the current formula as a placeholder — tune or replace it.

6. **Periodic accuracy check** — call `AccuracyScorer.flush_and_check()` on a
   timer inside `ws_session.py` (every `config.accuracy_check_interval_seconds`),
   push the result as an `accuracy` event. Parse and validate `llm_eval.py`'s
   JSON response properly — currently returns the raw string.

7. **End-of-session report** — implement `generate_report()` in `llm_eval.py`
   and the `generate_session_report` arq job in `worker.py`. Aggregate
   transcript + facial + keyword + accuracy data into a single coaching
   summary. Not time-pressured — use a stronger model and a longer prompt
   than the live accuracy checks.

## Known risks to validate early

- **MediaPipe blocks the event loop if called inline** — always route through
  `run_in_executor` (already done in `video_pipeline.py`). Watch throughput if
  you need more than 1-2 concurrent sessions.
- **LLM accuracy checks are not instant.** They run on a timer, not per
  sentence — don't build UI that implies per-word accuracy grading.
- **The confidence-score formula is a placeholder.** Filler-word weighting and
  the WPM band (110-160) are guesses — validate against real sales calls
  before presenting the number as meaningful.
