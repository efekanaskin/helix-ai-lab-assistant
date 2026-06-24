# services/speaker.py

import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from services.audio_lock import audio_lock
from services.config import (
    HELIX_ALSA_DEVICE,
    HELIX_PIPER_MODEL,
    HELIX_TTS_ENGINE,
    HELIX_TTS_SPEED,
    HELIX_TTS_VOICE,
    USE_REAL_HARDWARE,
)

# =====================================================
# SPEAKER / TEXT TO SPEECH (MAX98357A via I2S)
# Piper (neural) or espeak-ng (fallback)
# =====================================================

SOUNDS_DIR = Path(__file__).resolve().parent.parent / "assets" / "sounds"
LAST_SAID_PATH = SOUNDS_DIR / "last_said.wav"
_last_said_lock = threading.Lock()

_ACK_TEXT = {
    "yes": "Yes.",
    "welcome": "Welcome back.",
    "session_started": "HELIX session started.",
    "timer_finished": "The timer has finished.",
    "timer_started": "Timer started.",
    "timer_started_30s": "Timer started for thirty seconds.",
    "timer_started_1m": "Timer started for one minute.",
    "timer_started_5m": "Timer started for five minutes.",
    "timer_started_10m": "Timer started for ten minutes.",
    "timer_started_30m": "Timer started for thirty minutes.",
    "timer_cancelled": "Timer cancelled.",
}

_TIMER_STARTED_KEYS = {
    30: "timer_started_30s",
    60: "timer_started_1m",
    300: "timer_started_5m",
    600: "timer_started_10m",
    1800: "timer_started_30m",
}


def text_for_speech(text):
    """
    Strip markdown and symbols so TTS does not say 'asterisk' or read decorations.
    """
    if text is None:
        return ""

    t = str(text).strip()
    if not t:
        return ""

    # Markdown emphasis
    t = re.sub(r"\*\*([^*]+)\*\*", r"\1", t)
    t = re.sub(r"\*([^*]+)\*", r"\1", t)
    t = re.sub(r"__([^_]+)__", r"\1", t)
    t = re.sub(r"_([^_]+)_", r"\1", t)
    t = re.sub(r"`([^`]+)`", r"\1", t)

    # Headers and list markers
    t = re.sub(r"^#+\s*", "", t, flags=re.MULTILINE)
    t = re.sub(r"^\s*[-*•]\s+", "", t, flags=re.MULTILINE)
    t = re.sub(r"^\s*\d+[.)]\s+", "", t, flags=re.MULTILINE)

    # Stray markup characters
    t = t.replace("**", "").replace("*", "").replace("_", " ")

    # Common UI / lab symbols (often read badly)
    t = re.sub(r"[⚠️📋🌡💧⏱▶✓✗→←—–•·|]", " ", t)

    # URLs and emails
    t = re.sub(r"https?://\S+", "", t)
    t = re.sub(r"\S+@\S+", "", t)

    # Collapse repeated punctuation
    t = re.sub(r"!{2,}", ".", t)
    t = re.sub(r"\?{2,}", "?", t)
    t = re.sub(r"\.{3,}", ".", t)

    # Normalize whitespace
    t = re.sub(r"\s+", " ", t).strip()
    return t


def save_last_said(wav_path):
    """Overwrite last_said.wav so repeat commands can replay instantly."""
    src = Path(wav_path)
    if not src.is_file():
        return False
    try:
        SOUNDS_DIR.mkdir(parents=True, exist_ok=True)
        with _last_said_lock:
            shutil.copy2(src, LAST_SAID_PATH)
        return True
    except OSError as e:
        print(f"[SPEAKER] last_said save failed: {e}")
        return False


def play_last_said():
    """Replay the most recent spoken audio without re-synthesizing."""
    if not LAST_SAID_PATH.is_file():
        return False

    if not USE_REAL_HARDWARE:
        print("[SPEAKER] last_said replay")
        return True

    device = _find_i2s_device()
    with audio_lock():
        try:
            subprocess.run(
                ["aplay", "-q", "-D", device, str(LAST_SAID_PATH)],
                check=True,
                timeout=300,
                capture_output=True,
                text=True,
            )
            print(f"[SPEAKER] last_said replay ({device})")
            return True
        except Exception as e:
            print(f"[SPEAKER] last_said replay failed: {e}")
            return False
        finally:
            time.sleep(0.08)


def _ensure_cached_sound(name):
    """Create short ack clips once (yes.wav) instead of Piper on every wake."""
    wav_path = SOUNDS_DIR / f"{name}.wav"
    if wav_path.is_file():
        return wav_path

    text = _ACK_TEXT.get(name)
    if not text:
        return None

    SOUNDS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        _synthesize_wav(text, str(wav_path))
        print(f"[SPEAKER] Cached sound created: {wav_path}")
        return wav_path
    except Exception as e:
        print(f"[SPEAKER] Could not create cached sound {name}: {e}")
        return None


def play_timer_started(seconds):
    """Instant timer-start ack — preset durations use dedicated clips."""
    try:
        seconds = int(seconds)
    except (TypeError, ValueError):
        seconds = 0
    key = _TIMER_STARTED_KEYS.get(seconds, "timer_started")
    play_cached_sound(key)


def synthesize_spoken_wav(text, wav_path, *, engine=None, piper_model=None):
    """Write spoken text to a WAV file. Returns True on success."""
    spoken = text_for_speech(text)
    if not spoken:
        return False
    try:
        use_engine = (engine or HELIX_TTS_ENGINE or "piper").lower().strip()
        if use_engine == "espeak":
            _synthesize_espeak_wav(spoken, wav_path)
        else:
            _synthesize_wav(spoken, wav_path, piper_model=piper_model)
        return True
    except Exception as e:
        print(f"[SPEAKER] WAV synthesis failed: {e}")
        return False


