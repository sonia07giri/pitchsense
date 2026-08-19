"""Decodes incoming frame bytes and dispatches facial analysis off the event loop."""
import asyncio
import base64
from concurrent.futures import ThreadPoolExecutor
import cv2
import numpy as np

from app.realtime.facial_worker import process_frame

_executor = ThreadPoolExecutor(max_workers=2)  # tune per expected concurrent sessions


async def handle_frame(frame_b64: str) -> dict:
    frame_bytes = base64.b64decode(frame_b64)
    arr = np.frombuffer(frame_bytes, dtype=np.uint8)
    frame_bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)

    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_executor, process_frame, frame_bgr)
