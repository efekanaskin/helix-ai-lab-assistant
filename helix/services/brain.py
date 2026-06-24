import threading

from services.ai import _normalize_voice_answer, call_ai_qa, call_ai_qa_voice
from services.logs import save_log
from services.output import play_last_said, speak_response, update_oled_display
from services.reservation import check_helix_permission, helix_state
from services.sensors import read_temperature_sensor
from services.users import logout_user
from services.timer import start_timer, cancel_timer, get_timer_status, parse_timer_command
from services.microphone import listen_and_transcribe, strip_wake_phrase
from services.experiments import (
    advance_experiment_step,
    retreat_experiment_step,
    begin_experiment_run,
    cancel_experiment,
    finish_experiment_early,
    get_experiment_status,
)

# Phrases that mean "run a protocol" — redirect to Today's Experiment UI (text box only)
_EXPERIMENT_RUN_PHRASES = (
    "start ",
    "begin ",
    "run ",
    "next step",
    "next experiment",
    "continue experiment",
    "cancel experiment",
    "stop experiment",
    "experiment status",
    "current step",
    "quiz ",
)


def listen_microphone():
    return listen_and_transcribe()


def _wants_guided_experiment(text):
    lower = text.lower().strip()
    if any(lower.startswith(p) or p in lower for p in _EXPERIMENT_RUN_PHRASES):
        return True
    if "experiment" in lower and any(
        w in lower for w in ("start", "begin", "run", "step", "protocol")
    ):
        return True
    return False


def _matches_any(text, phrases):
    lower = text.lower().strip()
    return any(p in lower for p in phrases)


def detect_voice_intent(user_text):
    """Intent routing for spoken commands (hands-free bench + browser voice)."""
    text = user_text.lower().strip()

    if _matches_any(
        text,
        (
            "repeat that",
            "repeat again",
            "say that again",
            "say it again",
            "say again",
            "please repeat",
            "can you repeat",
            "could you repeat",
            "couldn't understand",
            "could not understand",
            "didn't understand",
            "did not understand",
            "what did you say",
            "one more time",
            "pardon",
        ),
    ):
        return "repeat_last"

    if _matches_any(
        text,
        (
            "previous step",
            "go back",
            "last step",
            "step back",
            "back one step",
        ),
    ):
        return "experiment_previous"

    if _matches_any(
        text,
        (
            "next step",
            "continue",
            "go on",
            "move on",
            "next",
        ),
    ) and "question" not in text:
        return "experiment_next"

    if _matches_any(
        text,
        (
            "experiment finished",
            "experiment has finished",
            "experiment is finished",
            "experiment complete",
            "experiment is complete",
            "finish experiment",
            "finish the experiment",
            "i'm done",
            "im done",
            "i am done",
            "all done",
            "steps complete",
            "steps are complete",
        ),
    ):
        return "experiment_finish"

    if _matches_any(
        text,
        (
            "start experiment",
            "begin experiment",
            "start the experiment",
            "begin the experiment",
        ),
    ):
        return "experiment_start"

    if _matches_any(
        text,
        (
            "cancel experiment",
            "stop experiment",
            "abort experiment",
        ),
    ):
        return "experiment_cancel"

    if _matches_any(
        text,
        (
            "experiment status",
            "current step",
            "what step",
            "which step",
        ),
    ):
        return "experiment_status"

    if "temperature" in text or "humidity" in text or "room" in text:
        return "temperature"

    if "timer" in text or "set a timer" in text or "cancel timer" in text:
        return "timer"

    if "status" in text or "system" in text:
        return "status"

    if "listen" in text or "microphone" in text or "voice" in text:
        return "microphone"

    if "logout" in text or "log out" in text:
        return "logout"

    if "help" in text:
        return "help"

    return "qa"


def detect_intent(user_text):
    text = user_text.lower().strip()

    if _wants_guided_experiment(user_text):
        return "redirect_experiment"

    if "temperature" in text or "humidity" in text or "room" in text:
        return "temperature"

    if "timer" in text or "set a timer" in text or "cancel timer" in text:
        return "timer"

    if "status" in text or "system" in text:
        return "status"

    if "listen" in text or "microphone" in text or "voice" in text:
        return "microphone"

    if "logout" in text or "log out" in text:
        return "logout"

    if "help" in text:
        return "help"

    return "qa"


def get_system_status(username):
    return {
        "success": True,
        "type": "system_status",
        "current_user": username,
        "helix_device": {
            "status": helix_state()["status"],
            "active_user": helix_state()["active_user"],
            "session_started": helix_state()["session_start"],
        },
        "services": {
            "backend": "running",
            "ai_api": "gemini",
            "sensors": "simulation_mode",
            "oled_display": "simulation_mode",
            "speaker": "simulation_mode",
            "microphone": "simulation_mode",
            "database": "sqlite",
        },
    }


