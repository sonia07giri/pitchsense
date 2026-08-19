"""
MediaPipe-based facial analysis. Runs per sampled frame (see config.video_frame_sample_hz).
CPU-bound — always call via run_in_executor from the WebSocket handler, never inline
on the async event loop.

TODO: swap the placeholder metric computation for real landmark math once the
MediaPipe Face Landmarker model file is downloaded and validated on sample footage.
"""
import numpy as np
import mediapipe as mp

from app.config import settings

_face_landmarker = None  # lazy-init, loaded once per worker process


def _get_landmarker():
    if not settings.enable_facial_analysis:
        return None

    global _face_landmarker
    if _face_landmarker is None:
        # TODO: point at a local .task model file (download from MediaPipe model zoo)
        base_options = mp.tasks.BaseOptions(model_asset_path="models/face_landmarker.task")
        options = mp.tasks.vision.FaceLandmarkerOptions(
            base_options=base_options,
            output_face_blendshapes=True,
            num_faces=1,
        )
        _face_landmarker = mp.tasks.vision.FaceLandmarker.create_from_options(options)
    return _face_landmarker


def process_frame(frame_bgr: np.ndarray) -> dict:
    """Returns rolling facial signal for one sampled frame. Called off the event loop."""
    try:
        landmarker = _get_landmarker()
    except Exception as exc:
        return {
            "engagement_score": None,
            "expressiveness_score": None,
            "gaze_proxy_score": None,
            "error": f"facial analysis unavailable: {exc}",
        }

    if landmarker is None:
        return {
            "engagement_score": None,
            "expressiveness_score": None,
            "gaze_proxy_score": None,
            "error": "facial analysis disabled",
        }

    mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=frame_bgr)
    result = landmarker.detect(mp_image)

    if not result.face_blendshapes:
        return {"engagement_score": None, "expressiveness_score": None, "gaze_proxy_score": None}

    blendshapes = {b.category_name: b.score for b in result.face_blendshapes[0]}
    # TODO: replace with a validated formula — this is a placeholder mapping
    smile = blendshapes.get("mouthSmileLeft", 0) + blendshapes.get("mouthSmileRight", 0)
    brow_raise = blendshapes.get("browInnerUp", 0)
    eye_look_away = blendshapes.get("eyeLookOutLeft", 0) + blendshapes.get("eyeLookOutRight", 0)

    return {
        "engagement_score": round(min(100, smile * 150), 1),
        "expressiveness_score": round(min(100, (smile + brow_raise) * 100), 1),
        "gaze_proxy_score": round(max(0, 100 - eye_look_away * 100), 1),
        "raw": blendshapes,
    }
