# services/audio_lock.py — I2S mic/speaker share one ALSA card; serialize access.

import threading

_lock = threading.Lock()


def audio_lock():
    return _lock
