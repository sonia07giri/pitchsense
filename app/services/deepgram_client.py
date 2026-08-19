"""
Thin wrapper around Deepgram's streaming (live) transcription API.
TODO: fill in with the deepgram-sdk v3 LiveClient once DEEPGRAM_API_KEY is set —
this is the shape to build against, not yet wired to a live connection.
"""
from deepgram import DeepgramClient, LiveOptions
from app.config import settings


def make_live_connection(on_transcript_callback):
    """
    Returns a Deepgram live connection. Caller forwards raw audio bytes into it
    via connection.send(chunk), and on_transcript_callback(text, is_final, confidence, ts_offset_ms)
    fires as results stream back.
    TODO: wire event handlers (on_message, on_error, on_close) — see Deepgram SDK docs.
    """
    client = DeepgramClient(settings.deepgram_api_key)
    connection = client.listen.live.v("1")
    options = LiveOptions(
        model="nova-2",
        language="en-US",
        smart_format=True,
        interim_results=True,
        encoding="linear16",
        sample_rate=16000,
    )
    # TODO: connection.on(LiveTranscriptionEvents.Transcript, ...) -> on_transcript_callback
    connection.start(options)
    return connection
