from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import urlopen

import requests

from app import FEEDWE_TODAY_URL, RadarApp, make_server


FIXTURES = Path(__file__).parent / "fixtures"


class FakeResponse:
    def __init__(self, content: bytes, url: str, status: int = 200):
        self.content = content
        self.url = url
        self.status_code = status

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")


class FakeSession:
    def __init__(self, responses: dict[str, FakeResponse | Exception]):
        self.responses = responses
        self.headers: dict[str, str] = {}
        self.calls: list[tuple[str, dict[str, str] | None]] = []

    def get(
        self,
        url: str,
        timeout: int,
        headers: dict[str, str] | None = None,
    ) -> FakeResponse:
        self.calls.append((url, headers))
        response = self.responses[url]
        if isinstance(response, Exception):
            raise response
        return response


class IntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.config_path = root / "config.json"
        self.db_path = root / "radar.db"
        self.log_path = root / "radar.log"
        self.radars: list[RadarApp] = []

    def tearDown(self) -> None:
        for radar in self.radars:
            radar.shutdown()
        self.temp.cleanup()

    def write_config(self, sources: list[dict[str, object]]) -> None:
        self.config_path.write_text(
            json.dumps(
                {
                    "poll_interval_minutes": 10,
                    "host": "127.0.0.1",
                    "port": 8765,
                    "sources": sources,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    def write_feedwe_config(self) -> None:
        self.config_path.write_text(
            json.dumps(
                {
                    "poll_interval_minutes": 10,
                    "feedwe": {
                        "enabled": True,
                        "poll_interval_seconds": 15,
                        "history_backfill_size": 0,
                    },
                    "host": "127.0.0.1",
                    "port": 8765,
                    "sources": [
                        {
                            "name": "北化生物圈",
                            "aliases": ["北化生物圈"],
                            "provider": "feedwe",
                            "alert": True,
                            "rss_url": "",
                            "enabled": True,
                        },
                        {
                            "name": "央视新闻",
                            "aliases": ["央视新闻"],
                            "provider": "feedwe",
                            "alert": False,
                            "rss_url": "",
                            "enabled": True,
                        },
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )

    def test_sync_new_then_duplicate_article(self) -> None:
        source = {
            "name": "北化生物圈",
            "aliases": ["北化生物圈"],
            "rss_url": "https://example.test/feed",
            "enabled": True,
        }
        self.write_config([source])
        feed = (FIXTURES / "normal_rss.xml").read_bytes()
        article = (FIXTURES / "wechat_article.html").read_bytes()
        second = article.replace("北化生物圈".encode(), "其他公众号".encode()).replace(
            "本次学术讲座".encode(), "本次创新竞赛".encode()
        ).replace(b"article-one", b"article-two")
        session = FakeSession(
            {
                "https://example.test/feed": FakeResponse(feed, "https://example.test/feed"),
                "https://mp.weixin.qq.com/s/article-one": FakeResponse(
                    article, "https://mp.weixin.qq.com/s/article-one"
                ),
                "https://mp.weixin.qq.com/s/article-two": FakeResponse(
                    second, "https://mp.weixin.qq.com/s/article-two"
                ),
            }
        )
        radar = RadarApp(
            self.config_path,
            self.db_path,
            self.log_path,
            article_delay_seconds=0,
            session=session,
        )
        self.radars.append(radar)
        self.assertTrue(radar.poll_once())
        self.assertEqual(2, len(radar.database.list_articles()))
        self.assertEqual(1, len(radar.database.list_articles(kind="activity")))
        self.assertEqual(1, len(radar.database.list_articles(kind="unverified")))
        self.assertTrue(radar.poll_once())
        self.assertEqual(2, len(radar.database.list_articles()))

    @patch("app.get_feedwe_api_key", return_value="test-secret-key")
    def test_feedwe_sync_alert_filter_and_secret_isolation(self, _key: object) -> None:
        self.write_feedwe_config()
        payload = (FIXTURES / "feedwe_today.json").read_bytes()
        article_url = "https://mp.weixin.qq.com/s/feedwe-target-1"
        session = FakeSession(
            {
                FEEDWE_TODAY_URL: FakeResponse(payload, FEEDWE_TODAY_URL),
                article_url: FakeResponse(
                    (FIXTURES / "wechat_article.html").read_bytes(),
                    article_url,
                ),
            }
        )
        radar = RadarApp(
            self.config_path,
            self.db_path,
            self.log_path,
            article_delay_seconds=0,
            session=session,
        )
        self.radars.append(radar)

        self.assertTrue(radar.poll_once())
        self.assertTrue(radar.poll_once())
        articles = radar.annotate_articles(radar.database.list_articles())
        self.assertEqual(2, len(articles))
        target = next(item for item in articles if item["source_name"] == "北化生物圈")
        control = next(item for item in articles if item["source_name"] == "央视新闻")
        self.assertEqual("活动候选", target["article_kind"])
        self.assertTrue(target["alert_enabled"])
        self.assertFalse(control["alert_enabled"])
        self.assertEqual(1, sum(1 for url, _ in session.calls if url == article_url))
        self.assertEqual(
            {"x-api-key": "test-secret-key"},
            next(headers for url, headers in session.calls if url == FEEDWE_TODAY_URL),
        )
        self.assertIsNone(next(headers for url, headers in session.calls if url == article_url))
        self.assertNotIn("test-secret-key", json.dumps(radar.health(), ensure_ascii=False))
        self.assertNotIn("test-secret-key", self.log_path.read_text(encoding="utf-8"))

    @patch("app.get_feedwe_api_key", return_value="test-secret-key")
    @patch("app.time.sleep", return_value=None)
    def test_feedwe_failure_marks_all_feedwe_sources(self, _sleep: object, _key: object) -> None:
        self.write_feedwe_config()
        radar = RadarApp(
            self.config_path,
            self.db_path,
            self.log_path,
            article_delay_seconds=0,
            session=FakeSession(
                {FEEDWE_TODAY_URL: FakeResponse(b"unauthorized", FEEDWE_TODAY_URL, status=401)}
            ),
        )
        self.radars.append(radar)
        radar.poll_once()
        statuses = radar.source_status()
        self.assertEqual([1, 1], [item["consecutive_failures"] for item in statuses])
        self.assertTrue(all(item["state"] == "同步失败" for item in statuses))

    @patch("app.time.sleep", return_value=None)
    def test_one_source_failure_does_not_block_another(self, _sleep: object) -> None:
        sources = [
            {
                "name": "失败来源",
                "aliases": ["失败来源"],
                "rss_url": "https://example.test/fail",
                "enabled": True,
            },
            {
                "name": "北化生物圈",
                "aliases": ["北化生物圈"],
                "rss_url": "https://example.test/feed",
                "enabled": True,
            },
        ]
        self.write_config(sources)
        session = FakeSession(
            {
                "https://example.test/fail": requests.Timeout("timeout"),
                "https://example.test/feed": FakeResponse(
                    (FIXTURES / "normal_rss.xml").read_bytes(), "https://example.test/feed"
                ),
                "https://mp.weixin.qq.com/s/article-one": FakeResponse(
                    (FIXTURES / "wechat_article.html").read_bytes(),
                    "https://mp.weixin.qq.com/s/article-one",
                ),
                "https://mp.weixin.qq.com/s/article-two": FakeResponse(
                    (FIXTURES / "wechat_article.html").read_bytes(),
                    "https://mp.weixin.qq.com/s/article-two",
                ),
            }
        )
        radar = RadarApp(
            self.config_path,
            self.db_path,
            self.log_path,
            article_delay_seconds=0,
            session=session,
        )
        self.radars.append(radar)
        radar.poll_once()
        statuses = {item["name"]: item for item in radar.database.status()}
        self.assertEqual(1, statuses["失败来源"]["consecutive_failures"])
        self.assertEqual("正常", statuses["北化生物圈"]["state"])
        self.assertGreaterEqual(statuses["北化生物圈"]["article_count"], 1)

    @patch("app.time.sleep", return_value=None)
    def test_http_error_becomes_abnormal_after_three_failures(self, _sleep: object) -> None:
        self.write_config(
            [
                {
                    "name": "北化化工",
                    "aliases": ["北化化工"],
                    "rss_url": "https://example.test/http500",
                    "enabled": True,
                }
            ]
        )
        radar = RadarApp(
            self.config_path,
            self.db_path,
            self.log_path,
            article_delay_seconds=0,
            session=FakeSession(
                {
                    "https://example.test/http500": FakeResponse(
                        b"server error", "https://example.test/http500", status=500
                    )
                }
            ),
        )
        self.radars.append(radar)
        for _ in range(3):
            radar.poll_once()
        status = radar.database.status()[0]
        self.assertEqual(3, status["consecutive_failures"])
        self.assertEqual("来源异常", status["state"])

    def test_local_http_endpoints(self) -> None:
        self.write_config(
            [
                {
                    "name": "北化生物圈",
                    "aliases": ["北化生物圈"],
                    "rss_url": "",
                    "enabled": True,
                }
            ]
        )
        radar = RadarApp(self.config_path, self.db_path, self.log_path, article_delay_seconds=0)
        self.radars.append(radar)
        server = make_server(radar, "127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_address[1]}"
        try:
            with urlopen(base + "/healthz", timeout=3) as response:
                health = json.loads(response.read().decode("utf-8"))
            with urlopen(base + "/api/status", timeout=3) as response:
                status = json.loads(response.read().decode("utf-8"))
            with urlopen(base + "/api/articles", timeout=3) as response:
                articles = json.loads(response.read().decode("utf-8"))
            with urlopen(base + "/api/alerts?after_id=0", timeout=3) as response:
                alerts = json.loads(response.read().decode("utf-8"))
            self.assertEqual("ok", health["status"])
            self.assertEqual("等待配置", status["sources"][0]["state"])
            self.assertEqual([], articles["articles"])
            self.assertEqual({"articles": [], "latest_id": 0}, alerts)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