def _speak_async(text):
    spoken = (text or "").strip()
    if not spoken:
        return
    threading.Thread(
        target=speak_response,
        args=(spoken,),
        daemon=True,
        name="helix-speak",
    ).start()


def _speak_short(text, max_len=220, *, voice=False):
    if not text:
        return
    short = str(text).strip()
    if not voice and len(short) > max_len:
        short = short[: max_len - 3] + "..."
    speak_response(short)


def _speak_for_web(text, *, max_len=220, voice=False):
    """Non-blocking TTS for Ask HELIX web commands."""
    if not text:
        return
    short = str(text).strip()
    if not voice and len(short) > max_len:
        short = short[: max_len - 3] + "..."
    _speak_async(short)


def _wrap_experiment_result(result):
    payload = {
        "success": result.get("success", False),
        "type": "experiment",
        "experiment": result,
        "message": result.get("message", ""),
        "phase": result.get("phase"),
    }
    return payload


def handle_voice_input(user_text, username=None):
    """
    Voice path: experiments, timer, sensors, Q&A — with spoken feedback.
    """
    try:
        user = username or "Guest"
        cleaned = strip_wake_phrase(user_text) or user_text.strip()
        intent = detect_voice_intent(cleaned)

        protected = {
            "temperature",
            "microphone",
            "qa",
            "timer",
            "repeat_last",
            "experiment_next",
            "experiment_previous",
            "experiment_start",
            "experiment_finish",
            "experiment_cancel",
            "experiment_status",
        }

        if intent in protected:
            allowed, message = check_helix_permission(user)
            if not allowed:
                _speak_short(message)
                return {
                    "success": False,
                    "type": "permission",
                    "message": message,
                }

        if intent == "repeat_last":
            if play_last_said():
                return {
                    "success": True,
                    "type": "repeat",
                    "message": "Repeating the last thing I said.",
                }
            msg = "I have nothing to repeat yet."
            _speak_short(msg)
            return {"success": False, "type": "repeat", "message": msg}

        if intent == "experiment_next":
            result = advance_experiment_step(user)
            if not result.get("success"):
                _speak_short(result.get("message"))
            return _wrap_experiment_result(result)

        if intent == "experiment_previous":
            result = retreat_experiment_step(user)
            if not result.get("success"):
                _speak_short(result.get("message"))
            return _wrap_experiment_result(result)

        if intent == "experiment_finish":
            result = finish_experiment_early(user)
            _speak_short(result.get("message"))
            return _wrap_experiment_result(result)

        if intent == "experiment_start":
            result = begin_experiment_run(user)
            if not result.get("success"):
                _speak_short(result.get("message"))
            return _wrap_experiment_result(result)

        if intent == "experiment_cancel":
            result = cancel_experiment(user)
            return _wrap_experiment_result(result)

        if intent == "experiment_status":
            result = get_experiment_status(user)
            if result.get("success") and result.get("phase") == "steps":
                step_num = result.get("current_step", 1)
                total = result.get("total_steps", 0)
                msg = f"You are on step {step_num} of {total}."
                _speak_short(msg)
                result = {**result, "message": msg}
            elif result.get("success"):
                msg = result.get("message") or f"Experiment phase: {result.get('phase')}."
                _speak_short(msg)
            else:
                _speak_short(result.get("message"))
            return _wrap_experiment_result(result)

        if intent == "temperature":
            sensor_data = read_temperature_sensor()
            if "error" in sensor_data:
                _speak_short(sensor_data["error"])
                return {
                    "success": False,
                    "type": "temperature",
                    "user": user,
                    "error": sensor_data["error"],
                }
            msg = (
                f"Room temperature is {sensor_data['temperature']} degrees Celsius. "
                f"Humidity is {sensor_data['humidity']} percent."
            )
            update_oled_display(f"Temp: {sensor_data['temperature']}C")
            _speak_short(msg)
            save_log(f"{user} checked temperature (voice)", user)
            return {
                "success": True,
                "type": "temperature",
                "user": user,
                "mode": sensor_data["mode"],
                "temperature": sensor_data["temperature"],
                "humidity": sensor_data["humidity"],
                "units": {"temperature": "celsius", "humidity": "percent"},
                "message": msg,
            }

        if intent == "status":
            return get_system_status(user)

        if intent == "microphone":
            mic = listen_microphone()
            heard = (mic.get("text") or "").strip()
            if heard:
                return handle_voice_input(heard, username=user)
            _speak_short(mic.get("message") or "I did not hear anything.")
            return mic

        if intent == "timer":
            text_lower = cleaned.lower()
            if "cancel" in text_lower:
                result = cancel_timer()
                if not result.get("success"):
                    _speak_short(result.get("message"))
                return result
            if "status" in text_lower:
                result = get_timer_status()
                _speak_short(result.get("message"))
                return result
            seconds = parse_timer_command(cleaned)
            if not seconds:
                msg = "Say set a timer for 5 minutes, for example."
                _speak_short(msg)
                return {
                    "success": False,
                    "type": "timer",
                    "message": msg,
                }
            return start_timer(seconds)

        if intent == "logout":
            msg = logout_user()
            _speak_short("Logged out.")
            return {"success": True, "type": "logout", "message": msg}

        if intent == "help":
            return {
                "success": True,
                "type": "help",
                "available_commands": [
                    "Hey Helix, next step",
                    "Hey Helix, previous step",
                    "Hey Helix, can you repeat that",
                    "Hey Helix, the experiment has finished",
                    "Hey Helix, set a timer for 20 minutes",
                    "Hey Helix, what is PCR",
                    "Hey Helix, what is the room temperature?",
                    "Hey Helix, cancel experiment",
                ],
                "message": (
                    "Say Hey Helix and your question in one phrase. "
                    "Example: Hey Helix, what is PCR. "
                    "You can also control experiment steps, timers, or temperature."
                ),
            }

        save_log(f"{user} voice Q&A: {cleaned[:80]}", user)
        answer = call_ai_qa_voice(cleaned)
        _speak_short(answer, voice=True)
        update_oled_display("HELIX")
        return {
            "success": True,
            "type": "ai",
            "user": user,
            "result": answer,
            "message": answer,
        }

    except Exception as e:
        _speak_short("Something went wrong.")
        return {"success": False, "type": "brain_error", "error": str(e)}


