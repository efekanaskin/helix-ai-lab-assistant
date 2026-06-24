# services/tts_piper.py — Piper neural TTS (en_US-lessac-medium)

import threading
import wave
from pathlib import Path

from services.config import HELIX_PIPER_MODEL

_voice = None
_voice_lock = threading.Lock()


def _resolve_json(model_path):
    p = Path(model_path)
    for candidate in (Path(str(p) + ".json"), p.with_suffix(".onnx.json")):
        if candidate.is_file():
            return candidate
    return None


def piper_available(model_path=None):
    model = Path(model_path or HELIX_PIPER_MODEL)
    if not model.is_file():
        return False
    if not _resolve_json(model):
        return False
    try:
        import piper  # noqa: F401
        return True
    except ImportError:
        return False


def _get_voice(model_path=None):
    global _voice
    model_path = str(model_path or HELIX_PIPER_MODEL)

    if _voice is not None:
        return _voice

    with _voice_lock:
        if _voice is not None:
            return _voice

        from piper import PiperVoice

        path = Path(model_path)
        if not path.is_file():
            raise RuntimeError(f"Piper model not found: {path}")

        print(f"[PIPER] Loading voice model {path.name}...")
        _voice = PiperVoice.load(model_path)
        print(f"[PIPER] Voice ready: {path.name}")
        return _voice


def synthesize_wav_file(text, wav_path, *, model_path=None):
    """Write spoken text to a WAV file using Piper."""
    voice = _get_voice(model_path)
    with wave.open(wav_path, "wb") as wf:
        voice.synthesize_wav(text, wf)


def preload_piper_voice():
    """Load Piper model in background so first spoken reply is faster."""
    def _load():
        try:
            _get_voice()
        except Exception as e:
            print(f"[PIPER] Preload skipped: {e}")

    threading.Thread(target=_load, daemon=True, name="piper-preload").start()
