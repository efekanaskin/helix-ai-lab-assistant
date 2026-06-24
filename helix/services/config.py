import os
from pathlib import Path

USE_REAL_HARDWARE = True

# I2S speaker (MAX98357A). Empty = auto-detect googlevoicehat card from `aplay -l`
HELIX_ALSA_DEVICE = os.environ.get("HELIX_ALSA_DEVICE", "")
HELIX_TTS_ENGINE = os.environ.get("HELIX_TTS_ENGINE", "piper")  # piper | espeak
HELIX_TTS_VOICE = os.environ.get("HELIX_TTS_VOICE", "en")  # espeak fallback only
HELIX_TTS_SPEED = int(os.environ.get("HELIX_TTS_SPEED", "160"))
# Experiment steps: piper (quality) | espeak (fast). Default piper with espeak fallback on cache miss.
HELIX_EXPERIMENT_TTS = os.environ.get("HELIX_EXPERIMENT_TTS", "piper").lower().strip()

_default_piper = (
    Path(__file__).resolve().parent.parent / "models" / "piper" / "en_US-lessac-medium.onnx"
)
HELIX_PIPER_MODEL = os.environ.get("HELIX_PIPER_MODEL", str(_default_piper))

# INMP441 I2S mic via googlevoicehat ALSA card (arecord -l → card 0)
HELIX_MIC_DEVICE = os.environ.get("HELIX_MIC_DEVICE", "plughw:0,0")
# One recording captures "Hey Helix, set a timer for thirty seconds" in a single pass.
HELIX_WAKE_SECONDS = float(os.environ.get("HELIX_WAKE_SECONDS", "8"))
HELIX_COMMAND_SECONDS = int(os.environ.get("HELIX_COMMAND_SECONDS", "4"))
# Minimum speech amplitude accepted from microphone recording.
# Lower = hears farther/quiet speech but can increase background-noise false triggers.
HELIX_MIC_MIN_PEAK = int(os.environ.get("HELIX_MIC_MIN_PEAK", "18"))
HELIX_AUTO_VOICE = os.environ.get("HELIX_AUTO_VOICE", "true").lower() in ("1", "true", "yes")

# Small I2C OLED (SSD1306). Off by default — HELIX UI runs on HDMI touch screen.
HELIX_OLED_ENABLED = os.environ.get("HELIX_OLED_ENABLED", "false").lower() in (
    "1",
    "true",
    "yes",
)

# Face expressions on Pi HDMI (assets/faces/*.png)
HELIX_FACE_IDLE_SECONDS = int(os.environ.get("HELIX_FACE_IDLE_SECONDS", "90"))
# wallpaper = feh bg | browser = /face page (recommended) | log | off
HELIX_FACE_MODE = os.environ.get("HELIX_FACE_MODE", "browser").lower().strip()
HELIX_DISPLAY = os.environ.get("HELIX_DISPLAY", ":0")
HELIX_FACE_URL = os.environ.get("HELIX_FACE_URL", "http://127.0.0.1:5001/face").strip()
HELIX_FACE_AUTO_BROWSER = os.environ.get("HELIX_FACE_AUTO_BROWSER", "true").lower() in (
    "1",
    "true",
    "yes",
)

# Offline speech-to-text (Vosk) — avoids Gemini quota for wake-word polling
_default_vosk = (
    Path(__file__).resolve().parent.parent / "models" / "vosk-model-small-en-us-0.15"
)
HELIX_VOSK_MODEL = os.environ.get("HELIX_VOSK_MODEL", str(_default_vosk))

# Temperature: arduino (UART) | pi (GPIO4) | simulate (fake values on Pi)
HELIX_SENSOR_SOURCE = os.environ.get("HELIX_SENSOR_SOURCE", "arduino")
HELIX_SENSOR_SIMULATE = os.environ.get("HELIX_SENSOR_SIMULATE", "false").lower() in (
    "1",
    "true",
    "yes",
)
ARDUINO_SERIAL_PORT = os.environ.get("HELIX_ARDUINO_PORT", "")
ARDUINO_SERIAL_BAUD = int(os.environ.get("HELIX_ARDUINO_BAUD", "9600"))
