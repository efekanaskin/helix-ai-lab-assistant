# services/microphone.py

import os
import re
import struct
import subprocess
import tempfile
import time
import wave

from services.audio_lock import audio_lock
from services.config import (
    HELIX_COMMAND_SECONDS,
    HELIX_MIC_DEVICE,
    HELIX_MIC_MIN_PEAK,
    HELIX_WAKE_SECONDS,
    USE_REAL_HARDWARE,
)

WAKE_PHRASES = (
    "hey helix",
    "hay helix",
    "hey heliks",
    "hey heli",
    "hi helix",
    "hey felix",  
    "hi felix",
    "hey he likes", 
    "hey he licks",
    "hi he likes",
    "hi he licks",
    "hey unique",
    "hi unique",
    "hey unix",
    "hi unix",
    "he helix",
    "he he helix",
    "he leads",
    "he he leads",
    "hey he leads",
    "hi he leads",
    "harry helix",
    "hey hell",
    "hey he'll",
    "hi hell",
    "say hell",
    "say he'll",
    "say helix",
)

_WAKE_GREETING = r"(?:hey|hi|hay|he|harry|say)"
_WAKE_NAME = (
    r"(?:helix|heli\w*|heliks|felix|hells?|he\s+leads?|unique|unix|he\s+li(?:ke|ck)s?)"
)
_WAKE_HE_SLIP_RE = re.compile(
    r"\b(?:hey|hi|hay|he|harry|say)\s+(?:he\s+)?"
    r"(?:leads?|hells?|helix|heli\w*|heliks|felix|unique|unix)\b",
    re.IGNORECASE,
)
_WAKE_PREFIX_RE = re.compile(
    rf"^\s*{_WAKE_GREETING}\s+{_WAKE_NAME}\b\s*",
    re.IGNORECASE,
)
_WAKE_ANYWHERE_RE = re.compile(
    rf"\b{_WAKE_GREETING}\s+{_WAKE_NAME}\b",
    re.IGNORECASE,
)

# =====================================================
# MICROPHONE / SPEECH TO TEXT
# =====================================================


def contains_wake_phrase(text):
    if not text:
        return False
    lower = text.lower().strip()
    words = re.findall(r"[a-z]+", lower)

    if any(phrase in lower for phrase in WAKE_PHRASES):
        return True

    if _WAKE_ANYWHERE_RE.search(lower):
        return True

    if _WAKE_HE_SLIP_RE.search(lower):
        return True

    # STT sometimes drops greeting and starts directly with "helix ..."
    if words and _is_helix_like(words[0]):
        return True

    # Legacy Vosk variants (e.g. "hey heli...")
    if "hey" in lower and any(w in lower for w in ("helix", "heli", "heliks", "felix")):
        return True
    if re.search(r"\bhey\s+\w*li\w*\b", lower):
        return True

    # Fuzzy fallback: accept "hey/he/harry/say <close-to-helix>" for STT slips.
    for i in range(len(words) - 1):
        if words[i] in ("hey", "hi", "hay", "he", "harry", "say"):
            candidate = words[i + 1]
            if _is_helix_like(candidate):
                return True
            # "he he leads" — second word is also "he"
            if candidate == "he" and i + 2 < len(words) and _is_helix_like(words[i + 2]):
                return True

    return False


def strip_wake_phrase(text):
    if not text:
        return ""
    result = text.strip()
    for phrase in sorted(WAKE_PHRASES, key=len, reverse=True):
        result = re.sub(re.escape(phrase), "", result, flags=re.IGNORECASE)
    result = _WAKE_PREFIX_RE.sub("", result)
    result = _WAKE_ANYWHERE_RE.sub("", result, count=1)
    result = _WAKE_HE_SLIP_RE.sub("", result, count=1)
    # Greeting-less wake prefix fallback, e.g. "helix explain pcr"
    result = re.sub(
        r"^\s*(?:helix|heli\w*|heliks|felix|hells?|leads?|unique|unix)\b\s*",
        "",
        result,
        flags=re.IGNORECASE,
    )
    result = re.sub(
        r"^\s*(?:hey|hi|hay|he|harry|say)\s+(?:he\s+)?"
        r"(?:leads?|hells?|helix|heli\w*|heliks|felix|unique|unix)\b\s*",
        "",
        result,
        flags=re.IGNORECASE,
    )
    return re.sub(r"^\s*[,.]?\s*", "", result).strip()


def _is_helix_like(word):
    word = (word or "").lower().strip()
    if not word:
        return False

    if word in ("hello", "help", "helps", "helped", "helping"):
        return False

    if word in (
        "helix", "heli", "heliks", "felix", "unique", "unix",
        "leads", "lead", "hell", "hells",
    ):
        return True

    if word.startswith("lead") or word.startswith("hell"):
        return True

    if "fel" in word or "lik" in word:
        return True

    if word.startswith("heli") or word.startswith("hel"):
        return True

    # Tiny edit-distance fallback against "helix" (distance <= 2).
    target = "helix"
    if abs(len(word) - len(target)) > 2:
        return False
    return _levenshtein(word, target) <= 2