def synthesize_espeak_wav(text, wav_path):
    """Fast espeak WAV — used when Piper cache is not ready yet."""
    return synthesize_spoken_wav(text, wav_path, engine="espeak")


def play_wav_file(wav_path):
    """Play an existing WAV file through the lab speaker."""
    path = Path(wav_path)
    if not path.is_file():
        raise FileNotFoundError(path)

    save_last_said(path)

    if not USE_REAL_HARDWARE:
        print(f"[SPEAKER] wav:{path.name}")
        return

    device = _find_i2s_device()
    with audio_lock():
        try:
            subprocess.run(
                ["aplay", "-q", "-D", device, str(path)],
                check=True,
                timeout=300,
                capture_output=True,
                text=True,
            )
            print(f"[SPEAKER] wav ({device}): {path.name}")
        finally:
            time.sleep(0.08)


def play_cached_sound(name):
    """
    Play a pre-generated WAV (e.g. yes) — instant wake ack, no TTS latency.
    Falls back to speak_response for that phrase if the file is missing.
    """
    wav_path = _ensure_cached_sound(name)
    if not wav_path:
        fallback = (_ACK_TEXT.get(name) or name).rstrip(".")
        speak_response(fallback)
        return

    save_last_said(wav_path)

    if not USE_REAL_HARDWARE:
        print(f"[SPEAKER] cached:{name}")
        return

    device = _find_i2s_device()
    with audio_lock():
        try:
            subprocess.run(
                ["aplay", "-q", "-D", device, str(wav_path)],
                check=True,
                timeout=30,
                capture_output=True,
                text=True,
            )
            print(f"[SPEAKER] cached:{name} ({device})")
        except Exception as e:
            print(f"[SPEAKER] Cached play failed ({name}), using TTS: {e}")
            speak_response(_ACK_TEXT.get(name, name))
        finally:
            time.sleep(0.08)


def speak_response(text):
    """
    Speaks text through the speaker.
    Default: Piper en_US-lessac-medium (natural neural voice).
    Fallback: espeak-ng if Piper unavailable.
    """

    spoken = text_for_speech(text)
    if not spoken:
        return ""

    try:
        if USE_REAL_HARDWARE:
            _real_speaker(spoken)
        else:
            _simulate_speaker(spoken)

        return f"Speaker: {spoken}"

    except Exception as e:
        print(f"[SPEAKER] Error: {e}")
        return f"Speaker Error: {str(e)}"


def _simulate_speaker(text):
    print(f"[SPEAKER] {text}")


def _find_i2s_device():
    """googlevoicehat card from aplay -l, or HELIX_ALSA_DEVICE override."""
    if HELIX_ALSA_DEVICE:
        return HELIX_ALSA_DEVICE

    try:
        out = subprocess.run(
            ["aplay", "-l"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        for line in out.stdout.splitlines():
            low = line.lower()
            if "googlevoicehat" in low or "sndrpigooglevoi" in low:
                m = re.search(r"card (\d+):", line)
                if m:
                    return f"plughw:{m.group(1)},0"
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as e:
        print(f"[SPEAKER] aplay -l failed: {e}")

    return "plughw:2,0"


def _espeak_binary():
    return shutil.which("espeak-ng") or shutil.which("espeak")


def _synthesize_wav(text, wav_path, *, piper_model=None):
    engine = (HELIX_TTS_ENGINE or "piper").lower().strip()

    if engine == "piper":
        try:
            from services.tts_piper import piper_available, synthesize_wav_file

            model = piper_model or HELIX_PIPER_MODEL
            if piper_available(model):
                synthesize_wav_file(text, wav_path, model_path=model)
                return "piper"
        except Exception as e:
            print(f"[SPEAKER] Piper failed, using espeak: {e}")

    return _synthesize_espeak_wav(text, wav_path)


def _synthesize_espeak_wav(text, wav_path):
    espeak = _espeak_binary()
    if not espeak:
        raise RuntimeError(
            "No TTS available. Install piper-tts or: sudo apt install -y espeak-ng"
        )

    subprocess.run(
        [
            espeak,
            "-w",
            wav_path,
            "-v",
            HELIX_TTS_VOICE,
            "-s",
            str(HELIX_TTS_SPEED),
            "-a",
            "200",
            text,
        ],
        check=True,
        timeout=120,
        capture_output=True,
        text=True,
    )
    return "espeak"


def _real_speaker(text):
    """
    MAX98357A on Pi I2S (shared BCLK/LRC with INMP441).
    Piper: natural neural voice (recommended).
    espeak: robotic fallback.
    """
    if text is None:
        return

    device = _find_i2s_device()
    wav_path = None

    with audio_lock():
        try:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
                wav_path = f.name

            engine = _synthesize_wav(text, wav_path)

            subprocess.run(
                ["aplay", "-q", "-D", device, wav_path],
                check=True,
                timeout=300,
                capture_output=True,
                text=True,
            )
            print(
                f"[SPEAKER] {engine} ({device}): "
                f"{text[:80]}{'…' if len(text) > 80 else ''}"
            )
            save_last_said(wav_path)

        finally:
            if wav_path and os.path.isfile(wav_path):
                try:
                    os.unlink(wav_path)
                except OSError:
                    pass
            time.sleep(0.15)
