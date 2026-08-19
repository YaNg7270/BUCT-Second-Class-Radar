#!/usr/bin/env bash
set -euo pipefail
set -a
source /etc/buct-radar/radar.env
set +a
exec /opt/buct-radar/.venv/bin/python /opt/buct-radar/scripts/live_loopback_check.py
