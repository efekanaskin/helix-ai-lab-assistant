# services/arduino_serial.py — find Arduino serial port on the Pi

import glob
import os

_USB_PORTS = (
    "/dev/ttyACM0",
    "/dev/ttyACM1",
    "/dev/ttyUSB0",
    "/dev/ttyUSB1",
)


def list_candidate_ports():
    ports = []
    seen = set()
    for path in _USB_PORTS:
        if os.path.exists(path) and path not in seen:
            seen.add(path)
            ports.append(path)
    for pattern in ("/dev/ttyACM*", "/dev/ttyUSB*", "/dev/serial*"):
        for path in sorted(glob.glob(pattern)):
            if path in seen:
                continue
            seen.add(path)
            if os.path.exists(path):
                ports.append(path)
    return ports


def resolve_arduino_port(explicit=None):
    """
    Pick Arduino serial device.

    If HELIX_ARDUINO_PORT is set in the environment, that wins.
    Otherwise prefer USB (/dev/ttyACM0) over GPIO UART (/dev/serial0).
    """
    env_port = (os.environ.get("HELIX_ARDUINO_PORT") or "").strip()
    preferred = (explicit or env_port or "").strip()

    if preferred:
        if os.path.exists(preferred):
            return preferred
        return preferred

    for path in _USB_PORTS:
        if os.path.exists(path):
            return path

    if os.path.exists("/dev/serial0"):
        return "/dev/serial0"

    return "/dev/ttyACM0"
