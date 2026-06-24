#!/bin/bash
# Free Pi UART (GPIO14/15) for Arduino — run once with: sudo bash scripts/enable-arduino-uart.sh
set -euo pipefail

CMDLINE="/boot/firmware/cmdline.txt"
if [[ ! -f "$CMDLINE" ]]; then
  CMDLINE="/boot/cmdline.txt"
fi

if grep -q 'console=serial0' "$CMDLINE"; then
  sed -i 's/console=serial0,115200 //' "$CMDLINE"
  echo "Removed serial console from $CMDLINE"
else
  echo "Serial console already disabled in $CMDLINE"
fi

if ! grep -q '^enable_uart=1' /boot/firmware/config.txt 2>/dev/null; then
  echo "enable_uart=1" >> /boot/firmware/config.txt
  echo "Added enable_uart=1 to config.txt"
fi

CONFIG="/boot/firmware/config.txt"
if [[ -f "$CONFIG" ]] && ! grep -q '^core_freq_min=250' "$CONFIG"; then
  echo "core_freq_min=250" >> "$CONFIG"
  echo "Added core_freq_min=250 (stabilizes GPIO UART baud rate on Pi)"
fi

echo ""
echo "Reboot the Pi: sudo reboot"
echo ""
echo "Tip: USB is easier than GPIO UART — plug Arduino into Pi USB (data cable)."
echo "     HELIX will auto-use /dev/ttyACM0 when available."
