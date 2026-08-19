from __future__ import annotations

import os
import unittest

import requests

from app import (
    FEEDWE_TODAY_URL,
    build_http_session,
    get_feedwe_api_key,
    parse_feed_bytes,
    parse_feedwe_payload,
)


class LiveRssSmokeTest(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("RADAR_SMOKE_RSS_URL"), "未设置 RADAR_SMOKE_RSS_URL")
    def test_live_rss_can_be_parsed(self) -> None:
        response = requests.get(os.environ["RADAR_SMOKE_RSS_URL"], timeout=15)
        response.raise_for_status()
        entries = parse_feed_bytes(response.content)
        self.assertGreater(len(entries), 0)


class LiveFeedWeSmokeTest(unittest.TestCase):
    @unittest.skipUnless(
        os.environ.get("RADAR_RUN_FEEDWE_SMOKE") == "1",
        "未设置 RADAR_RUN_FEEDWE_SMOKE=1",
    )
    def test_live_feedwe_api(self) -> None:
        api_key = get_feedwe_api_key()
        self.assertTrue(api_key, "未配置 FEEDWE_API_KEY")
        response = build_http_session().get(
            FEEDWE_TODAY_URL,
            headers={"x-api-key": api_key},
            timeout=15,
        )
        response.raise_for_status()
        self.assertIsInstance(parse_feedwe_payload(response.json()), list)


if __name__ == "__main__":
    unittest.main()
