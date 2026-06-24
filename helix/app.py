from services.load_env import load_helix_env

load_helix_env()

import json
import time

from flask import Flask, Response, jsonify, request, send_from_directory
from flask_cors import CORS

from services.users import (
    set_current_user,
    logout_user,
    get_current_user,
    verify_token,
    verify_token_details,
    get_current_uid,
)

from services.reservation import (
    check_helix_permission,
    get_public_availability,
    try_acquire_session,
)

from services.experiments import (
    generate_experiment,
    rescale_experiment,
    begin_experiment_run,
    advance_experiment_step,
    retreat_experiment_step,
    get_experiment_status,
    cancel_experiment,
    submit_quiz_answers,
)
from services.brain import handle_user_input
from services.timer import get_timer_status
from services.sensor_daemon import get_sensor_status, start_sensor_daemon
from services.voice import (
    execute_voice_text,
    listen_and_execute,
    start_voice_daemon,
    stop_voice_daemon,
    voice_status,
)
from services.logs import get_all_logs, get_logs_by_user
from services.config import HELIX_AUTO_VOICE, USE_REAL_HARDWARE

app = Flask(__name__)
CORS(app)


@app.before_request
def _bump_face_activity_on_use():
    """Web/touch API use resets idle face timer."""
    if request.method == "OPTIONS":
        return None
    path = request.path or ""
    if path.startswith(("/face/public", "/assets/")) or path == "/":
        return None
    try:
        from services.face_state import touch_activity

        touch_activity()
    except Exception:
        pass
    return None


def get_token_from_request():
    auth = request.headers.get("Authorization", "")
    if auth.startswith("Bearer "):
        return auth[7:]
    return None


def get_verified_user():
    token = get_token_from_request()
    return verify_token(token)


def require_active_user():
    user = get_verified_user()
    if not user:
        return None, (jsonify({
            "success": False,
            "type": "permission",
            "message": "Invalid or missing token. Please login first.",
        }), 403)

    allowed, permission_message = check_helix_permission(user)
    if not allowed:
        return None, (jsonify({
            "success": False,
            "type": "permission",
            "message": permission_message,
        }), 403)

    return user, None


# ---------------------------
# HOME
# ---------------------------

@app.route("/app")
@app.route("/app/")
def dashboard_ui():
    """Serve the HELIX dashboard (same origin as API — live timer sync works)."""
    import os

    return send_from_directory(os.path.dirname(os.path.abspath(__file__)), "index.html")


@app.route("/assets/<path:filepath>")
def serve_assets(filepath):
    import os

    assets_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
    return send_from_directory(assets_dir, filepath)


@app.route("/face")
@app.route("/face/")
def face_kiosk_ui():
    """Fullscreen HELIX face for Pi HDMI Chromium kiosk (does not block touch)."""
    import os

    return send_from_directory(os.path.dirname(os.path.abspath(__file__)), "face.html")


@app.route("/face/public")
def face_public_status():
    """Current face for /face kiosk page — no auth (face name only)."""
    from services.face_state import get_face_status

    status = get_face_status()
    return jsonify({"face": status.get("face", "normal")})


@app.route("/face/status")
def face_status_route():
    user, err = require_active_user()
    if err:
        return err
    from services.config import HELIX_FACE_IDLE_SECONDS
    from services.face_state import get_face_status

    payload = get_face_status()
    payload["idle_seconds"] = HELIX_FACE_IDLE_SECONDS
    return jsonify(payload)


@app.route("/")
def home():
    import os

    key = os.environ.get("GEMINI_API_KEY", "").strip()
    from services.firebase_app import _credentials_path

    return jsonify({
        "success": True,
        "service": "HELIX Backend",
        "status": "running",
        "current_user": get_current_user(),
        "gemini_configured": bool(key),
        "firebase_admin_configured": bool(_credentials_path()),
        "helix": get_public_availability(),
    })


@app.route("/public/firebase-config")
def public_firebase_config():
    """Firebase Web SDK config from .env — keeps apiKey out of index.html / git."""
    import os

    return jsonify({
        "apiKey": os.environ.get("FIREBASE_API_KEY", "").strip(),
        "authDomain": os.environ.get(
            "FIREBASE_AUTH_DOMAIN", "connect-helix.firebaseapp.com"
        ).strip(),
        "projectId": os.environ.get("FIREBASE_PROJECT_ID", "connect-helix").strip(),
        "storageBucket": os.environ.get(
            "FIREBASE_STORAGE_BUCKET", "connect-helix.firebasestorage.app"
        ).strip(),
        "messagingSenderId": os.environ.get(
            "FIREBASE_MESSAGING_SENDER_ID", "1092174953424"
        ).strip(),
        "appId": os.environ.get(
            "FIREBASE_APP_ID", "1:1092174953424:web:10874ed8c94f00bccf57d5"
        ).strip(),
        "measurementId": os.environ.get(
            "FIREBASE_MEASUREMENT_ID", "G-6XJM1X2CWV"
        ).strip(),
    })


