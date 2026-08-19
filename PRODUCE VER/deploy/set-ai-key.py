# -*- coding: utf-8 -*-
"""Safely update DeepSeek settings without placing the key in argv or logs."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path


ENV_PATH = Path("/etc/buct-radar/radar.env")
SETTINGS = {
    "RADAR_AI_MODE": "shadow",
    "RADAR_AI_MODEL": "deepseek-v4-flash",
    "RADAR_AI_TIMEOUT_SECONDS": "20",
    "RADAR_AI_MAX_INPUT_CHARS": "24000",
    "RADAR_AI_MAX_ATTEMPTS": "3",
}


def main() -> int:
    api_key = sys.stdin.readline().strip()
    if not api_key.startswith("sk-") or not 20 <= len(api_key) <= 200:
        print("AI_ENV_UPDATE_FAILED invalid_key", file=sys.stderr)
        return 2
    existing = ENV_PATH.read_text(encoding="utf-8").splitlines()
    updates = {"DEEPSEEK_API_KEY": api_key, **SETTINGS}
    output: list[str] = []
    seen: set[str] = set()
    for line in existing:
        name = line.split("=", 1)[0].strip() if "=" in line else ""
        if name in updates:
            if name not in seen:
                output.append(f"{name}={updates[name]}")
                seen.add(name)
        else:
            output.append(line)
    for name, value in updates.items():
        if name not in seen:
            output.append(f"{name}={value}")
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=ENV_PATH.parent, delete=False
    ) as handle:
        handle.write("\n".join(output) + "\n")
        temporary = Path(handle.name)
    os.chmod(temporary, 0o600)
    os.replace(temporary, ENV_PATH)
    os.chmod(ENV_PATH, 0o600)
    print("AI_ENV_UPDATED mode=shadow")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
