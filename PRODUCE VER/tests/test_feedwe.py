# -*- coding: utf-8 -*-
"""feedwe.py 单元测试：时间解析、payload 解析、401/429/超时行为（§5.2）。"""

import json
import unittest
from unittest.mock import Mock

from helpers import FIXTURES, SRC_DIR, FakeResponse, FakeSession  # noqa: F401

from radar import FeedWeAuthError, RadarError
from radar.feedwe import FeedWeClient, parse_feedwe_datetime, parse_feedwe_payload

TODAY = "feedwe.cloud/api/v1/articles/today"
OK_PAYLOAD = {
    "articles": [
        {
            "id": "f1",
            "title": "活动报名｜测试",
            "url": "https://mp.weixin.qq.com/s/abc?utm_source=x&__biz=1&mid=2&idx=3&sn=4",
            "publishDate": "2026-08-04 10:00:00",
            "accountName": "北化生物圈",
        }
    ]
}


class ParseFeedWeTests(unittest.TestCase):
    def test_datetime_naive_to_utc(self):
        # FeedWe 时间为北京时间（无时区）→ UTC 存储
        self.assertEqual(
            parse_feedwe_datetime("2026-08-04 10:00:00"),
            "2026-08-04T02:00:00+00:00",
        )

    def test_datetime_invalid(self):
        self.assertEqual(parse_feedwe_datetime(""), "")
        self.assertEqual(parse_feedwe_datetime("not-a-date"), "")

    def test_payload_fixture(self):
        payload = json.loads(
            (FIXTURES / "feedwe_today.json").read_text(encoding="utf-8")
        )
        items = parse_feedwe_payload(payload)
        self.assertGreaterEqual(len(items), 3)
        for item in items:
            self.assertTrue(item["url"].startswith("http"))
            self.assertTrue(item["account_name"])
            self.assertTrue(item["external_id"])
            self.assertTrue(item["published_at"])

    def test_payload_url_normalized(self):
        items = parse_feedwe_payload(OK_PAYLOAD)
        self.assertNotIn("utm_source", items[0]["url"])
        self.assertIn("__biz=1", items[0]["url"])

    def test_payload_invalid(self):
        with self.assertRaises(RadarError):
            parse_feedwe_payload({"articles": "oops"})
        with self.assertRaises(RadarError):
            parse_feedwe_payload("nope")


class FeedWeClientTests(unittest.TestCase):
    def setUp(self):
        self.session = FakeSession()

    def _client(self):
        return FeedWeClient("test-secret-key", session=self.session)

    def test_401_raises_immediately_without_retry(self):
        self.session.route(TODAY, OK_PAYLOAD, fail_first=999, fail_mode="401")
        with self.assertRaises(FeedWeAuthError):
            self._client().fetch_today()
        self.assertEqual(len(self.session.calls), 1)  # §5.2 401 不重试

    def test_429_retry_then_success(self):
        self.session.route(TODAY, OK_PAYLOAD, fail_first=2, fail_mode="429")
        payload = self._client().fetch_today()
        self.assertEqual(len(self.session.calls), 3)
        self.assertEqual(len(payload["articles"]), 1)

    def test_429_exhausted_raises(self):
        self.session.route(TODAY, OK_PAYLOAD, fail_first=99, fail_mode="429")
        with self.assertRaises(RadarError):
            self._client().fetch_today()

    def test_network_error_retry_then_success(self):
        self.session.route(TODAY, OK_PAYLOAD, fail_first=1, fail_mode="raise")
        payload = self._client().fetch_today()
        self.assertEqual(len(self.session.calls), 2)
        self.assertEqual(len(payload["articles"]), 1)

    def test_client_requires_key(self):
        with self.assertRaises(RadarError):
            FeedWeClient("  ")

    def test_history_paged_crosses_full_pages(self):
        # §3.4：每页都满 → 继续翻页直到 max_pages
        for begin in (0, 1, 2, 3):
            self.session.route(
                f"articles/history?begin={begin}",
                {"articles": [dict(OK_PAYLOAD["articles"][0])]},
            )
        payload = self._client().fetch_history_paged(size=1, max_pages=4)
        self.assertEqual(len(payload["articles"]), 4)
        self.assertEqual(len(self.session.calls), 4)

    def test_discovery_returns_normalized_items_at_both_entry_points(self):
        self.session.route(TODAY, OK_PAYLOAD)
        self.session.route("articles/history?begin=0", OK_PAYLOAD)
        expected = parse_feedwe_payload(OK_PAYLOAD)
        client = self._client()
        self.assertEqual(client.discover_today(), expected)
        self.assertEqual(client.discover_history(10), expected)

    def test_malformed_history_page_is_not_an_empty_tail(self):
        self.session.route("articles/history?begin=0", OK_PAYLOAD)
        self.session.route("articles/history?begin=1", {"status": "unavailable"})
        with self.assertRaisesRegex(RadarError, "格式无效"):
            self._client().discover_history(1)
        self.assertEqual(len(self.session.calls), 2)

    def test_feedwe_credential_is_not_forwarded_on_redirect(self):
        session = Mock()
        response = FakeResponse(b"", status=302)
        response.headers["Location"] = "https://example.invalid/"
        session.get.return_value = response
        with self.assertRaisesRegex(RadarError, "HTTP 302"):
            FeedWeClient("test-secret-key", session=session).discover_today()
        self.assertEqual(session.get.call_count, 1)
        self.assertFalse(session.get.call_args.kwargs["allow_redirects"])

    def test_history_paged_stops_when_short_page(self):
        self.session.route(
            "articles/history?begin=0",
            {"articles": [dict(OK_PAYLOAD["articles"][0])]},
        )
        self.session.route("articles/history?begin=1", {"articles": []})
        payload = self._client().fetch_history_paged(size=1, max_pages=4)
        self.assertEqual(len(payload["articles"]), 1)
        self.assertEqual(len(self.session.calls), 2)

if __name__ == "__main__":
    unittest.main()
