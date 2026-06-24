# services/oled.py — optional small I2C OLED (SSD1306).
# Default off: lab uses HDMI touch screen + web UI (index.html).

from services.config import HELIX_OLED_ENABLED

_device = None


def update_oled_display(text):
    """No-op unless HELIX_OLED_ENABLED=true and luma.oled is installed."""
    if not HELIX_OLED_ENABLED:
        return None

    try:
        _real_oled(text)
        return f"OLED: {text}"
    except ImportError:
        print("[OLED] HELIX_OLED_ENABLED=true but luma.oled not installed")
        return None
    except Exception as e:
        print(f"OLED Error: {e}")
        return None


def clear_oled():
    if not HELIX_OLED_ENABLED:
        return
    try:
        _get_device().clear()
    except Exception as e:
        print(f"OLED Clear Error: {e}")


def _get_device():
    global _device
    if _device is not None:
        return _device

    from luma.core.interface.serial import i2c
    from luma.oled.device import ssd1306

    serial = i2c(port=1, address=0x3C)
    _device = ssd1306(serial)
    return _device


def _real_oled(text):
    from luma.core.render import canvas

    device = _get_device()
    display = (text or "").strip()[:32]

    with canvas(device) as draw:
        if len(display) > 16:
            draw.text((0, 0), display[:16], fill="white")
            draw.text((0, 20), display[16:], fill="white")
        else:
            draw.text((0, 0), display, fill="white")
