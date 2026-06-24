# services/output.py
#
# This file now redirects to the separate hardware files.
# All old code that imports from output.py still works.
#
#   update_oled_display() → oled.py
#   speak_response()      → speaker.py

from services.oled import update_oled_display
from services.speaker import (
    play_cached_sound,
    play_last_said,
    play_timer_started,
    speak_response,
)
