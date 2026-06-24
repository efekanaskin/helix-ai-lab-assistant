# services/face_display.py — HELIX face on Pi HDMI without blocking touch/UI

import os
import queue
import shutil
import subprocess
import threading
import time
from pathlib import Path

from services.config import (
    HELIX_FACE_AUTO_BROWSER,
    HELIX_FACE_MODE,
    HELIX_FACE_URL,
    USE_REAL_HARDWARE,
)

FACES_DIR = Path(__file__).resolve().parent.parent / "assets" / "faces"

_worker_thread = None
_idle_thread = None
_running = False
_queue = queue.Queue()
_current = ""
_browser_launched = False


def _face_path(name):
    path = FACES_DIR / f"{name}.png"
    if path.is_file():
        return path
    return FACES_DIR / "normal.png"


def _display_env():
    env = os.environ.copy()
    env.setdefault("DISPLAY", os.environ.get("HELIX_DISPLAY", ":0"))
    return env


def _set_wallpaper(image_path):
    """Update X11 desktop wallpaper — does not steal focus or block touch."""
    env = _display_env()
    path = str(image_path)

    if shutil.which("feh"):
        subprocess.run(
            ["feh", "--bg-scale", "--no-fehbg", path],
            env=env,
            timeout=10,
            check=False,
            capture_output=True,
        )
        return True

    if shutil.which("pcmanfm"):
        subprocess.run(
            ["pcmanfm", "-w", path, "--wallpaper-mode=scaled"],
            env=env,
            timeout=10,
            check=False,
            capture_output=True,
        )
        return True

    print("[FACE] Install feh: sudo apt install -y feh")
    return False


def _apply_face(face_name):
    global _current

    if HELIX_FACE_MODE == "off":
        return

    path = _face_path(face_name)
    if not path.is_file():
        print(f"[FACE] Missing {path}")
        return

    if face_name != _current:
        print(f"[FACE] → {face_name}")
        _current = face_name

    if HELIX_FACE_MODE == "log":
        return

    if HELIX_FACE_MODE == "wallpaper":
        _set_wallpaper(path)
    # browser mode: face.html polls /face/public — no feh update needed


def _find_chromium():
    for name in ("chromium-browser", "chromium", "google-chrome", "google-chrome-stable"):
        path = shutil.which(name)
        if path:
            return path
    return None


def _launch_face_browser():
    """Open /face in Chromium kiosk once Flask is up."""
    global _browser_launched

    if not HELIX_FACE_AUTO_BROWSER or _browser_launched:
        return
    if not USE_REAL_HARDWARE:
        return

    browser = _find_chromium()
    if not browser:
        print("[FACE] Chromium not found — install: sudo apt install -y chromium")
        return

    _browser_launched = True
    # Localhost is most reliable when Chromium runs on the same Pi as Flask.
    url = HELIX_FACE_URL.replace("/:5001", ":5001").replace(":///", "://")
    if "127.0.0.1" not in url and "localhost" not in url:
        url = "http://127.0.0.1:5001/face"
    env = _display_env()

    def _open():
        # Wait for Flask to accept connections (auto-browser starts at boot).
        env = _display_env()
        for _ in range(30):
            try:
                subprocess.run(
                    ["curl", "-sf", "http://127.0.0.1:5001/face/public"],
                    env=env,
                    timeout=2,
                    check=True,
                    capture_output=True,
                )
                break
            except (subprocess.CalledProcessError, FileNotFoundError, subprocess.TimeoutExpired):
                time.sleep(1)
        else:
            print("[FACE] Flask not ready — Chromium may show connection error; retrying URL anyway")
        try:
            subprocess.Popen(
                [
                    browser,
                    f"--app={url}",
                    "--start-fullscreen",
                    "--noerrdialogs",
                    "--disable-infobars",
                    "--disable-session-crashed-bubble",
                    "--check-for-update-interval=31536000",
                ],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            print(f"[FACE] Chromium opened: {url}")
        except Exception as e:
            print(f"[FACE] Could not open Chromium: {e}")

    threading.Thread(target=_open, daemon=True, name="helix-face-browser").start()


def _worker_loop():
    if not USE_REAL_HARDWARE:
        print("[FACE] Display skipped (simulation mode)")
        return

    print(f"[FACE] Display mode: {HELIX_FACE_MODE}")
    if HELIX_FACE_AUTO_BROWSER:
        _launch_face_browser()
    elif HELIX_FACE_MODE == "wallpaper":
        print("[FACE] Tip: set HELIX_FACE_AUTO_BROWSER=true to open /face in Chromium")

    while _running:
        try:
            face = _queue.get(timeout=0.5)
        except queue.Empty:
            continue
        try:
            _apply_face(face)
        except Exception as e:
            print(f"[FACE] Update failed ({face}): {e}")


def _idle_loop():
    from services.face_state import get_effective_face

    while _running:
        time.sleep(2)
        try:
            show_face(get_effective_face(), bump_activity=False)
        except Exception:
            pass


def show_face(face_name, *, bump_activity=True):
    if bump_activity:
        from services.face_state import touch_activity

        touch_activity()
    if not USE_REAL_HARDWARE:
        print(f"[FACE] {face_name}")
        return
    try:
        _queue.put_nowait(face_name)
    except queue.Full:
        pass


def start_face_display():
    global _worker_thread, _idle_thread, _running

    if HELIX_FACE_MODE == "off":
        print("[FACE] Display disabled (HELIX_FACE_MODE=off)")
        return

    if _worker_thread and _worker_thread.is_alive():
        return

    _running = True
    _worker_thread = threading.Thread(
        target=_worker_loop,
        daemon=True,
        name="helix-face-display",
    )
    _worker_thread.start()

    _idle_thread = threading.Thread(
        target=_idle_loop,
        daemon=True,
        name="helix-face-idle",
    )
    _idle_thread.start()

    from services.face_state import get_effective_face

    show_face(get_effective_face(), bump_activity=False)
    _launch_face_browser()


def stop_face_display():
    global _running
    _running = False
