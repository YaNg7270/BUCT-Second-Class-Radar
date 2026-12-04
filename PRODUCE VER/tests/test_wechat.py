# -*- coding: utf-8 -*-
"""已知微信链接的正文采集回归。"""

import unittest
from unittest.mock import Mock

from helpers import FakeResponse, SRC_DIR  # noqa: F401
from radar import RadarError
from radar.wechat import fetch_wechat_article, normalize_wechat_article_url


class WeChatFetchTests(unittest.TestCase):
    def test_rejects_non_article_urls_before_network(self):
        session = Mock()
        for url in (
            "https://example.invalid/s/a",
            "https://mp.weixin.qq.com@example.invalid/s/a",
            "https://mp.weixin.qq.com/mp/profile_ext",
            "https://mp.weixin.qq.com/s?scene=1",
        ):
            with self.subTest(url=url), self.assertRaises(RadarError):
                fetch_wechat_article(session, {"url": url})
        session.get.assert_not_called()

    def test_normalizes_long_link_without_dropping_article_identity(self):
        url = "http://mp.weixin.qq.com/s?mid=2&scene=1&sn=4&idx=3&__biz=1"
        self.assertEqual(
            normalize_wechat_article_url(url),
            "http://mp.weixin.qq.com/s?__biz=1&idx=3&mid=2&sn=4",
        )

    def test_revalidates_redirect_before_sending_another_request(self):
        response = FakeResponse(b"", status=302)
        response.headers["Location"] = "https://example.invalid/s/outside"
        session = Mock()
        session.get.return_value = response
        url = "https://mp.weixin.qq.com/s/manual"
        with self.assertRaises(RadarError):
            fetch_wechat_article(session, {"url": url})
        session.get.assert_called_once_with(url, timeout=15, allow_redirects=False)

    def test_follows_same_site_article_redirect_and_reads_image_only_body(self):
        redirect = FakeResponse(b"", status=302)
        redirect.headers["Location"] = "/s/canonical"
        body = FakeResponse(
            b'<div id="js_content"><img data-src="https://mmbiz.qpic.cn/test"></div>'
        )
        session = Mock()
        session.get.side_effect = [redirect, body]
        article = fetch_wechat_article(
            session, {"url": "http://mp.weixin.qq.com/s/manual", "title": "海报"}
        )
        self.assertEqual(
            [call.args[0] for call in session.get.call_args_list],
            ["https://mp.weixin.qq.com/s/manual", "https://mp.weixin.qq.com/s/canonical"],
        )
        self.assertEqual(article["image_urls"], ["https://mmbiz.qpic.cn/test"])
        self.assertEqual(article["published_at"], "")
