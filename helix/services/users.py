import json
import secrets
import threading
from pathlib import Path

from services.logs import save_log
from services.output import speak_response, update_oled_display

STATE_FILE = Path(__file__).parent.parent / "helix_user_state.json"


def _load_state():
    try:
        if STATE_FILE.exists():
            with STATE_FILE.open("r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {"current_user": None, "uid": None, "token": None, "auth_type": None}


def _save_state(state):
    try:
        with STATE_FILE.open("w", encoding="utf-8") as f:
            json.dump(state, f)
    except Exception as e:
        print(f"State save error: {e}")


def _is_university_email(email):
    return email and email.strip().lower().endswith("@bahcesehir.edu.tr")


def display_name_from_email(email):
    """efekan.askin@bahcesehir.edu.tr → efekan (for speech/OLED, not full local-part)."""
    if not email:
        return "Guest"
    local = email.strip().split("@")[0]
    return local.split(".")[0] or local


def set_current_user(email, *, uid=None, token=None, auth_type="firebase", verified=None):
    """
    Stores the active HELIX session on the device (for OLED / logs / reservation).
    token: Firebase ID token (short-lived; client refreshes and re-calls /login).
    verified: pass pre-verified Firebase claims from /login to skip a second verify.
    """
    if auth_type == "firebase":
        if not token:
            raise ValueError("Firebase session requires idToken")
        if verified is None:
            from services.firebase_app import verify_id_token

            verified = verify_id_token(token)
        if not verified or verified["email"].lower() != email.strip().lower():
            raise ValueError("Invalid Firebase token for this email")

        uid = verified["uid"]
        token_to_store = token
    else:
        token_to_store = token or secrets.token_hex(32)
        uid = uid

    state = _load_state()
    state["current_user"] = email.strip()
    state["uid"] = uid
    state["token"] = token_to_store
    state["auth_type"] = auth_type
    _save_state(state)

    name = display_name_from_email(email)
    update_oled_display(f"Hello {name}")

    def _welcome_async():
        try:
            from services.output import play_cached_sound

            play_cached_sound("welcome")
        except Exception:
            speak_response(f"Welcome back, {name}!")

    threading.Thread(target=_welcome_async, daemon=True, name="helix-welcome").start()

    save_log(f"User logged in: {email}", email)

    return {
        "message": f"Welcome back, {email}! HELIX is ready.",
        "token": token_to_store,
        "uid": uid,
    }


def get_current_user():
    state = _load_state()
    return state["current_user"] if state["current_user"] else "Guest"


def get_current_uid():
    state = _load_state()
    return state.get("uid")


def force_clear_stored_session():
    """Clears device login file (idle/max session kick or forced release)."""
    _save_state({
        "current_user": None,
        "uid": None,
        "token": None,
        "auth_type": None,
    })


def verify_token(token):
    """
    Returns user email if token is valid, else None.
    Supports Firebase ID tokens and legacy local tokens.
    Must match the active HELIX device session (single user).
    """
    if not token:
        return None

    state = _load_state()
    email = None

    if state.get("auth_type") == "firebase":
        try:
            from services.firebase_app import verify_id_token

            verified = verify_id_token(token)
            if not verified:
                return None
            if state.get("uid") and verified["uid"] != state["uid"]:
                return None
            if not state.get("current_user"):
                return None
            if verified["email"].lower() != state["current_user"].lower():
                return None
            email = verified["email"]
        except RuntimeError:
            return None
    elif state.get("token") and state["token"] == token:
        email = state.get("current_user")
    else:
        return None

    if not email:
        return None

    from services.reservation import is_active_session_user

    if not is_active_session_user(email):
        return None

    return email


def verify_token_details(token):
    """Returns {email, uid} or None."""
    email = verify_token(token)
    if not email:
        return None
    return {"email": email, "uid": get_current_uid()}


def logout_user():
    from services.reservation import release_helix

    state = _load_state()
    username = state["current_user"]

    if not username:
        return "No user is currently logged in."

    release_helix(username, clear_user_file=False)
    force_clear_stored_session()

    update_oled_display("Logged out")
    save_log(f"User logged out: {username}", username)

    return f"Goodbye, {username}! HELIX session ended."
