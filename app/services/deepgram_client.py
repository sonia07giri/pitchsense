"""Async Deepgram live transcription wrapper."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from deepgram import DeepgramClient, LiveOptions, LiveTranscriptionEvents

from app.config import settings

TranscriptCallback = Callable[[str, bool, float | None, int, list[dict]], Awaitable[None]]
ErrorCallback = Callable[[str], Awaitable[None]]


@dataclass
class DeepgramLiveSession:
    on_transcript: TranscriptCallback
    on_error: ErrorCallback | None = None
    keywords: list[str] = field(default_factory=list)

    def __post_init__(self):
        self._client: DeepgramClient | None = None
        self._connection = None
        self._started = False
        self._started_ms: int | None = None
        self._lock = asyncio.Lock()
        self._finalized_event = asyncio.Event()

    async def _report_error(self, message: str) -> None:
        if self.on_error:
            await self.on_error(message)

    async def start(self) -> bool:
        if not settings.deepgram_api_key:
            await self._report_error("Deepgram is not configured. Set DEEPGRAM_API_KEY to enable live transcription.")
            return False

        self._client = DeepgramClient(settings.deepgram_api_key)
        self._connection = self._client.listen.asyncwebsocket.v("1")
        self._started_ms = int(asyncio.get_running_loop().time() * 1000)

        async def handle_transcript(_, result, **__):
            transcript = ""
            confidence = None
            words: list[dict] = []
            try:
                alternatives = getattr(result.channel, "alternatives", []) or []
                if alternatives:
                    top = alternatives[0]
                    transcript = getattr(top, "transcript", "") or ""
                    confidence = getattr(top, "confidence", None)
                    for item in getattr(top, "words", []) or []:
                        read = item.get if isinstance(item, dict) else lambda name, default=None: getattr(item, name, default)
                        words.append(
                            {
                                "word": read("punctuated_word", None) or read("word", ""),
                                "start_ms": round(float(read("start", 0.0)) * 1000),
                                "end_ms": round(float(read("end", 0.0)) * 1000),
                                "confidence": read("confidence", None),
                            }
                        )
            except Exception as exc:  # pragma: no cover - defensive
                await self._report_error(f"Failed to read Deepgram transcript result: {exc}")
                return

            from_finalize = bool(getattr(result, "from_finalize", False))
            if not transcript.strip():
                if from_finalize:
                    self._finalized_event.set()
                return

            is_final = bool(getattr(result, "is_final", False) or getattr(result, "speech_final", False))
            now_ms = int(asyncio.get_running_loop().time() * 1000)
            ts_offset_ms = now_ms - (self._started_ms or now_ms)
            await self.on_transcript(transcript, is_final, confidence, ts_offset_ms, words)
            # This is set only after the transcript callback has completed, so
            # callers know the final text has also been persisted.
            if from_finalize:
                self._finalized_event.set()

        async def handle_error(_, error=None, **__):
            await self._report_error(str(error or "Deepgram transcription error"))

        self._connection.on(LiveTranscriptionEvents.Transcript, handle_transcript)
        self._connection.on(LiveTranscriptionEvents.Error, handle_error)

        options = LiveOptions(
            model="nova-2",
            language="en-US",
            smart_format=True,
            punctuate=True,
            interim_results=True,
            encoding="linear16",
            channels=1,
            sample_rate=16000,
            vad_events=True,
            endpointing=300,
            utterance_end_ms="1000",
            keywords=[f"{term}:2" for term in self.keywords[:20]],
        )

        try:
            await self._connection.start(options)
        except Exception as exc:
            await self._report_error(f"Failed to start Deepgram session: {exc}")
            return False

        self._started = True
        return True

    async def send_audio(self, audio_bytes: bytes) -> bool:
        if not self._started or self._connection is None:
            return False

        async with self._lock:
            try:
                return bool(await self._connection.send(audio_bytes))
            except Exception as exc:
                await self._report_error(f"Failed to send audio to Deepgram: {exc}")
                return False

    async def finalize(self, timeout_seconds: float = 5.0) -> bool:
        if not self._started or self._connection is None:
            return False
        try:
            self._finalized_event.clear()
            sent = bool(await self._connection.finalize())
            if not sent:
                return False
            await asyncio.wait_for(self._finalized_event.wait(), timeout=timeout_seconds)
            return True
        except asyncio.TimeoutError:
            await self._report_error(
                "Transcription finalization timed out; the last spoken words may be incomplete."
            )
            return False
        except Exception as exc:
            await self._report_error(f"Failed to finalize transcription: {exc}")
            return False

    async def finish(self) -> bool:
        if not self._started or self._connection is None:
            return False
        try:
            return bool(await self._connection.finish())
        except Exception:
            return False
