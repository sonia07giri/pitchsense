"""
Core real-time loop. Client sends JSON messages over the WebSocket:
  {"type": "audio_chunk", "data": "<base64 pcm16>"}
  {"type": "video_frame", "data": "<base64 jpeg>"}
Server pushes live events back:
  {"type": "transcript", ...} {"type": "keyword_hit", ...}
  {"type": "confidence", ...} {"type": "facial", ...} {"type": "accuracy", ...}

TODO: this handler currently stubs the audio path (Deepgram wiring lives in
audio_pipeline.py / deepgram_client.py — connect them here) and samples video
frames at config.video_frame_sample_hz.
"""
import asyncio
import base64
import re
import time
import uuid
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.models.db import (
    AccuracyCheck,
    FacialMetric,
    KeywordHit,
    Session as SessionModel,
    SessionContext,
    TranscriptEvent,
    TranscriptWord,
    async_session_maker,
)
from app.realtime.audio_pipeline import AudioPipeline
from app.realtime.video_pipeline import handle_frame
from app.config import settings
from app.services.deepgram_client import DeepgramLiveSession

router = APIRouter()


async def _persist_transcript_event(session_id: uuid.UUID, event: dict, confidence: float | None = None):
    async with async_session_maker() as db:
        db.add(
            TranscriptEvent(
                session_id=session_id,
                text=event["text"],
                is_final=event["is_final"],
                confidence=confidence,
                ts_offset_ms=event["ts_offset_ms"],
            )
        )
        await db.commit()


async def _persist_transcript_words(session_id: uuid.UUID, words: list[dict]):
    if not words:
        return
    async with async_session_maker() as db:
        for item in words:
            if item.get("word"):
                db.add(TranscriptWord(session_id=session_id, **item))
        await db.commit()


async def _persist_keyword_hits(session_id: uuid.UUID, hits: list[dict], ts_offset_ms: int):
    if not hits:
        return

    async with async_session_maker() as db:
        for hit in hits:
            db.add(
                KeywordHit(
                    session_id=session_id,
                    keyword=hit["keyword"],
                    context=hit.get("context"),
                    ts_offset_ms=ts_offset_ms,
                )
            )
        await db.commit()


async def _persist_facial_metric(session_id: uuid.UUID, ts_offset_ms: int, result: dict):
    raw = result.get("raw")
    if raw is None and result.get("error"):
        raw = {"error": result["error"]}

    async with async_session_maker() as db:
        db.add(
            FacialMetric(
                session_id=session_id,
                ts_offset_ms=ts_offset_ms,
                engagement_score=result.get("engagement_score"),
                expressiveness_score=result.get("expressiveness_score"),
                gaze_proxy_score=result.get("gaze_proxy_score"),
                raw=raw,
            )
        )
        await db.commit()


async def _process_video_frame(
    websocket: WebSocket,
    session_id: uuid.UUID,
    frame_data: str,
    ts_offset_ms: int,
):
    result = await handle_frame(frame_data)
    await websocket.send_json({"type": "facial", "ts_offset_ms": ts_offset_ms, **result})
    await _persist_facial_metric(session_id, ts_offset_ms, result)


async def _persist_accuracy_check(
    session_id: uuid.UUID,
    window_start_ms: int,
    window_end_ms: int,
    result: dict,
):
    async with async_session_maker() as db:
        db.add(
            AccuracyCheck(
                session_id=session_id,
                window_start_ms=window_start_ms,
                window_end_ms=window_end_ms,
                accuracy_score=result.get("accuracy_score"),
                notes=result.get("notes"),
            )
        )
        await db.commit()


