"""
MediaPipe-based facial analysis.

This worker runs off the async event loop. It expects RGB image data and a
Face Landmarker `.task` model file on disk. If the model is missing, the
caller gets a clear error payload rather than a crash.
"""
from pathlib import Path

import cv2
import mediapipe as mp
import numpy as np

from app.config import settings

_face_landmarker = None  # lazy-init, loaded once per worker process


def _get_landmarker():
    if not settings.enable_facial_analysis:
        return None

    model_path = Path(settings.facial_model_path)
    if not model_path.exists():
        raise FileNotFoundError(
            f"Missing MediaPipe model file at {model_path}. "
            "Download face_landmarker.task and set ENABLE_FACIAL_ANALYSIS=true only after it exists."
        )

    global _face_landmarker
    if _face_landmarker is None:
        base_options = mp.tasks.BaseOptions(model_asset_path=str(model_path))
        options = mp.tasks.vision.FaceLandmarkerOptions(
            base_options=base_options,
            output_face_blendshapes=True,
            num_faces=1,
        )
        _face_landmarker = mp.tasks.vision.FaceLandmarker.create_from_options(options)
    return _face_landmarker


def _blendshape_map(result) -> dict[str, float]:
    if not result.face_blendshapes:
        return {}
    return {shape.category_name: shape.score for shape in result.face_blendshapes[0]}


def _score_from_blendshapes(blendshapes: dict[str, float]) -> dict:
    smile = blendshapes.get("mouthSmileLeft", 0.0) + blendshapes.get("mouthSmileRight", 0.0)
    brow_raise = blendshapes.get("browInnerUp", 0.0)
    mouth_open = blendshapes.get("jawOpen", 0.0)
    eye_look_away = blendshapes.get("eyeLookOutLeft", 0.0) + blendshapes.get("eyeLookOutRight", 0.0)
    cheek_lift = blendshapes.get("cheekSquintLeft", 0.0) + blendshapes.get("cheekSquintRight", 0.0)

    engagement_score = min(100.0, (smile * 85) + (cheek_lift * 35) + (brow_raise * 20))
    expressiveness_score = min(100.0, (smile * 60) + (brow_raise * 45) + (mouth_open * 25))
    gaze_proxy_score = max(0.0, 100.0 - (eye_look_away * 100))

    return {
        "engagement_score": round(engagement_score, 1),
        "expressiveness_score": round(expressiveness_score, 1),
        "gaze_proxy_score": round(gaze_proxy_score, 1),
        "raw": {
            "smile": round(smile, 4),
            "brow_raise": round(brow_raise, 4),
            "mouth_open": round(mouth_open, 4),
            "eye_look_away": round(eye_look_away, 4),
            "cheek_lift": round(cheek_lift, 4),
            "blendshapes": blendshapes,
        },
    }


def process_frame(frame_bgr: np.ndarray) -> dict:
    """Returns rolling facial signal for one sampled frame."""
    if frame_bgr is None or frame_bgr.size == 0:
        return {
            "engagement_score": None,
            "expressiveness_score": None,
            "gaze_proxy_score": None,
            "error": "invalid frame data",
        }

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

    frame_rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
    mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=frame_rgb)
    result = landmarker.detect(mp_image)
    blendshapes = _blendshape_map(result)

    if not blendshapes:
        return {
            "engagement_score": 0.0,
            "expressiveness_score": 0.0,
            "gaze_proxy_score": 0.0,
            "raw": {
                "blendshapes": {},
                "note": "no face detected",
            },
        }

    return _score_from_blendshapes(blendshapes)
