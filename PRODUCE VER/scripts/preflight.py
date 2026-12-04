# -*- coding: utf-8 -*-
"""Read-only release layout checks plus an isolated migration/import probe."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))

REQUIRED = (
    "config.example.json",
    "requirements.txt",
    "src/radar/collector.py",
    "src/radar/wechat.py",
    "src/radar/web.py",
    "src/radar/push.py",
    "src/radar/media.py",
    "src/radar/ai_review.py",
    "migrations/004_mobile_api_media.sql",
    "migrations/005_android_basic_contract.sql",
    "migrations/006_ai_review.sql",
    "migrations/007_ai_review_recall.sql",
    "migrations/008_platform_activity_api.sql",
    "templates/index.html",
    "static/radar.js",
    "docs/mobile-api.openapi.yaml",
    "docs/platform-api-v1.md",
    "docs/platform-api.openapi.yaml",
    "deploy/systemd/radar-collector.service",
    "deploy/systemd/radar-web.service",
    "deploy/systemd/radar-ai.service",
    "deploy/systemd/radar-push.service",
    "deploy/systemd/radar-backup.service",
    "deploy/systemd/radar-backup.timer",
)


def main() -> int:
    missing = [name for name in REQUIRED if not (ROOT / name).is_file()]
    if missing:
        print("PREFLIGHT_FAIL missing=" + ",".join(missing))
        return 1
    config = json.loads((ROOT / "config.example.json").read_text(encoding="utf-8"))
    if config.get("host") != "127.0.0.1":
        print("PREFLIGHT_FAIL host_not_loopback")
        return 1
    from radar.db import Database
    from radar.mobile import API_VERSION

    with tempfile.TemporaryDirectory() as temporary:
        database = Database(Path(temporary) / "radar.db")
        applied = database.initialize()
        if database.schema_version() != 8:
            print("PREFLIGHT_FAIL schema_version")
            return 1
    print(
        f"PREFLIGHT_OK api={API_VERSION} schema=8 migrations={','.join(map(str, applied))}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
