# services/timer.py

import threading
import time

from services.logs import save_log
from services.users import get_current_user

# =====================================================
# TIMER STATE
# =====================================================

timer_state = {
    "active": False,
    "duration": None,
    "remaining": None,
    "ends_at": None,
    "timer_thread": None,
    "last_end": None,  # "finished" | "cancelled" | None
}


# =====================================================
# TIMER FUNCTIONS
# =====================================================

def _announce_timer_started(seconds):
    try:
        from services.speaker import play_timer_started

        play_timer_started(seconds)
    except Exception as e:
        print(f"[TIMER] Could not announce start: {e}")


def _announce_timer_cancelled():
    try:
        from services.speaker import play_cached_sound

        play_cached_sound("timer_cancelled")
    except Exception as e:
        print(f"[TIMER] Could not announce cancel: {e}")


def start_timer(seconds, label="Timer"):
    """
    Starts a countdown timer.
    """
    try:
        user = get_current_user()

        if timer_state["active"]:
            cancel_timer(announce=False)

        timer_state["active"] = True
        timer_state["duration"] = seconds
        timer_state["remaining"] = seconds
        timer_state["ends_at"] = time.monotonic() + seconds
        timer_state["last_end"] = None

        def countdown():
            while timer_state["active"]:
                remaining = max(0, int(round(timer_state["ends_at"] - time.monotonic())))
                timer_state["remaining"] = remaining
                if remaining <= 0:
                    break
                time.sleep(0.25)
            if timer_state["active"]:
                timer_state["active"] = False
                timer_state["remaining"] = 0
                timer_state["ends_at"] = None
                timer_state["last_end"] = "finished"
                save_log(f"{user} timer finished: {label} ({seconds}s)", user)
                try:
                    from services.output import play_cached_sound, update_oled_display
                    from services.face_state import set_face

                    play_cached_sound("timer_finished")
                    update_oled_display("Timer done")
                    set_face("done", 5)
                except Exception as e:
                    print(f"[TIMER] Could not announce finish: {e}")

        t = threading.Thread(target=countdown, daemon=True)
        t.start()
        timer_state["timer_thread"] = t

        save_log(f"{user} started timer: {label} ({seconds}s)", user)

        minutes = seconds // 60
        secs = seconds % 60

        if minutes > 0 and secs > 0:
            time_str = f"{minutes} minute{'s' if minutes > 1 else ''} and {secs} second{'s' if secs > 1 else ''}"
        elif minutes > 0:
            time_str = f"{minutes} minute{'s' if minutes > 1 else ''}"
        else:
            time_str = f"{secs} second{'s' if secs > 1 else ''}"

        result = {
            "success": True,
            "type": "timer",
            "message": f"Timer started for {time_str}.",
            "duration_seconds": seconds,
            "last_end": None,
        }
        threading.Thread(
            target=_announce_timer_started,
            args=(seconds,),
            daemon=True,
            name="timer-announce-start",
        ).start()
        return result

    except Exception as e:
        return {
            "success": False,
            "type": "timer",
            "error": str(e)
        }


def cancel_timer(*, announce=True):
    """
    Cancels the active timer.
    """
    try:
        if not timer_state["active"]:
            return {
                "success": False,
                "type": "timer",
                "message": "No active timer to cancel."
            }

        timer_state["active"] = False
        timer_state["remaining"] = None
        timer_state["duration"] = None
        timer_state["ends_at"] = None
        timer_state["last_end"] = "cancelled"

        user = get_current_user()
        save_log(f"{user} cancelled timer", user)

        result = {
            "success": True,
            "type": "timer",
            "message": "Timer cancelled.",
            "last_end": "cancelled",
        }
        if announce:
            threading.Thread(
                target=_announce_timer_cancelled,
                daemon=True,
                name="timer-announce-cancel",
            ).start()
        return result

    except Exception as e:
        return {
            "success": False,
            "type": "timer",
            "error": str(e)
        }


def get_timer_status():
    """
    Returns current timer status.
    """
    try:
        if not timer_state["active"]:
            return {
                "success": True,
                "type": "timer",
                "active": False,
                "last_end": timer_state.get("last_end"),
                "message": "No active timer.",
            }

        ends_at = timer_state.get("ends_at")
        if ends_at is not None:
            remaining = max(0, int(round(ends_at - time.monotonic())))
            timer_state["remaining"] = remaining
        else:
            remaining = timer_state["remaining"]
            if remaining is None:
                remaining = timer_state["duration"]

        return {
            "success": True,
            "type": "timer",
            "active": True,
            "duration_seconds": timer_state["duration"],
            "remaining_seconds": remaining,
            "message": f"Timer is running. {remaining} seconds remaining.",
        }

    except Exception as e:
        return {
            "success": False,
            "type": "timer",
            "error": str(e)
        }


_ONES = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19,
}
_TENS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}


def _spoken_amount_to_int(amount):
    """Convert '30', 'thirty', or 'twenty five' to an integer."""
    import re

    token = (amount or "").strip().lower()
    if not token:
        return None
    if token.isdigit():
        return int(token)

    token = re.sub(r"[^\w\s]", "", token)
    token = re.sub(r"\s+", " ", token).strip()
    if token in _ONES:
        return _ONES[token]
    if token in _TENS:
        return _TENS[token]

    parts = token.split()
    if len(parts) == 2 and parts[0] in _TENS and parts[1] in _ONES:
        return _TENS[parts[0]] + _ONES[parts[1]]

    return None


def parse_timer_command(text):
    """
    Parses a timer command and returns duration in seconds.
    Examples:
        'set a timer for 5 minutes' -> 300
        'set a timer for 30 seconds' -> 30
        'set a timer for thirty seconds' -> 30
        'set a timer for 1 minute 30 seconds' -> 90
        'timer 2 minutes' -> 120
    """
    import re

    text = text.lower()
    total_seconds = 0
    found = False

    ones = "|".join(_ONES)
    tens = "|".join(_TENS)
    amount = rf"(\d+|(?:{tens})(?:\s+(?:{ones}))?|(?:{ones}))"

    match = re.search(rf"{amount}\s*minutes?\b", text)
    if match:
        value = _spoken_amount_to_int(match.group(1))
        if value is not None:
            total_seconds += value * 60
            found = True

    match = re.search(rf"{amount}\s*seconds?\b", text)
    if match:
        value = _spoken_amount_to_int(match.group(1))
        if value is not None:
            total_seconds += value
            found = True

    if not found or total_seconds <= 0:
        return None

    return total_seconds