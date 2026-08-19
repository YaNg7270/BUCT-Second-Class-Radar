from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from bs4 import BeautifulSoup

from app import (
    Database,
    RadarError,
    classify_article,
    extract_fields,
    normalize_url,
    parse_feed_bytes,
    parse_feedwe_payload,
    parse_wechat_article,
    verify_account,
)


FIXTURES = Path(__file__).parent / "fixtures"


class FeedAndParsingTests(unittest.TestCase):
    def test_normal_feed_and_tracking_url_cleanup(self) -> None:
        entries = parse_feed_bytes((FIXTURES / "normal_rss.xml").read_bytes())
        self.assertEqual(2, len(entries))
        self.assertEqual("https://mp.weixin.qq.com/s/article-one", entries[0]["url"])
        self.assertEqual("学术讲座报名通知", entries[0]["title"])

    def test_empty_feed_is_error(self) -> None:
        with self.assertRaises(RadarError):
            parse_feed_bytes((FIXTURES / "empty_rss.xml").read_bytes())

    def test_feedwe_payload_is_normalized(self) -> None:
        payload = json.loads((FIXTURES / "feedwe_today.json").read_text(encoding="utf-8"))
        entries = parse_feedwe_payload(payload)
        self.assertEqual(3, len(entries))
        self.assertEqual("北化生物圈", entries[0]["account_name"])
        self.assertEqual("https://mp.weixin.qq.com/s/feedwe-target-1", entries[0]["url"])
        self.assertTrue(entries[0]["published_at"].endswith("+08:00"))

    def test_invalid_feedwe_payload_is_error(self) -> None:
        with self.assertRaises(RadarError):
            parse_feedwe_payload({"articles": "not-a-list"})

    def test_url_keeps_wechat_identity_parameters(self) -> None:
        url = (
            "https://mp.weixin.qq.com/s?__biz=abc&mid=1&idx=2&sn=3"
            "&scene=1&utm_medium=test#fragment"
        )
        normalized = normalize_url(url)
        self.assertIn("__biz=abc", normalized)
        self.assertIn("mid=1", normalized)
        self.assertNotIn("scene=", normalized)
        self.assertNotIn("utm_", normalized)
        self.assertNotIn("#", normalized)

    def test_wechat_article_parsing(self) -> None:
        feed_item = {
            "title": "RSS标题",
            "url": "https://mp.weixin.qq.com/s/article-one",
            "published_at": "2026-08-03T08:00:00+08:00",
            "summary": "RSS摘要",
            "feed_content": "",
        }
        parsed = parse_wechat_article(
            (FIXTURES / "wechat_article.html").read_text(encoding="utf-8"), feed_item
        )
        self.assertEqual("北化生物圈", parsed["account_name"])
        self.assertEqual("活动候选", parsed["article_kind"])
        self.assertIn("智", parsed["dimensions"])
        self.assertEqual("2026年8月20日 14:00", parsed["activity_time"])
        self.assertEqual("2026年8月18日 18:00", parsed["deadline"])
        self.assertEqual("科技大厦报告厅", parsed["location"])
        self.assertEqual("https://example.test/signup", parsed["signup_url"])

    def test_source_verification_states(self) -> None:
        source = {"name": "北化生物圈", "aliases": ["北化生物圈", "BUCT生命学院"]}
        self.assertEqual("verified", verify_account(" 北化生物圈 ", source))
        self.assertEqual("verified", verify_account("BUCT生命学院", source))
        self.assertEqual("unverified", verify_account("", source))
        self.assertEqual("conflict", verify_account("其他公众号", source))

    def test_result_article_and_dimension_multilabel(self) -> None:
        kind, dimensions = classify_article("竞赛喜报", "体育竞赛获奖结果公示", {})
        self.assertEqual("新闻/结果", kind)
        self.assertIn("智", dimensions)
        self.assertIn("体", dimensions)

    def test_missing_fields_stay_empty(self) -> None:
        fields = extract_fields("这是一篇没有时间地点和报名方式的普通文章", BeautifulSoup("", "html.parser"))
        self.assertEqual(
            {"activity_time": "", "deadline": "", "location": "", "signup_url": ""},
            fields,
        )


class DatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "radar.db"
        self.database = Database(self.db_path)
        self.database.initialize()
        self.database.sync_sources(
            [{"name": "北化生物圈", "rss_url": "https://example.test/feed", "enabled": True}]
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def sample_article(self) -> dict[str, object]:
        return {
            "title": "讲座报名",
            "url": "https://mp.weixin.qq.com/s/unique",
            "published_at": "2026-08-03T08:00:00+08:00",
            "summary": "欢迎报名",
            "content_text": "学术讲座报名",
            "account_name": "北化生物圈",
            "article_kind": "活动候选",
            "activity_time": "",
            "deadline": "",
            "location": "",
            "signup_url": "",
            "dimensions": ["智"],
        }

    def test_restart_and_duplicate_do_not_create_second_row(self) -> None:
        source_id = self.database.source_id("北化生物圈")
        article = self.sample_article()
        self.assertTrue(self.database.save_article(source_id, article, "verified"))

        reopened = Database(self.db_path)
        reopened.initialize()
        self.assertFalse(reopened.save_article(source_id, article, "verified"))
        self.assertEqual(1, len(reopened.list_articles()))

    def test_unverified_article_is_not_in_activity_brief_filter(self) -> None:
        source_id = self.database.source_id("北化生物圈")
        self.database.save_article(source_id, self.sample_article(), "unverified")
        self.assertEqual([], self.database.list_articles(kind="activity"))
        self.assertEqual(1, len(self.database.list_articles(kind="unverified")))

    def test_dimensions_are_returned_as_list(self) -> None:
        source_id = self.database.source_id("北化生物圈")
        self.database.save_article(source_id, self.sample_article(), "verified")
        row = self.database.list_articles(dimension="智")[0]
        self.assertEqual(["智"], row["dimensions"])


if __name__ == "__main__":
    unittest.main()