async def _send_and_persist_transcript(
    websocket: WebSocket,
    session_id: uuid.UUID,
    audio_pipeline: AudioPipeline,
    text: str,
    is_final: bool,
    ts_offset_ms: int,
    confidence: float | None = None,
    words: list[dict] | None = None,
):
    event = audio_pipeline.on_transcript(text, is_final, ts_offset_ms)
    await websocket.send_json({"type": "transcript", **event})

    if not is_final:
        return

    # Interim Deepgram hypotheses are revised frequently and are useful only
    # for the live UI. Persisting every revision blocked the callback on a DB
    # commit and could delay final transcript processing.
    await _persist_transcript_event(session_id, event, confidence)
    await _persist_transcript_words(session_id, words or [])

    for hit in event.get("keyword_hits", []):
        await websocket.send_json({"type": "keyword_hit", "ts_offset_ms": ts_offset_ms, **hit})
    await _persist_keyword_hits(session_id, event.get("keyword_hits", []), ts_offset_ms)

    if "confidence" in event:
        await websocket.send_json({"type": "confidence", "ts_offset_ms": ts_offset_ms, **event["confidence"]})


async def _handle_live_transcript(
    websocket: WebSocket,
    session_id: uuid.UUID,
    audio_pipeline: AudioPipeline,
    transcript: str,
    is_final: bool,
    confidence: float | None,
    ts_offset_ms: int,
    words: list[dict],
):
    await _send_and_persist_transcript(
        websocket=websocket,
        session_id=session_id,
        audio_pipeline=audio_pipeline,
        text=transcript,
        is_final=is_final,
        ts_offset_ms=ts_offset_ms,
        confidence=confidence,
        words=words,
    )


async def _send_system_message(websocket: WebSocket, message: str):
    await websocket.send_json({"type": "system", "message": message})


async def _maybe_run_accuracy_check(
    websocket: WebSocket,
    session_id: uuid.UUID,
    audio_pipeline: AudioPipeline,
    window_start_ms: int,
    now_ms: int,
) -> int:
    # The OpenAI SDK used by the evaluator is synchronous. Keep it away from
    # the realtime WebSocket event loop.
    result = await asyncio.to_thread(audio_pipeline.accuracy_scorer.flush_and_check)
    if not result:
        return window_start_ms

    await websocket.send_json(
        {
            "type": "accuracy",
            "window_start_ms": window_start_ms,
            "window_end_ms": now_ms,
            **result,
        }
    )
    await _persist_accuracy_check(session_id, window_start_ms, now_ms, result)
    return now_ms


