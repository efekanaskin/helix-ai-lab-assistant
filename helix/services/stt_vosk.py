# services/stt_vosk.py — offline speech-to-text (no API quota)

import json
import threading
import wave
from pathlib import Path

from services.config import HELIX_VOSK_MODEL

_model = None
_model_lock = threading.Lock()

# Constrain wake-word pass — small Vosk model often hears "hey helix" as "felix"
_WAKE_GRAMMAR = json.dumps([
    "hey helix",
    "hi helix",
    "hay helix",
    "hey felix",
    "hey heli",
    "hey helix next step",
    "hey helix previous step",
    "hey helix what is",
    "hey helix set a timer",
    "hey helix the experiment has finished",
    "[unk]",
])


def _load_model():
    global _model
    if _model is not None:
        return _model

    with _model_lock:
        if _model is not None:
            return _model

        model_path = Path(HELIX_VOSK_MODEL)
        if not model_path.is_dir():
            raise RuntimeError(
                f"Vosk model not found at {model_path}. "
                "Download vosk-model-small-en-us-0.15 into helix/models/."
            )

        from vosk import Model, SetLogLevel

        SetLogLevel(-1)
        print(f"[STT] Loading Vosk model from {model_path}...")
        _model = Model(str(model_path))
        print("[STT] Vosk model ready")
        return _model


def _transcribe(wav_path, *, grammar=None):
    import time
    from vosk import KaldiRecognizer

    t0 = time.time()
    model = _load_model()

    with wave.open(wav_path, "rb") as wf:
        if wf.getnchannels() != 1 or wf.getsampwidth() != 2:
            raise RuntimeError("Vosk expects mono 16-bit PCM WAV.")

        rec = KaldiRecognizer(model, wf.getframerate())
        rec.SetWords(False)
        if grammar:
            rec.SetGrammar(grammar)

        while True:
            chunk = wf.readframes(8000)
            if not chunk:
                break
            rec.AcceptWaveform(chunk)

        try:
            result = json.loads(rec.FinalResult())
        except json.JSONDecodeError:
            return ""

        text = (result.get("text") or "").strip()
        print(f"[STT] Transcribed in {time.time() - t0:.2f}s: {text!r}")
        return text


def transcribe_wav(wav_path):
    """Full-vocabulary transcription for commands."""
    return _transcribe(wav_path)


def transcribe_wav_wake(wav_path):
    """
    Wake pass uses full vocabulary so one-shot commands keep their tail
    (e.g. "hey helix what is PCR" — grammar mode dropped "PCR" / "DNA").
    Wake detection still uses contains_wake_phrase() in microphone.py.
    """
    return _transcribe(wav_path)


def preload_vosk_model():
    """Load Vosk in background so first voice command is faster."""
    import threading

    def _load():
        try:
            _load_model()
        except Exception as e:
            print(f"[STT] Preload skipped: {e}")

    threading.Thread(target=_load, daemon=True, name="vosk-preload").start()


def ensure_vosk_ready(timeout=120):
    """Block until the Vosk model is loaded (voice daemon should call this first)."""
    import time

    deadline = time.time() + timeout
    while time.time() < deadline:
        if _model is not None:
            return True
        try:
            _load_model()
            return True
        except Exception as e:
            print(f"[STT] Waiting for model: {e}")
            time.sleep(0.5)
    return False