def handle_user_input(user_text, username=None):
    """
    Command box only: Q&A, timer, sensors — NOT guided experiments or quiz.
    """
    try:
        user = username or "Guest"
        intent = detect_intent(user_text)

        protected_intents = ["temperature", "microphone", "qa", "timer"]

        if intent in protected_intents:
            allowed, message = check_helix_permission(user)
            if not allowed:
                _speak_for_web(message)
                return {
                    "success": False,
                    "type": "permission",
                    "message": message,
                }

        if intent == "redirect_experiment":
            return {
                "success": True,
                "type": "info",
                "message": (
                    "Step-by-step experiments and the reflection quiz are only in "
                    "Today's Experiment below.\n\n"
                    "Enter your protocol there and press Start experiment. "
                    "Check With quiz for multiple-choice questions after all steps."
                ),
            }

        if intent == "temperature":
            sensor_data = read_temperature_sensor()
            if "error" in sensor_data:
                _speak_for_web(sensor_data["error"])
                return {
                    "success": False,
                    "type": "temperature",
                    "user": user,
                    "error": sensor_data["error"],
                }
            msg = (
                f"Room temperature is {sensor_data['temperature']} degrees Celsius. "
                f"Humidity is {sensor_data['humidity']} percent."
            )
            update_oled_display(f"Temp: {sensor_data['temperature']}C")
            save_log(f"{user} checked temperature", user)
            _speak_for_web(msg)
            return {
                "success": True,
                "type": "temperature",
                "user": user,
                "mode": sensor_data["mode"],
                "temperature": sensor_data["temperature"],
                "humidity": sensor_data["humidity"],
                "units": {"temperature": "celsius", "humidity": "percent"},
                "message": msg,
            }

        if intent == "status":
            return get_system_status(user)

        if intent == "microphone":
            return listen_microphone()

        if intent == "timer":
            text_lower = user_text.lower()
            if "cancel" in text_lower:
                return cancel_timer()
            if "status" in text_lower:
                result = get_timer_status()
                _speak_for_web(result.get("message"))
                return result
            seconds = parse_timer_command(user_text)
            if not seconds:
                msg = "Example: set a timer for 5 minutes."
                _speak_for_web(msg)
                return {
                    "success": False,
                    "type": "timer",
                    "message": msg,
                }
            return start_timer(seconds)

        if intent == "logout":
            return {"success": True, "type": "logout", "message": logout_user()}

        if intent == "help":
            return {
                "success": True,
                "type": "help",
                "available_commands": [
                    "What is PCR? (explain a concept)",
                    "Why do we use ethidium bromide?",
                    "What is the room temperature?",
                    "Set a timer for 5 minutes",
                    "System status",
                    "Listen microphone",
                    "Logout",
                ],
                "note": (
                    "For voice control say Hey Helix. "
                    "To RUN an experiment step-by-step, use Today's Experiment below."
                ),
            }

        save_log(f"{user} Q&A: {user_text[:80]}", user)
        result = call_ai_qa(user_text)
        _speak_for_web(_normalize_voice_answer(result), voice=True)
        return {"success": True, "type": "ai", "user": user, "result": result}

    except Exception as e:
        _speak_for_web("Something went wrong.")
        return {"success": False, "type": "brain_error", "error": str(e)}
