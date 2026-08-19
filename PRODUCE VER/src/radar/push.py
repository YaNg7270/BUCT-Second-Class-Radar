# -*- coding: utf-8 -*-
"""MiPush RegID sender and persistent delivery queue worker."""

from __future__ import annotations

import argparse
import json
import logging
import signal
import threading
import time
from pathlib import Path
from typing import Any

import requests

from .config import DEFAULT_DB_PATH, get_mipush_config
from .db import Database

logger = logging.getLogger("radar.push")

MIPUSH_REGID_URL = "https://api.xmpush.xiaomi.com/v3/message/regid"


class MiPushError(RuntimeError):
    pass


class MiPushSender:
    def __init__(
        self,
        *,
        app_secret: str,
        package_name: str,
        channel_id: str,
        template_id: str = "",
        session: Any | None = None,
    ) -> None:
        if not app_secret or not package_name or not channel_id:
            raise MiPushError("mipush_not_configured")
        self.app_secret = app_secret
        self.package_name = package_name
        self.channel_id = channel_id
        self.template_id = template_id
        self.session = session or requests.Session()

    @classmethod
    def from_environment(cls, session: Any | None = None) -> "MiPushSender":
        return cls(session=session, **get_mipush_config())

    def send(self, alert: dict[str, Any]) -> str:
        payload = {
            "brief_id": int(alert["article_id"]),
            "alert_id": int(alert["id"]),
            "title": str(alert["title"])[:50],
            "source": str(alert["source_name"])[:50],
            "priority": str(alert["priority"]),
        }
        data = {
            "registration_id": alert["reg_id"],
            "restricted_package_name": self.package_name,
            "title": f"{payload['source']}：{payload['title']}"[:50],
            "description": (
                "发现新的活动相关推送，点击查看简报"
                if payload["priority"] == "urgent"
                else "发现新的公众号推送，点击查看详情"
            )[:128],
            "payload": json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
            "time_to_live": str(24 * 60 * 60 * 1000),
            "notify_id": str(int(alert["id"]) % 2_147_483_647),
            "extra.channel_id": self.channel_id,
            "extra.jobkey": f"radar-{int(alert['id'])}"[:20],
            "extra.notify_effect": "2",
            "extra.intent_uri": f"buctradar://brief/{int(alert['article_id'])}",
        }
        if self.template_id:
            data["extra.template_id"] = self.template_id
            data["extra.template_param"] = json.dumps(
                {
                    "source": payload["source"],
                    "title": payload["title"],
                },
                ensure_ascii=False,
                separators=(",", ":"),
            )
        response = self.session.post(
            MIPUSH_REGID_URL,
            headers={"Authorization": f"key={self.app_secret}"},
            data=data,
            timeout=15,
        )
        if response.status_code >= 400:
            raise MiPushError(f"mipush_http_{response.status_code}")
        try:
            result = response.json()
        except ValueError as exc:
            raise MiPushError("mipush_invalid_json") from exc
        if int(result.get("code", -1)) != 0 or result.get("result") != "ok":
            raise MiPushError(f"mipush_error_{result.get('code', 'unknown')}")
        data_result = result.get("data") or {}
        return str(data_result.get("id", ""))[:200]


class PushWorker:
    def __init__(self, database: Database, sender: MiPushSender) -> None:
        self.database = database
        self.sender = sender

    def run_once(self) -> dict[str, int]:
        fanned_out = self.database.fanout_internal_alerts()
        sent = 0
        failed = 0
        for alert in self.database.dispatchable_alerts(limit=50):
            try:
                message_id = self.sender.send(alert)
                self.database.mark_alert_provider_accepted(int(alert["id"]), message_id)
                sent += 1
            except Exception as exc:  # noqa: BLE001 no secret/regid in logs
                self.database.mark_alert_failure(int(alert["id"]), type(exc).__name__)
                logger.warning("MiPush发送失败 alert_id=%s class=%s", alert["id"], type(exc).__name__)
                failed += 1
        return {"fanned_out": fanned_out, "sent": sent, "failed": failed}


def main() -> None:
    parser = argparse.ArgumentParser(description="MiPush提醒队列工作进程")
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH))
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    database = Database(Path(args.db))
    database.initialize()
    sender = MiPushSender.from_environment()
    worker = PushWorker(database, sender)
    if args.once:
        worker.run_once()
        return
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    while not stop.is_set():
        worker.run_once()
        stop.wait(2.0)


if __name__ == "__main__":
    main()