@app.route("/availability")
def availability():
    """Whether a new login is allowed (no auth)."""
    info = get_public_availability()
    return jsonify({
        "success": True,
        "type": "availability",
        **info,
    })


# ---------------------------
# LOGIN
# ---------------------------

@app.route("/login", methods=["POST"])
def login():
    """
    Firebase session: send { "idToken": "..." } after client sign-in/sign-up.
    Legacy (dev only): send { "username": "email@bahcesehir.edu.tr" } without password.
    """
    data = request.get_json() or {}
    id_token = (data.get("idToken") or data.get("id_token") or "").strip()
    username = (data.get("username") or data.get("email") or "").strip()

    if id_token:
        try:
            from services.firebase_app import verify_id_token

            verified = verify_id_token(id_token)
        except RuntimeError as e:
            return jsonify({"success": False, "message": str(e)}), 503

        if not verified:
            return jsonify({
                "success": False,
                "message": "Invalid or expired login. Please sign in again.",
            }), 401

        username = verified["email"]
        uid = verified["uid"]
        auth_type = "firebase"
    elif username:
        if not username.endswith("@bahcesehir.edu.tr"):
            return jsonify({
                "success": False,
                "message": "Only Bahcesehir University accounts are allowed.",
            }), 403
        uid = None
        id_token = None
        auth_type = "legacy"
    else:
        return jsonify({
            "success": False,
            "message": "Email and password required, or send Firebase idToken.",
        }), 400

    if not username.endswith("@bahcesehir.edu.tr"):
        return jsonify({
            "success": False,
            "message": "Only Bahcesehir University accounts are allowed.",
        }), 403

    ok, session_message = try_acquire_session(username)
    if not ok:
        return jsonify({
            "success": False,
            "type": "busy",
            "message": session_message,
        }), 403

    try:
        login_result = set_current_user(
            username,
            uid=uid,
            token=id_token if auth_type == "firebase" else None,
            auth_type=auth_type,
            verified={"uid": uid, "email": username} if auth_type == "firebase" else None,
        )
    except ValueError as e:
        from services.reservation import release_helix

        release_helix(username, force=True)
        return jsonify({"success": False, "message": str(e)}), 401
    except RuntimeError as e:
        from services.reservation import release_helix

        release_helix(username, force=True)
        return jsonify({"success": False, "message": str(e)}), 503

    payload = {
        "success": True,
        "message": login_result["message"],
        "token": login_result["token"],
        "uid": login_result.get("uid"),
    }

    if USE_REAL_HARDWARE and HELIX_AUTO_VOICE:
        import threading

        def _start_voice():
            try:
                start_voice_daemon(username)
            except Exception as e:
                print(f"[HELIX] Could not start voice daemon: {e}")

        threading.Thread(target=_start_voice, daemon=True, name="helix-voice-boot").start()
        payload["voice"] = {
            "success": True,
            "type": "voice",
            "message": "Voice assistant starting…",
        }

    return jsonify(payload)


# ---------------------------
# LOGOUT
# ---------------------------

@app.route("/logout")
def logout():
    user = get_verified_user()

    if not user:
        return jsonify({
            "success": False,
            "message": "You are not logged in.",
        }), 403

    try:
        stop_voice_daemon()
    except Exception:
        pass

    logout_message = logout_user()

    return jsonify({
        "success": True,
        "message": logout_message,
    })


# ---------------------------
# EXPERIMENT (AI-guided)
# ---------------------------

@app.route("/experiment", methods=["GET", "POST"])
def experiment():
    user, err = require_active_user()
    if err:
        return err

    if request.method == "POST":
        data = request.get_json() or {}
        name = (data.get("name") or "").strip()
        with_quiz = bool(data.get("with_quiz", False))
    else:
        name = request.args.get("name", "").strip()
        with_quiz = request.args.get("with_quiz", "").lower() in ("1", "true", "yes")

    if not name:
        return jsonify({
            "success": False,
            "message": "Please enter an experiment name or description.",
        }), 400

    result = generate_experiment(name, user, with_quiz=with_quiz)

    if not result.get("success"):
        return jsonify({
            "success": False,
            "type": "experiment",
            "user": user,
            "message": result.get("message"),
        }), 400

    return jsonify({
        "success": True,
        "type": "experiment",
        "user": user,
        "message": result.get("message"),
        "experiment": result,
    })


