# services/voice.py — "Hey Helix" wake word + voice command execution

import threading

from services.brain import handle_voice_input
from services.config import HELIX_COMMAND_SECONDS, USE_REAL_HARDWARE
from services.microphone import (
    contains_wake_phrase,
    listen_and_transcribe,
    listen_for_wake,
    strip_wake_phrase,
)
from services.output import speak_response, update_oled_display
from services.face_state import set_face

_daemon_thread = None
_daemon_stop = threading.Event()
_daemon_user = None
_daemon_running = False


def voice_status():
    alive = _daemon_thread.is_alive() if _daemon_thread else False
    return {
        "success": True,
        "type": "voice",
        "daemon_running": _daemon_running and alive,
        "hardware": USE_REAL_HARDWARE,
        "wake_phrase": "Hey Helix",
        "user": _daemon_user,
    }


def stop_voice_daemon():
    global _daemon_running, _daemon_thread
    _daemon_stop.set()
    if _daemon_thread and _daemon_thread.is_alive():
        _daemon_thread.join(timeout=2)
    _daemon_thread = None
    _daemon_running = False
    update_oled_display("HELIX ready")
    return {
        "success": True,
        "type": "voice",
        "message": "Voice assistant stopped.",
    }


def _speak_async(text):
    threading.Thread(
        target=speak_response,
        args=(text,),
        daemon=True,
        name="helix-speak",
    ).start()


def start_voice_daemon(username):
    global _daemon_thread, _daemon_user, _daemon_running

    if not USE_REAL_HARDWARE:
        return {
            "success": False,
            "type": "voice",
            "message": "Pi microphone daemon needs real hardware.",
        }

    stop_voice_daemon()
    _daemon_stop.clear()
    _daemon_user = username
    _daemon_running = True
    _daemon_thread = threading.Thread(target=_daemon_loop, daemon=True, name="helix-voice")
    _daemon_thread.start()

    update_oled_display("Hey Helix + question")

    return {
        "success": True,
        "type": "voice",
        "message": "Listening for Hey Helix on the lab microphone.",
    }


def _daemon_loop():
    global _daemon_running

    from services.stt_vosk import ensure_vosk_ready

    print("[VOICE] Waiting for Vosk model...")
    if not ensure_vosk_ready():
        print("[VOICE] Vosk not ready — daemon stopping")
        _daemon_running = False
        return

    print("[VOICE] Daemon started — listening for Hey Helix")

    while not _daemon_stop.is_set():
        result = listen_for_wake()
        if _daemon_stop.is_set():
            break

        if result.get("error"):
            print(f"[VOICE] Mic error: {result['error']}")
            continue

        text = (result.get("text") or "").strip()
        if text:
            print(f"[VOICE] Heard: {text!r}")

        if not text or not contains_wake_phrase(text):
            continue

        print("[VOICE] Wake phrase detected")
        set_face("thinking_listening")

        command = strip_wake_phrase(text)

        if not command:
            # Single-shot mode: command must come in same utterance as wake phrase.
            update_oled_display("Hey Helix + question")
            set_face("normal")
            continue

        print(f"[VOICE] Command: {command!r}")
        update_oled_display("Working...")
        try:
            handle_voice_input(command, username=_daemon_user)
        except Exception as e:
            print(f"[VOICE] Daemon error: {e}")
            speak_response("Something went wrong.")
        finally:
            set_face("normal")
            update_oled_display("Hey Helix + question")

    _daemon_running = False
    print("[VOICE] Daemon stopped")


def listen_and_execute(username):
    mic = listen_and_transcribe(phrase_time_limit=HELIX_COMMAND_SECONDS)
    text = (mic.get("text") or "").strip()

    if not text:
        return {
            "success": False,
            "type": "voice",
            "heard": None,
            "message": mic.get("message") or "No speech detected.",
        }

    command = strip_wake_phrase(text) or text
    result = handle_voice_input(command, username=username)
    result["heard"] = text
    result["command"] = command
    return result


def execute_voice_text(text, username):
    command = strip_wake_phrase(text) or text.strip()
    if not command:
        return {
            "success": False,
            "type": "voice",
            "message": "Empty command after wake phrase.",
        }

    result = handle_voice_input(command, username=username)
    result["heard"] = text
    result["command"] = command
    return result
