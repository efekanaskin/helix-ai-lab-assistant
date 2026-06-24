# services/face_state.py — HELIX face state (drives Pi HDMI display via face_display.py)

import threading
import time

from services.config import HELIX_FACE_IDLE_SECONDS

_lock = threading.Lock()
_face = "normal"
_until = 0.0
_last_activity = time.time()

VALID_FACES = frozenset({
    "normal",
    "idle",
    "thinking_listening",
    "done",
    "happy",
    "sad",
})


def touch_activity():
    global _last_activity
    _last_activity = time.time()


def set_face(face, duration_s=None):
    """Set current face. Optional duration_s auto-reverts to normal."""
    global _face, _until
    name = (face or "normal").strip().lower()
    if name not in VALID_FACES:
        name = "normal"
    touch_activity()
    with _lock:
        _face = name
        _until = time.time() + float(duration_s) if duration_s else 0.0

    try:
        from services.face_display import show_face

        show_face(get_effective_face(), bump_activity=False)
    except Exception as e:
        print(f"[FACE] Display update failed: {e}")


def get_effective_face():
    """Resolve timed + idle transitions."""
    global _face, _until
    now = time.time()
    with _lock:
        if _until and now >= _until:
            _face = "normal"
            _until = 0.0
        face = _face
        until = _until
        last = _last_activity

    if face == "thinking_listening":
        return face
    if until and now < until:
        return face
    if now - last > HELIX_FACE_IDLE_SECONDS:
        return "idle"
    return "normal" if face == "idle" else face


def get_face_status():
    face = get_effective_face()
    with _lock:
        until = _until if _until > time.time() else None
    return {
        "success": True,
        "type": "face",
        "face": face,
        "until": until,
        "idle_seconds": HELIX_FACE_IDLE_SECONDS,
    }
