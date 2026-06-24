import json
import threading
from datetime import datetime
from pathlib import Path

from services.logs import save_log
from services.output import speak_response, update_oled_display
from services.users import display_name_from_email

STATE_FILE = Path(__file__).parent.parent / "helix_reservation_state.json"

# Max continuous lab session; then active user is logged out
SESSION_MAX_HOURS = 2
# No commands/experiment actions for this long → session ends
IDLE_TIMEOUT_MINUTES = 20


def _now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _parse_dt(value):
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return None


def _empty_state():
    return {
        "status": "available",
        "active_user": None,
        "session_start": None,
        "last_activity": None,
    }


def _save_state(state):
    try:
        with STATE_FILE.open("w", encoding="utf-8") as f:
            json.dump(state, f)
    except Exception as e:
        print(f"State save error: {e}")


def _read_state_raw():
    try:
        if STATE_FILE.exists():
            with STATE_FILE.open("r", encoding="utf-8") as f:
                state = json.load(f)
            for key in ("status", "active_user", "session_start", "last_activity"):
                state.setdefault(key, None)
            return state
    except Exception:
        pass
    return _empty_state()


def _expiry_reason(state):
    if state.get("status") != "busy":
        return None

    now = datetime.now()
    started = _parse_dt(state.get("session_start"))
    if started:
        hours = (now - started).total_seconds() / 3600
        if hours >= SESSION_MAX_HOURS:
            return "max_duration"

    last = _parse_dt(state.get("last_activity")) or started
    if last:
        idle_min = (now - last).total_seconds() / 60
        if idle_min >= IDLE_TIMEOUT_MINUTES:
            return "idle"

    return None


def _busy_message(state):
    user = state.get("active_user") or "another user"
    return (
        "HELIX is in use by another researcher.\n\n"
        f"Active session: {user}\n"
        f"Started: {state.get('session_start') or '—'}\n\n"
        "Please wait until they finish or their session ends "
        f"(max {SESSION_MAX_HOURS} hours, or {IDLE_TIMEOUT_MINUTES} min idle)."
    )


def _session_ended_message(reason):
    if reason == "idle":
        return (
            f"Your session ended after {IDLE_TIMEOUT_MINUTES} minutes of inactivity. "
            "Please log in again if HELIX is available."
        )
    if reason == "max_duration":
        return (
            f"Your session reached the {SESSION_MAX_HOURS}-hour limit. "
            "Please log in again if HELIX is available."
        )
    return "Your HELIX session has ended. Please log in again."


def _force_release(active_user, reason):
    _save_state(_empty_state())
    update_oled_display("HELIX available")

    if active_user:
        from services.users import force_clear_stored_session

        force_clear_stored_session()
        save_log(f"Session auto-ended ({reason}): {active_user}", active_user)
        print(f"[HELIX] Session ended ({reason}) for {active_user}")


def _apply_expiry(state):
    reason = _expiry_reason(state)
    if reason:
        _force_release(state.get("active_user"), reason)
        return _empty_state()
    return state


def _load_state():
    return _apply_expiry(_read_state_raw())


def helix_state():
    return _load_state()


def get_public_availability():
    """For login screen — no auth required."""
    state = _load_state()
    if state["status"] == "busy":
        return {
            "available": False,
            "active_user": state.get("active_user"),
            "session_start": state.get("session_start"),
            "last_activity": state.get("last_activity"),
            "message": _busy_message(state),
            "session_max_hours": SESSION_MAX_HOURS,
            "idle_timeout_minutes": IDLE_TIMEOUT_MINUTES,
        }
    return {
        "available": True,
        "active_user": None,
        "message": "HELIX is available.",
        "session_max_hours": SESSION_MAX_HOURS,
        "idle_timeout_minutes": IDLE_TIMEOUT_MINUTES,
    }


def touch_activity(username):
    state = _load_state()
    if state["status"] != "busy" or state.get("active_user") != username:
        return
    state["last_activity"] = _now_str()
    _save_state(state)


def try_acquire_session(username):
    """
    Called on /login. Blocks if another user holds the device.
    Same user may re-login (refresh token) without losing the 2h cap.
    """
    if not username or username == "Guest":
        return False, "Please login before using HELIX."

    state = _load_state()

    if state["status"] == "available":
        now = _now_str()
        state = {
            "status": "busy",
            "active_user": username,
            "session_start": now,
            "last_activity": now,
        }
        _save_state(state)
        name = display_name_from_email(username)
        update_oled_display(f"In use: {name}")

        def _session_started_async():
            try:
                from services.output import play_cached_sound

                play_cached_sound("session_started")
            except Exception:
                speak_response(f"HELIX session started for {name}")

        threading.Thread(
            target=_session_started_async,
            daemon=True,
            name="helix-session-started",
        ).start()
        save_log(f"{username} started HELIX session", username)
        return True, "HELIX session started."

    if state.get("active_user") == username:
        touch_activity(username)
        return True, "Welcome back — session continues."

    return False, _busy_message(state)


def release_helix(username=None, *, force=False, clear_user_file=True):
    try:
        state = _load_state()
        active_user = state.get("active_user")

        if state["status"] == "available":
            return "HELIX is already available."

        if username and not force and username != active_user:
            return (
                f"You cannot release HELIX.\n\n"
                f"Active user: {active_user}\nYour account: {username}"
            )

        _save_state(_empty_state())
        update_oled_display("HELIX available")
        if not force:
            speak_response("HELIX is now available")
        if active_user:
            save_log(f"{active_user} released HELIX", active_user)
        if clear_user_file:
            from services.users import force_clear_stored_session

            force_clear_stored_session()
        return f"HELIX is now available. Previous user: {active_user or '—'}"

    except Exception as e:
        return f"Release Error: {str(e)}"


def check_helix_permission(username):
    """
    Every command/experiment action must pass this.
    Updates last_activity on success.
    """
    try:
        if not username or username == "Guest":
            return False, "Please login before using HELIX."

        state = _load_state()

        if state["status"] == "available":
            return False, _session_ended_message("ended")

        if state.get("active_user") != username:
            return False, _busy_message(state)

        touch_activity(username)
        return True, "OK"

    except Exception as e:
        return False, f"Permission Error: {str(e)}"


def is_active_session_user(username):
    state = _load_state()
    return state["status"] == "busy" and state.get("active_user") == username
