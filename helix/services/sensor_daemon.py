# services/sensor_daemon.py — background DHT22 reader (Arduino UART or Pi GPIO)

import re
import threading
import time

from services.arduino_serial import resolve_arduino_port
from services.config import (
    ARDUINO_SERIAL_BAUD,
    ARDUINO_SERIAL_PORT,
    HELIX_SENSOR_SIMULATE,
    HELIX_SENSOR_SOURCE,
    USE_REAL_HARDWARE,
)

_TEMP_HUM_RE = re.compile(r"TEMP:([\d.]+),HUM:([\d.]+)")
_READY_RE = re.compile(r"HELIX_DHT_READY", re.IGNORECASE)
_ERR_RE = re.compile(r"ERR:(\w+)")
_READY_TIMEOUT_S = 15.0
_DEBUG_LINE_INTERVAL_S = 30.0

_state = {
    "temperature": None,
    "humidity": None,
    "mode": "Simulation",
    "port": None,
    "updated_at": None,
    "error": None,
}
_lock = threading.Lock()
_running = False
_thread = None
_started_at = None
_last_debug_log = 0.0


def _set_state(**kwargs):
    with _lock:
        _state.update(kwargs)


def _waiting_error():
    port = resolve_arduino_port()
    return (
        f"No data from Arduino on {port}. "
        "Try USB: plug Arduino into Pi USB (data cable) and set HELIX_ARDUINO_PORT=/dev/ttyACM0. "
        "Or GPIO UART: level shifter A1→pin8, A2→pin10, B1→Arduino RX, B2→Arduino TX, common GND."
    )


def get_sensor_status():
    """Latest cached reading for API / dashboard."""
    with _lock:
        data = dict(_state)
    stale = True
    if data.get("updated_at"):
        stale = (time.time() - data["updated_at"]) > 10

    if not USE_REAL_HARDWARE:
        return {
            "success": True,
            "type": "sensor",
            "temperature": data.get("temperature") if data.get("temperature") is not None else 24,
            "humidity": data.get("humidity") if data.get("humidity") is not None else 55,
            "mode": data.get("mode") or "Simulation",
            "updated_at": data.get("updated_at"),
            "stale": stale,
            "error": data.get("error"),
        }

    if data.get("temperature") is None:
        err = data.get("error")
        if not err and _started_at and (time.time() - _started_at) > _READY_TIMEOUT_S:
            err = _waiting_error()
        if err:
            return {
                "success": False,
                "type": "sensor",
                "temperature": None,
                "humidity": None,
                "mode": data.get("mode"),
                "updated_at": data.get("updated_at"),
                "stale": True,
                "error": err,
            }

    return {
        "success": True,
        "type": "sensor",
        "temperature": data.get("temperature"),
        "humidity": data.get("humidity"),
        "mode": data.get("mode"),
        "port": data.get("port"),
        "updated_at": data.get("updated_at"),
        "stale": stale,
        "error": data.get("error"),
    }


def _simulation_loop():
    while _running:
        _set_state(
            temperature=24,
            humidity=55,
            mode="Simulation",
            updated_at=time.time(),
            error=None,
        )
        time.sleep(2)


def _pi_dht_loop():
    import adafruit_dht  # type: ignore
    import board  # type: ignore

    sensor = adafruit_dht.DHT22(board.D4)
    while _running:
        try:
            temp = sensor.temperature
            hum = sensor.humidity
            if temp is None or hum is None:
                raise RuntimeError("DHT22 returned no reading on GPIO4")
            _set_state(
                temperature=round(float(temp), 1),
                humidity=round(float(hum), 1),
                mode="Real (Pi GPIO4)",
                updated_at=time.time(),
                error=None,
            )
        except Exception as e:
            _set_state(error=str(e), mode="Real (Pi GPIO4)")
            print(f"[SENSOR] Pi DHT read failed: {e}")
        time.sleep(2)


def _log_unmatched_line(line):
    """Log unexpected UART text (throttled). Not a crash — usually boot noise or bad baud."""
    global _last_debug_log
    if not line:
        return
    if _READY_RE.search(line):
        return
    if _ERR_RE.search(line):
        return
    # Very short/garbled fragments are common on UART connect; skip noise.
    if len(line) < 4 or not any(c.isdigit() for c in line):
        return
    now = time.time()
    if now - _last_debug_log < _DEBUG_LINE_INTERVAL_S:
        return
    _last_debug_log = now
    print(
        f"[SENSOR] Ignored serial line (not TEMP:…,HUM:…): {line!r} "
        f"— check baud {ARDUINO_SERIAL_BAUD}, cable, HELIX_ARDUINO_PORT"
    )


def _arduino_loop():
    import serial  # type: ignore

    global _last_debug_log

    port = resolve_arduino_port()
    baud = ARDUINO_SERIAL_BAUD
    ser = None
    backoff = 2
    active_port = port

    while _running:
        try:
            if ser is None or not ser.is_open:
                active_port = resolve_arduino_port()
                ser = serial.Serial(active_port, baud, timeout=1)
                ser.reset_input_buffer()
                backoff = 2
                _last_debug_log = 0.0
                _set_state(port=active_port, mode="Real (Arduino)")
                print(f"[SENSOR] Arduino serial open on {active_port} @ {baud}")

            raw = ser.readline()
            if not raw:
                if _started_at and (time.time() - _started_at) > _READY_TIMEOUT_S:
                    _set_state(error=_waiting_error(), mode="Real (Arduino)")
                continue

            line = raw.decode("utf-8", errors="ignore").strip()
            if not line:
                continue

            if _READY_RE.search(line):
                _set_state(error=None, mode="Real (Arduino)", port=active_port)
                print(f"[SENSOR] Arduino ready on {active_port}")
                continue

            err_m = _ERR_RE.search(line)
            if err_m:
                _set_state(error=f"Arduino: {err_m.group(1)}", mode="Real (Arduino)")
                print(f"[SENSOR] Arduino reported: {line}")
                continue

            m = _TEMP_HUM_RE.search(line)
            if not m:
                _log_unmatched_line(line)
                continue

            _set_state(
                temperature=round(float(m.group(1)), 1),
                humidity=round(float(m.group(2)), 1),
                mode="Real (Arduino USB)" if "ACM" in (active_port or "") or "USB" in (active_port or "") else "Real (Arduino)",
                port=active_port,
                updated_at=time.time(),
                error=None,
            )
        except Exception as e:
            if ser is not None:
                try:
                    ser.close()
                except Exception:
                    pass
                ser = None
            _set_state(error=str(e), mode="Real (Arduino)")
            print(f"[SENSOR] Arduino serial error: {e}")
            time.sleep(backoff)
            backoff = min(backoff * 2, 30)


def _daemon_worker():
    if not USE_REAL_HARDWARE or HELIX_SENSOR_SIMULATE:
        _simulation_loop()
        return

    source = (HELIX_SENSOR_SOURCE or "arduino").strip().lower()

    if source in ("simulate", "simulation", "demo"):
        _simulation_loop()
        return

    if source == "pi":
        _pi_dht_loop()
        return

    _arduino_loop()


def start_sensor_daemon():
    """Start background sensor reader (idempotent)."""
    global _running, _thread, _started_at

    if _thread and _thread.is_alive():
        return

    _started_at = time.time()
    _running = True
    _thread = threading.Thread(target=_daemon_worker, daemon=True, name="helix-sensor")
    _thread.start()
    print("[SENSOR] Daemon started")


def stop_sensor_daemon():
    global _running
    _running = False