@app.route("/experiment/scale", methods=["POST"])
def experiment_scale():
    user, err = require_active_user()
    if err:
        return err
    data = request.get_json() or {}
    result = rescale_experiment(user, data.get("scale_factor", data.get("scale", 1)))
    status = 200 if result.get("success") else 400
    return jsonify({"success": result.get("success", False), "type": "experiment", "experiment": result, "message": result.get("message")}), status


@app.route("/experiment/begin", methods=["POST"])
def experiment_begin():
    user, err = require_active_user()
    if err:
        return err
    result = begin_experiment_run(user)
    status = 200 if result.get("success") else 400
    return jsonify({"success": result.get("success", False), "type": "experiment", "experiment": result, "message": result.get("message")}), status


@app.route("/experiment/next", methods=["POST"])
def experiment_next():
    user, err = require_active_user()
    if err:
        return err

    result = advance_experiment_step(user)
    status = 200 if result.get("success") else 400
    return jsonify({
        "success": result.get("success", False),
        "type": "experiment",
        "user": user,
        "message": result.get("message"),
        "experiment": result,
    }), status


@app.route("/experiment/previous", methods=["POST"])
def experiment_previous():
    user, err = require_active_user()
    if err:
        return err

    result = retreat_experiment_step(user)
    status = 200 if result.get("success") else 400
    return jsonify({
        "success": result.get("success", False),
        "type": "experiment",
        "user": user,
        "message": result.get("message"),
        "experiment": result,
    }), status


@app.route("/experiment/status")
def experiment_status():
    user, err = require_active_user()
    if err:
        return err

    result = get_experiment_status(user)
    status = 200 if result.get("success") else 404
    return jsonify({
        "success": result.get("success", False),
        "type": "experiment",
        "user": user,
        "experiment": result,
    }), status


@app.route("/experiment/cancel", methods=["POST"])
def experiment_cancel():
    user, err = require_active_user()
    if err:
        return err

    result = cancel_experiment(user)
    return jsonify({
        "success": result.get("success", False),
        "type": "experiment",
        "user": user,
        "message": result.get("message"),
        "experiment": result,
    })


@app.route("/experiment/quiz/submit", methods=["POST"])
def experiment_quiz_submit():
    user, err = require_active_user()
    if err:
        return err

    data = request.get_json() or {}
    answers = data.get("answers")
    if answers is None and "answer" in data:
        answers = [data.get("answer")]
    result = submit_quiz_answers(user, answers)
    status = 200 if result.get("success") else 400
    return jsonify({
        "success": result.get("success", False),
        "type": "experiment",
        "user": user,
        "message": result.get("message"),
        "experiment": result,
    }), status


# ---------------------------
# VOICE ("Hey Helix")
# ---------------------------

@app.route("/voice/status")
def voice_status_route():
    user, err = require_active_user()
    if err:
        return err
    return jsonify(voice_status())


@app.route("/voice", methods=["POST"])
def voice_command():
    """Transcribed speech from browser STT, or typed voice command."""
    user, err = require_active_user()
    if err:
        return err

    data = request.get_json() or {}
    text = (data.get("text") or "").strip()
    if not text:
        return jsonify({
            "success": False,
            "type": "voice",
            "message": "Voice text required.",
        }), 400

    result = execute_voice_text(text, user)
    return jsonify(result)


@app.route("/voice/listen", methods=["POST"])
def voice_listen():
    """One-shot listen on Pi microphone, then execute."""
    user, err = require_active_user()
    if err:
        return err

    result = listen_and_execute(user)
    status = 200 if result.get("success") else 400
    return jsonify(result), status


@app.route("/voice/daemon/start", methods=["POST"])
def voice_daemon_start():
    """Background Hey Helix loop on Pi I2S microphone."""
    user, err = require_active_user()
    if err:
        return err

    result = start_voice_daemon(user)
    status = 200 if result.get("success") else 400
    return jsonify(result), status


@app.route("/voice/daemon/stop", methods=["POST"])
def voice_daemon_stop():
    user, err = require_active_user()
    if err:
        return err

    return jsonify(stop_voice_daemon())


# ---------------------------
# COMMAND
# ---------------------------