def _levenshtein(a, b):
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            cur.append(min(
                prev[j] + 1,      # delete
                cur[j - 1] + 1,   # insert
                prev[j - 1] + cost,  # replace
            ))
        prev = cur
    return prev[-1]


def listen_and_transcribe(timeout=5, phrase_time_limit=None):
    """Listen and transcribe a full command (open vocabulary)."""
    try:
        if USE_REAL_HARDWARE:
            seconds = phrase_time_limit or timeout or HELIX_COMMAND_SECONDS
            seconds = max(2, min(int(seconds), 15))
            return _real_microphone(seconds=seconds, wake_mode=False)
        return _simulate_microphone()
    except Exception as e:
        return {
            "success": False,
            "type": "microphone",
            "hardware_connected": False,
            "error": str(e),
        }


def listen_for_wake():
    """Listen for Hey Helix using grammar-constrained Vosk."""
    try:
        if USE_REAL_HARDWARE:
            return _real_microphone(seconds=HELIX_WAKE_SECONDS, wake_mode=True)
        return _simulate_microphone()
    except Exception as e:
        return {
            "success": False,
            "type": "microphone",
            "hardware_connected": False,
            "error": str(e),
        }


def listen_short(timeout=3, phrase_time_limit=5):
    return listen_for_wake()


def _simulate_microphone():
    print("[MICROPHONE] Simulation active — no real audio captured")
    return {
        "success": True,
        "type": "microphone",
        "hardware_connected": False,
        "text": None,
        "message": "Microphone simulation active.",
    }


def _mic_device():
    return (HELIX_MIC_DEVICE or "plughw:0,0").strip()


def _wav_peak_amplitude(wav_path):
    with wave.open(wav_path, "rb") as wf:
        frames = wf.readframes(wf.getnframes())
    if not frames:
        return 0
    samples = struct.unpack("<" + "h" * (len(frames) // 2), frames)
    return max(abs(s) for s in samples) if samples else 0


def _record_wav(seconds):
    device = _mic_device()
    wav_path = tempfile.mktemp(suffix=".wav")
    # arecord -d only accepts whole seconds on this Pi build
    record_secs = max(2, min(int(round(float(seconds))), 15))

    with audio_lock():
        try:
            result = subprocess.run(
                [
                    "arecord",
                    "-q",
                    "-D",
                    device,
                    "-f",
                    "S16_LE",
                    "-r",
                    "16000",
                    "-c",
                    "1",
                    "-d",
                    str(record_secs),
                    wav_path,
                ],
                capture_output=True,
                text=True,
                timeout=record_secs + 15,
            )
            if result.returncode != 0:
                err = (result.stderr or result.stdout or "arecord failed").strip()
                raise RuntimeError(f"Microphone capture failed: {err}")

            if not os.path.isfile(wav_path) or os.path.getsize(wav_path) < 100:
                raise RuntimeError("Microphone recorded empty audio.")

            peak = _wav_peak_amplitude(wav_path)
            if peak < HELIX_MIC_MIN_PEAK:
                try:
                    os.unlink(wav_path)
                except OSError:
                    pass
                return None, peak

            return wav_path, peak
        except Exception:
            if os.path.isfile(wav_path):
                try:
                    os.unlink(wav_path)
                except OSError:
                    pass
            raise
        finally:
            time.sleep(0.1)


def _transcribe_wav(wav_path, *, wake_mode=False):
    from services.stt_vosk import transcribe_wav, transcribe_wav_wake

    if wake_mode:
        return transcribe_wav_wake(wav_path).strip()
    return transcribe_wav(wav_path).strip()


def _real_microphone(seconds=2.5, *, wake_mode=False):
    wav_path = None
    try:
        mode = "wake" if wake_mode else "command"
        t0 = time.time()
        print(f"[MICROPHONE] Recording {seconds}s ({mode}) from {_mic_device()}...")
        wav_path, peak = _record_wav(seconds)
        record_s = time.time() - t0
        if wav_path is None:
            print(f"[MICROPHONE] Audio too quiet (peak={peak}, {record_s:.1f}s)")
            return {
                "success": False,
                "type": "microphone",
                "hardware_connected": True,
                "text": None,
                "message": (
                    "No speech detected (low volume). "
                    "Try speaking louder or lower HELIX_MIC_MIN_PEAK in .env."
                ),
            }

        try:
            t1 = time.time()
            text = _transcribe_wav(wav_path, wake_mode=wake_mode)
            print(f"[MICROPHONE] STT took {time.time() - t1:.2f}s (record {record_s:.1f}s)")
        except RuntimeError as e:
            return {
                "success": False,
                "type": "microphone",
                "hardware_connected": True,
                "text": None,
                "message": str(e),
            }

        if not text:
            return {
                "success": False,
                "type": "microphone",
                "hardware_connected": True,
                "text": None,
                "message": "Could not understand the audio. Please speak clearly.",
            }

        print(f"[MICROPHONE] Heard ({mode}): {text}")
        return {
            "success": True,
            "type": "microphone",
            "hardware_connected": True,
            "text": text,
            "message": f"Heard: {text}",
        }

    finally:
        if wav_path and os.path.isfile(wav_path):
            try:
                os.unlink(wav_path)
            except OSError:
                pass
