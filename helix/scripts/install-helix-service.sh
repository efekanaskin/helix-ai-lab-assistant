#!/usr/bin/env bash
# Install HELIX as a systemd service (starts on every Pi boot).
# Run: bash scripts/install-helix-service.sh

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SERVICE_NAME="helix"
UNIT_SRC="$ROOT/scripts/helix.service"
UNIT_DST="/etc/systemd/system/${SERVICE_NAME}.service"

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Run with sudo: sudo bash scripts/install-helix-service.sh"
  exit 1
fi

if [[ ! -x "$ROOT/venv/bin/python" ]]; then
  echo "Missing venv at $ROOT/venv — create it first."
  exit 1
fi

if [[ ! -f "$ROOT/app.py" ]]; then
  echo "app.py not found in $ROOT"
  exit 1
fi

install -m 644 "$UNIT_SRC" "$UNIT_DST"
systemctl daemon-reload
systemctl enable "$SERVICE_NAME.service"
systemctl restart "$SERVICE_NAME.service"

echo ""
echo "HELIX service installed and started."
echo "  status:  sudo systemctl status helix"
echo "  logs:    journalctl -u helix -f"
echo "  stop:    sudo systemctl stop helix"
echo "  disable: sudo systemctl disable helix"