@app.route("/command", methods=["POST"])
def command():
    user, err = require_active_user()
    if err:
        return err

    try:
        data = request.get_json()

        if not data:
            return jsonify({
                "success": False,
                "type": "bad_request",
                "message": "JSON body required.",
            }), 400

        user_text = data.get("text", "").strip()

        if not user_text:
            return jsonify({
                "success": False,
                "type": "bad_request",
                "message": "Command text required.",
            }), 400

        result = handle_user_input(user_text, username=user)
        return jsonify(result)

    except Exception as e:
        return jsonify({
            "success": False,
            "type": "server_error",
            "error": str(e),
        }), 500


# ---------------------------
# TIMER
# ---------------------------

@app.route("/timer/status")
def timer_status_route():
    """Expose server timer so the web UI stays in sync with voice commands."""
    user, err = require_active_user()
    if err:
        return err

    return jsonify(get_timer_status())


@app.route("/timer/stream")
def timer_stream_route():
    """Push timer updates to the browser (no page refresh needed)."""
    token = request.args.get("token", "").strip()
    if not token:
        auth = request.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            token = auth[7:]

    user = verify_token(token)
    if not user:
        return jsonify({
            "success": False,
            "type": "permission",
            "message": "Invalid or missing token. Please login first.",
        }), 403

    allowed, permission_message = check_helix_permission(user)
    if not allowed:
        return jsonify({
            "success": False,
            "type": "permission",
            "message": permission_message,
        }), 403

    def generate():
        while True:
            allowed_now, _ = check_helix_permission(user)
            if not allowed_now:
                payload = json.dumps({
                    "success": False,
                    "type": "timer",
                    "active": False,
                })
                yield f"data: {payload}\n\n"
                break

            payload = json.dumps(get_timer_status())
            yield f"data: {payload}\n\n"
            time.sleep(1.0)

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ---------------------------
# SENSOR
# ---------------------------

@app.route("/sensor/status")
def sensor_status_route():
    """Latest DHT22 reading for the dashboard (Arduino UART or Pi GPIO)."""
    user, err = require_active_user()
    if err:
        return err

    return jsonify(get_sensor_status())


@app.route("/sensor/stream")
def sensor_stream_route():
    """Push sensor updates to the browser."""
    token = request.args.get("token", "").strip()
    if not token:
        auth = request.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            token = auth[7:]

    user = verify_token(token)
    if not user:
        return jsonify({
            "success": False,
            "type": "permission",
            "message": "Invalid or missing token. Please login first.",
        }), 403

    allowed, permission_message = check_helix_permission(user)
    if not allowed:
        return jsonify({
            "success": False,
            "type": "permission",
            "message": permission_message,
        }), 403

    def generate():
        while True:
            allowed_now, _ = check_helix_permission(user)
            if not allowed_now:
                payload = json.dumps({
                    "success": False,
                    "type": "sensor",
                })
                yield f"data: {payload}\n\n"
                break

            payload = json.dumps(get_sensor_status())
            yield f"data: {payload}\n\n"
            time.sleep(3)

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ---------------------------
# STATUS
# ---------------------------

@app.route("/status")
def status():
    user = get_verified_user()

    if not user:
        return jsonify({
            "success": False,
            "type": "permission",
            "message": "Invalid or missing token. Please login first.",
        }), 403

    return jsonify({
        "success": True,
        "type": "status",
        "current_user": user,
        "message": "HELIX backend is running.",
    })


# ---------------------------
# MY DATA
# ---------------------------

def _my_identity():
    details = verify_token_details(get_token_from_request())
    if not details:
        return None
    return details["email"], details.get("uid") or get_current_uid()


@app.route("/my/experiments")
def my_experiments_list():
    user, err = require_active_user()
    if err:
        return err
    from services.firestore_db import list_experiments
    email, uid = _my_identity()
    return jsonify({"success": True, "type": "my_experiments", "items": list_experiments(uid, user)})


@app.route("/my/experiments/<doc_id>")
def my_experiment_detail(doc_id):
    user, err = require_active_user()
    if err:
        return err
    from services.firestore_db import get_experiment
    email, uid = _my_identity()
    doc = get_experiment(uid, user, doc_id)
    if not doc:
        return jsonify({"success": False, "message": "Not found."}), 404
    return jsonify({"success": True, "type": "my_experiment", "item": doc})


@app.route("/my/grades")
def my_grades_list():
    user, err = require_active_user()
    if err:
        return err
    from services.firestore_db import list_grades
    email, uid = _my_identity()
    return jsonify({"success": True, "type": "my_grades", "items": list_grades(uid, user)})