@router.websocket("/ws/session/{session_id}")
async def ws_session(websocket: WebSocket, session_id: uuid.UUID):
    async with async_session_maker() as db:
        session = await db.get(SessionModel, session_id)
        context = await db.get(SessionContext, session_id)
    if not session:
        await websocket.close(code=1008, reason="Session not found")
        return

    await websocket.accept()
    start_ms = int(time.time() * 1000)
    # The stored session topic is authoritative. Do not let a WebSocket query
    # parameter evaluate a session against a different product.
    product_description = context.pitch_goal if context and context.pitch_goal else ""
    explicit_key_terms = context.salesperson_role if context and context.salesperson_role else ""
    audio_pipeline = AudioPipeline(session.product_id, product_description, explicit_key_terms)
    deepgram_session: DeepgramLiveSession | None = None
    pitch_started = False
    pitch_ended = False
    last_frame_ts = 0
    last_accuracy_check_ms = 0
    accuracy_task: asyncio.Task | None = None
    frame_tasks: set[asyncio.Task] = set()
    min_frame_interval_ms = int(1000 / settings.video_frame_sample_hz)

    async def periodic_accuracy_loop():
        nonlocal last_accuracy_check_ms
        while pitch_started:
            await asyncio.sleep(settings.accuracy_check_interval_seconds)
            if not pitch_started:
                return
            now_offset_ms = int(time.time() * 1000) - start_ms
            last_accuracy_check_ms = await _maybe_run_accuracy_check(
                websocket,
                session_id,
                audio_pipeline,
                last_accuracy_check_ms,
                now_offset_ms,
            )

    try:
        while True:
            msg = await websocket.receive_json()
            now_ms = int(time.time() * 1000) - start_ms

            if msg["type"] == "start_pitch":
                pitch_started = True
                pitch_ended = False
                if accuracy_task is None or accuracy_task.done():
                    accuracy_task = asyncio.create_task(periodic_accuracy_loop())
                if deepgram_session is None:
                    deepgram_session = DeepgramLiveSession(
                        on_transcript=lambda text, is_final, confidence, ts_offset_ms, words: _handle_live_transcript(
                            websocket,
                            session_id,
                            audio_pipeline,
                            text,
                            is_final,
                            confidence,
                            ts_offset_ms,
                            words,
                        ),
                        on_error=lambda error: _send_system_message(websocket, error),
                        keywords=audio_pipeline.reference_keywords[:20],
                    )
                    started = await deepgram_session.start()
                    if not started:
                        await _send_system_message(
                            websocket,
                            "Deepgram is not configured. Live transcription is unavailable until DEEPGRAM_API_KEY is set.",
                        )
                await websocket.send_json({"type": "pitch_started", "ts_offset_ms": now_ms})
                continue

            if msg["type"] == "end_pitch":
                pitch_started = False
                if accuracy_task is not None:
                    accuracy_task.cancel()
                if deepgram_session is not None:
                    finalized = await deepgram_session.finalize()
                    if not finalized:
                        await _send_system_message(
                            websocket,
                            "The transcription service did not confirm its final buffer. The report may omit the last few words.",
                        )
                last_accuracy_check_ms = await _maybe_run_accuracy_check(
                    websocket,
                    session_id,
                    audio_pipeline,
                    last_accuracy_check_ms,
                    now_ms,
                )
                pitch_ended = True
                await websocket.send_json({"type": "pitch_ended", "ts_offset_ms": now_ms})
                continue

            if msg["type"] == "video_frame":
                if not pitch_started:
                    continue
                if now_ms - last_frame_ts < min_frame_interval_ms:
                    continue  # drop frames faster than the sample rate
                if len(frame_tasks) >= 2:
                    continue  # protect audio ingestion when facial analysis is busy
                last_frame_ts = now_ms
                task = asyncio.create_task(
                    _process_video_frame(websocket, session_id, msg["data"], now_ms)
                )
                frame_tasks.add(task)
                task.add_done_callback(frame_tasks.discard)

            elif msg["type"] == "audio_chunk":
                if not pitch_started:
                    continue
                if deepgram_session is None:
                    continue
                try:
                    audio_bytes = base64.b64decode(msg["data"])
                except Exception:
                    continue
                await deepgram_session.send_audio(audio_bytes)

            # Developer-only transcript_test injection is intentionally
            # disabled for the user-facing POC. Restore the prior handler
            # with the marked HTML and JavaScript controls if needed.

            elif msg["type"] == "force_accuracy_check":
                if not pitch_started:
                    continue
                last_accuracy_check_ms = await _maybe_run_accuracy_check(
                    websocket,
                    session_id,
                    audio_pipeline,
                    last_accuracy_check_ms,
                    now_ms,
                )

            if pitch_started and now_ms - last_accuracy_check_ms >= settings.accuracy_check_interval_seconds * 1000:
                last_accuracy_check_ms = await _maybe_run_accuracy_check(
                    websocket,
                    session_id,
                    audio_pipeline,
                    last_accuracy_check_ms,
                    now_ms,
                )

    except WebSocketDisconnect:
        # TODO: persist accumulated transcript/facial/keyword events, trigger end-of-session job
        pass
    finally:
        if accuracy_task is not None:
            accuracy_task.cancel()
        if frame_tasks:
            await asyncio.gather(*frame_tasks, return_exceptions=True)
        if deepgram_session is not None:
            if pitch_started and not pitch_ended:
                await deepgram_session.finalize()
            await deepgram_session.finish()
