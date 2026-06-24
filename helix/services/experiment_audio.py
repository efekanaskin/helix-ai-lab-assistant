# services/experiment_audio.py — pre-generated step WAVs for guided experiments

import hashlib
import os
import shutil
import tempfile
import threading
from pathlib import Path

from services.config import HELIX_EXPERIMENT_TTS, USE_REAL_HARDWARE
from services.speaker import (
    SOUNDS_DIR,
    play_wav_file,
    synthesize_espeak_wav,
    synthesize_spoken_wav,
    text_for_speech,
)

EXPERIMENT_AUDIO_DIR = SOUNDS_DIR / "experiments"
_synth_lock = threading.Lock()


def _user_audio_dir(username):
    key = hashlib.sha256((username or "guest").encode()).hexdigest()[:16]
    return EXPERIMENT_AUDIO_DIR / key


def _step_wav_path(username, step_num):
    return _user_audio_dir(username) / f"step_{int(step_num):02d}.wav"


def step_spoken_text(step):
    """Shorter text = faster Piper synthesis (instruction only, no Step N prefix)."""
    instruction = (step or {}).get("instruction") or ""
    if instruction:
        return text_for_speech(instruction)
    line = (step or {}).get("line") or ""
    return text_for_speech(line)


def _experiment_tts_engine():
    engine = (HELIX_EXPERIMENT_TTS or "piper").lower().strip()
    return engine if engine in ("piper", "espeak") else "piper"


def ensure_step_wav(username, step, step_num):
    """Create step WAV if missing. Returns path or None."""
    text = step_spoken_text(step)
    if not text:
        return None

    wav_path = _step_wav_path(username, step_num)
    if wav_path.is_file():
        return wav_path

    wav_path.parent.mkdir(parents=True, exist_ok=True)
    engine = _experiment_tts_engine()

    with _synth_lock:
        if wav_path.is_file():
            return wav_path
        if not synthesize_spoken_wav(text, str(wav_path), engine=engine):
            return None

    print(f"[EXP-AUDIO] Created {wav_path.name} ({engine})")
    return wav_path


def _play_espeak_now(text):
    """~1s fallback when Piper cache is not ready."""
    fast_path = tempfile.mktemp(suffix=".wav")
    try:
        if not synthesize_espeak_wav(text, fast_path):
            return False
        play_wav_file(fast_path)
        return True
    finally:
        try:
            os.unlink(fast_path)
        except OSError:
            pass


def play_experiment_step(username, step, step_num):
    """Play step audio with Piper (or espeak only if HELIX_EXPERIMENT_TTS=espeak)."""
    text = step_spoken_text(step)
    if not text:
        print(f"[EXP-AUDIO] No audio for step {step_num}")
        return False

    if _experiment_tts_engine() == "espeak":
        if USE_REAL_HARDWARE:
            return _play_espeak_now(text)
        print(f"[EXP-AUDIO] step {step_num}: {text}")
        return True

    wav_path = ensure_step_wav(username, step, step_num)
    if not wav_path:
        print(f"[EXP-AUDIO] Piper failed for step {step_num}")
        return False

    if USE_REAL_HARDWARE:
        play_wav_file(wav_path)
    else:
        print(f"[EXP-AUDIO] step {step_num}: {text}")
    return True


def prefetch_next_step(username, session, current_step_num):
    """Backward-compatible alias — prefetches all steps after the current one."""
    prefetch_remaining_steps(username, session, current_step_num)


def prefetch_remaining_steps(username, session, current_step_num):
    """Generate WAVs for every step after current_step_num (one background thread)."""
    steps = (session or {}).get("steps") or []
    start = int(current_step_num) + 1
    if start > len(steps):
        return

    def _work():
        for step_num in range(start, len(steps) + 1):
            try:
                step = steps[step_num - 1]
                ensure_step_wav(username, step, step_num)
            except Exception as e:
                print(f"[EXP-AUDIO] Prefetch step {step_num} failed: {e}")

    threading.Thread(
        target=_work,
        daemon=True,
        name="exp-prefetch-remaining",
    ).start()


def cleanup_experiment_audio(username):
    """Remove cached step WAVs when the experiment ends or a new one is generated."""
    audio_dir = _user_audio_dir(username)
    if audio_dir.is_dir():
        try:
            shutil.rmtree(audio_dir)
            print(f"[EXP-AUDIO] Cleaned {audio_dir}")
        except OSError as e:
            print(f"[EXP-AUDIO] Cleanup failed: {e}")