@app.route("/my/grades/<doc_id>")
def my_grade_detail(doc_id):
    user, err = require_active_user()
    if err:
        return err
    from services.firestore_db import get_grade_detail
    email, uid = _my_identity()
    doc = get_grade_detail(uid, user, doc_id)
    if not doc:
        return jsonify({"success": False, "message": "Not found."}), 404
    return jsonify({"success": True, "type": "my_grade", "item": doc})


@app.route("/my/notes", methods=["GET", "POST"])
def my_notes():
    user, err = require_active_user()
    if err:
        return err
    from services.firestore_db import list_notes, save_note
    email, uid = _my_identity()
    if request.method == "POST":
        data = request.get_json() or {}
        body = (data.get("body") or data.get("text") or "").strip()
        if not body:
            return jsonify({"success": False, "message": "Note text required."}), 400
        note = save_note(uid, user, body, title=(data.get("title") or "").strip())
        return jsonify({"success": True, "type": "my_note", "item": note})
    return jsonify({"success": True, "type": "my_notes", "items": list_notes(uid, user)})


@app.route("/my/notes/<doc_id>")
def my_note_detail(doc_id):
    user, err = require_active_user()
    if err:
        return err
    from services.firestore_db import get_note
    email, uid = _my_identity()
    doc = get_note(uid, user, doc_id)
    if not doc:
        return jsonify({"success": False, "message": "Not found."}), 404
    return jsonify({"success": True, "type": "my_note", "item": doc})


# ---------------------------
# LOGS
# ---------------------------

@app.route("/logs")
def logs():
    user = get_verified_user()

    if not user:
        return jsonify({
            "success": False,
            "type": "permission",
            "message": "Invalid or missing token. Please login first.",
        }), 403

    filter_user = request.args.get("user", "").strip()

    if filter_user:
        entries = get_logs_by_user(filter_user)
    else:
        entries = get_all_logs()

    return jsonify({
        "success": True,
        "type": "logs",
        "count": len(entries),
        "logs": entries,
    })


def _boot_voice_services():
    """Preload TTS + sensor daemon + restart mic daemon if a lab session is already active."""
    from services.config import HELIX_AUTO_VOICE, USE_REAL_HARDWARE

    try:
        from services.stt_vosk import ensure_vosk_ready

        if not ensure_vosk_ready(timeout=90):
            print("[HELIX] Vosk preload failed — voice may be slow")
    except Exception as e:
        print(f"[HELIX] Vosk preload skipped: {e}")

    try:
        start_sensor_daemon()
    except Exception as e:
        print(f"[HELIX] Sensor daemon skipped: {e}")

    try:
        from services.face_display import start_face_display

        start_face_display()
    except Exception as e:
        print(f"[HELIX] Face display skipped: {e}")

    try:
        from services.tts_piper import preload_piper_voice

        preload_piper_voice()
    except Exception as e:
        print(f"[HELIX] Piper preload skipped: {e}")

    if USE_REAL_HARDWARE and HELIX_AUTO_VOICE:
        user = get_current_user()
        if user and user != "Guest":
            try:
                from services.voice import start_voice_daemon

                start_voice_daemon(user)
                print(f"[HELIX] Voice daemon restarted for {user}")
            except Exception as e:
                print(f"[HELIX] Voice daemon boot failed: {e}")

    _defer_ack_sound_preload()


def _defer_ack_sound_preload():
    """Low-priority cached ack clips — do not compete with mic/STT at startup."""
    import threading

    def _preload_ack_sounds():
        import time

        time.sleep(8)
        try:
            from services.speaker import _ensure_cached_sound

            for name in (
                "yes",
                "welcome",
                "session_started",
                "timer_finished",
                "timer_started",
                "timer_started_30s",
                "timer_started_1m",
                "timer_started_5m",
                "timer_started_10m",
                "timer_started_30m",
                "timer_cancelled",
            ):
                _ensure_cached_sound(name)
        except Exception as e:
            print(f"[HELIX] Ack sound preload skipped: {e}")

    try:
        threading.Thread(
            target=_preload_ack_sounds,
            daemon=True,
            name="helix-ack-preload",
        ).start()
    except Exception as e:
        print(f"[HELIX] Ack preload thread skipped: {e}")


if __name__ == "__main__":
    _boot_voice_services()
    # debug reloader spawns two processes and breaks the I2S voice daemon
    app.run(
        host="0.0.0.0",
        port=5001,
        debug=True,
        use_reloader=False,
        threaded=True,
    )
