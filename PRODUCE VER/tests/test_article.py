# -*- coding: utf-8 -*-
"""article.py 单元测试：URL 规范化、账号核验、正文解析与字段抽取。"""

import unittest
import tempfile
from pathlib import Path

from helpers import FIXTURES, SRC_DIR  # noqa: F401

from radar.article import (
    clean_text,
    compact_text,
    extract_fields,
    normalize_url,
    parse_wechat_article,
    verify_account,
)
from radar.classify import ARTICLE_KIND_ACTIVITY


class NormalizeUrlTests(unittest.TestCase):
    def test_strips_tracking_keeps_wechat_keys(self):
        url = (
            "https://mp.weixin.qq.com/s/abc123?"
            "scene=1&utm_source=share&__biz=MzA1&mid=265&idx=1&sn=xyz&from=singlemessage"
        )
        normalized = normalize_url(url)
        self.assertIn("__biz=MzA1", normalized)
        self.assertIn("mid=265", normalized)
        self.assertIn("idx=1", normalized)
        self.assertIn("sn=xyz", normalized)
        self.assertNotIn("scene", normalized)
        self.assertNotIn("utm_source", normalized)
        self.assertNotIn("from=", normalized)

    def test_sorts_query_and_lowercases(self):
        url = "HTTPS://MP.Weixin.QQ.com/s/abc?b=2&a=1"
        self.assertEqual(normalize_url(url), "https://mp.weixin.qq.com/s/abc?a=1&b=2")

    def test_empty_and_bad_scheme(self):
        self.assertEqual(normalize_url(""), "")
        self.assertEqual(normalize_url("javascript:alert(1)"), "javascript:alert(1)")


class VerifyAccountTests(unittest.TestCase):
    def setUp(self):
        self.source = {
            "name": "北化化工",
            "aliases": ["北化化工", "BUCTChemE"],
        }

    def test_verified(self):
        self.assertEqual(verify_account("北化化工", self.source), "verified")
        self.assertEqual(verify_account("北化化工（官方）", {"name": "北化化工", "aliases": ["北化化工（官方）"]}), "verified")

    def test_unverified_empty(self):
        self.assertEqual(verify_account("", self.source), "unverified")

    def test_conflict(self):
        self.assertEqual(verify_account("北化生物圈", self.source), "conflict")


class TextTests(unittest.TestCase):
    def test_clean_and_compact(self):
        self.assertEqual(clean_text("<p>你好<b>世界</b></p>"), "你好\n世界")
        self.assertEqual(compact_text("你好 世界", limit=20), "你好 世界")
        self.assertEqual(compact_text("a " * 300, limit=10), "a a a a a…")


class WechatArticleTests(unittest.TestCase):
    def test_parse_fixture_article(self):
        raw_html = (FIXTURES / "wechat_article.html").read_text(encoding="utf-8")
        feed_item = {
            "title": "测试标题",
            "url": "https://mp.weixin.qq.com/s/feed123",
            "published_at": "",
            "summary": "",
            "feed_content": "测试标题",
            "account_name": "北化生物圈",
        }
        article = parse_wechat_article(raw_html, feed_item)
        self.assertEqual(article["account_name"], "北化生物圈")
        self.assertIn("报名", article["content_text"])
        fields = article["fields"]
        self.assertTrue(fields["activity_time"])
        self.assertTrue(fields["deadline"])
        self.assertTrue(fields["location"])
        self.assertTrue(fields["signup_url"].startswith("http"))
        self.assertEqual(article["classification"].article_kind, ARTICLE_KIND_ACTIVITY)

    def test_extract_fields_empty_when_absent(self):
        fields = extract_fields("这是一段没有结构化字段的正文。")
        self.assertEqual(fields["activity_time"], "")
        self.assertEqual(fields["registration_start_raw"], "")
        self.assertEqual(fields["deadline"], "")
        self.assertEqual(fields["location"], "")
        self.assertEqual(fields["signup_url"], "")
        self.assertEqual(fields["registration_start_resolution"], "unknown")

    def test_registration_start_requires_explicit_year_for_normalization(self):
        explicit = extract_fields("报名开始时间：2026年8月6日 09:30")
        self.assertEqual(explicit["registration_start_raw"], "2026年8月6日 09:30")
        self.assertEqual(
            explicit["registration_start_at"], "2026-08-06T09:30+08:00"
        )
        self.assertEqual(explicit["registration_start_resolution"], "explicit")

        yearless = extract_fields("报名开始时间：8月6日 09:30")
        self.assertEqual(yearless["registration_start_raw"], "8月6日 09:30")
        self.assertEqual(yearless["registration_start_at"], "")
        self.assertEqual(yearless["registration_start_resolution"], "unknown")

    def test_chem_college_questionnaire_start_labels_are_extracted(self):
        labeled = extract_fields("问卷开始时间：5月22日10:00")
        self.assertEqual(labeled["registration_start_raw"], "5月22日10:00")

        sentence = extract_fields("报名开启：问卷将于3月20日12:00正式开放")
        self.assertEqual(sentence["registration_start_raw"], "3月20日12:00")


if __name__ == "__main__":
    unittest.main()
