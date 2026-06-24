#!/bin/bash
# Quick Arduino serial test — stop app.py first (Ctrl+C), then:
#   bash scripts/test-arduino-serial.sh
set -euo pipefail

BAUD="${HELIX_ARDUINO_BAUD:-9600}"
VENV_PYTHON="$(dirname "$0")/../venv/bin/python"
ROOT="$(dirname "$0")/.."

PORTS=()
if [[ -n "${HELIX_ARDUINO_PORT:-}" ]]; then
  PORTS+=("$HELIX_ARDUINO_PORT")
fi
for p in /dev/ttyACM0 /dev/ttyACM1 /dev/ttyUSB0 /dev/ttyUSB1 /dev/serial0; do
  [[ -e "$p" ]] || continue
  already=0
  for x in "${PORTS[@]:-}"; do [[ "$x" == "$p" ]] && already=1; done
  [[ $already -eq 0 ]] && PORTS+=("$p")
done

if [[ ${#PORTS[@]} -eq 0 ]]; then
  echo "No serial ports found. Plug Arduino into Pi USB or wire GPIO UART."
  exit 1
fi

for PORT in "${PORTS[@]}"; do
  if fuser "$PORT" >/dev/null 2>&1; then
    echo "SKIP $PORT (in use — stop app.py first)"
    continue
  fi

  echo "========================================"
  echo "Testing $PORT @ $BAUD for 12 seconds..."
  echo "Expected: HELIX_DHT_READY  or  TEMP:24.5,HUM:55.0"
  echo ""

  if HELIX_ARDUINO_PORT="$PORT" HELIX_ARDUINO_BAUD="$BAUD" "$VENV_PYTHON" - <<'PY'
import os
import re
import sys
import time

import serial

port = os.environ["HELIX_ARDUINO_PORT"]
baud = int(os.environ.get("HELIX_ARDUINO_BAUD", "9600"))
pattern = re.compile(r"TEMP:([\d.]+),HUM:([\d.]+)")

with serial.Serial(port, baud, timeout=1) as ser:
    ser.reset_input_buffer()
    deadline = time.time() + 12
    while time.time() < deadline:
        raw = ser.readline()
        if not raw:
            continue
        line = raw.decode("utf-8", errors="ignore").strip()
        if not line:
            continue
        print(f"  << {line}")
        m = pattern.search(line)
        if m:
            print(f"\nOK on {port}: {m.group(1)}°C, {m.group(2)}% humidity")
            sys.exit(0)

print(f"\nNo TEMP/HUM on {port}")
sys.exit(1)
PY
  then
    echo ""
    echo "Use this in .env: HELIX_ARDUINO_PORT=$PORT"
    exit 0
  fi
  echo ""
done

echo "No working port found."
echo ""
echo "Arduino works on PC Serial Monitor = USB path OK."
echo "Easiest fix: connect Arduino to Pi with a USB DATA cable (not charger-only)."
echo "Then run this script again — should find /dev/ttyACM0."
echo ""
echo "GPIO UART (level shifter) needs Pi pin 8=TX, pin 10=RX, plus core_freq_min=250:"
echo "  sudo bash scripts/enable-arduino-uart.sh && sudo reboot"
exit 1
