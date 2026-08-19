# -*- coding: utf-8 -*-
"""真实 FeedWe 冒烟测试（只读，门控）。

运行条件：环境变量 RADAR_RUN_FEEDWE_SMOKE=1 且 FEEDWE_API_KEY 已配置。
只读请求今日/历史接口，校验认证与响应结构；绝不打印密钥。
"""

import io
import logging
import os
import unittest

from helpers import SRC_DIR  # noqa: F401

from radar.config import get_feedwe_api_key
from radar.feedwe import FeedWeClient, parse_feedwe_payload

RUN_SMOKE = os.environ.get("RADAR_RUN_FEEDWE_SMOKE") == "1"


@unittest.skipUnless(RUN_SMOKE, "未设置 RADAR_RUN_FEEDWE_SMOKE=1")
class LiveFeedWeSmokeTest(unittest.TestCase):
    def setUp(self):
        self.api_key = get_feedwe_api_key()
        self.assertFalse(
            self.api_key in ("", "test-secret-key"), "需配置真实 FEEDWE_API_KEY"
        )
        # 捕获日志，断言密钥不进入日志
        self.log_capture = io.StringIO()
        handler = logging.StreamHandler(self.log_capture)
        handler.setLevel(logging.DEBUG)
        logging.getLogger("radar").addHandler(handler)
        self.client = FeedWeClient(self.api_key)

    def tearDown(self):
        self.client.close()
        for handler in list(logging.getLogger("radar").handlers):
            if isinstance(handler, logging.StreamHandler) and handler.stream is self.log_capture:
                logging.getLogger("radar").removeHandler(handler)

    def test_today_endpoint_structure(self):
        payload = self.client.fetch_today()
        items = parse_feedwe_payload(payload)
        self.assertIsInstance(items, list)
        for item in items[:5]:
            self.assertTrue(item["url"].startswith("http"))
            self.assertTrue(item["account_name"])
            self.assertTrue(item["external_id"])
            self.assertTrue(item["published_at"])

    def test_history_endpoint_read_only(self):
        payload = self.client.fetch_history(10)
        items = parse_feedwe_payload(payload)
        self.assertLessEqual(len(items), 10)
        self.assertGreaterEqual(len(items), 0)

    def test_key_never_in_logs_or_errors(self):
        try:
            self.client.fetch_today()
        except Exception as exc:  # noqa: BLE001 网络波动允许，但不得泄露密钥
            self.assertNotIn(self.api_key, str(exc))
        logs = self.log_capture.getvalue()
        self.assertNotIn(self.api_key, logs)


if __name__ == "__main__":
    unittest.main()
