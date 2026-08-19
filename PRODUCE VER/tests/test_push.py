# -*- coding: utf-8 -*-
"""MiPush payload minimization, idempotency and retry state tests."""

import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from helpers import SRC_DIR  # noqa: F401

from radar.classify import ClassificationResult
from radar.db import Database
from radar.push import MiPushSender, PushWorker


class PushResponse:
    def __init__(self, payload: dict, status_code: int = 200):
        self.payload = payload
        self.status_code = status_code

    def json(self):
        return self.payload


class PushSession:
    def __init__(self, response: PushResponse):
        self.response = response
        self.calls = []

    def post(self, url, headers, data, timeout):
        self.calls.append({"url": url, "headers": headers, "data": data, "timeout": timeout})
        return self.response


class PushTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "radar.db")
        self.db.initialize()
        self.db.sync_sources([{"name": "北化生物圈", "enabled": True}])
        self.db.save_article(
            self.db.source_id("北化生物圈"),
            {
                "title": "活动报名｜测试",
                "url": "https://mp.weixin.qq.com/s/a",
                "provider": "feedwe",
                "external_id": "f1",
                "source_verification": "verified",
                "classification": ClassificationResult(
                    article_kind="活动候选", screening_layer="A"
                ),
            },
        )
        _, code, _ = self.db.create_pairing_code()
        device = self.db.consume_pairing_code(code)
        self.db.register_device(device["id"], reg_id="secret-reg-id")
        self.db.queue_alert(1, channel="internal", priority="urgent")

    def tearDown(self):
        self.tmp.cleanup()

    def test_success_payload_is_minimal_and_idempotent(self):
        session = PushSession(
            PushResponse({"result": "ok", "code": 0, "data": {"id": "msg-1"}})
        )
        sender = MiPushSender(
            app_secret="app-secret",
            package_name="com.buct.secondclassradar",
            channel_id="activity-channel",
            session=session,
        )
        worker = PushWorker(self.db, sender)
        result = worker.run_once()
        self.assertEqual(result, {"fanned_out": 1, "sent": 1, "failed": 0})
        self.assertEqual(worker.run_once()["sent"], 0)
        call = session.calls[0]
        self.assertEqual(call["headers"]["Authorization"], "key=app-secret")
        payload = json.loads(call["data"]["payload"])
        self.assertEqual(
            set(payload), {"brief_id", "alert_id", "title", "source", "priority"}
        )
        self.assertNotIn("reg_id", payload)
        self.assertNotIn("app-secret", json.dumps(call["data"], ensure_ascii=False))
        self.assertEqual(call["data"]["extra.channel_id"], "activity-channel")
        with closing(self.db.connect()) as connection:
            row = connection.execute(
                "SELECT * FROM alerts WHERE channel = 'mipush'"
            ).fetchone()
        self.assertEqual(row["status"], "PROVIDER_ACCEPTED")
        self.assertEqual(row["provider_message_id"], "msg-1")

    def test_provider_failure_enters_bounded_retry(self):
        session = PushSession(PushResponse({"result": "error", "code": 65015}))
        sender = MiPushSender(
            app_secret="app-secret",
            package_name="com.buct.secondclassradar",
            channel_id="activity-channel",
            session=session,
        )
        result = PushWorker(self.db, sender).run_once()
        self.assertEqual(result["failed"], 1)
        with closing(self.db.connect()) as connection:
            row = connection.execute(
                "SELECT * FROM alerts WHERE channel = 'mipush'"
            ).fetchone()
        self.assertEqual(row["status"], "RETRY_WAIT")
        self.assertEqual(row["attempts"], 1)
        self.assertTrue(row["next_retry_at"])


if __name__ == "__main__":
    unittest.main()
