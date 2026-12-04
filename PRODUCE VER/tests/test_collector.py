# -*- coding: utf-8 -*-
"""collector.py 集成测试：fake 会话注入，覆盖 §5.1 状态机、§3.4 允许列表、
§5.2 401/单篇隔离、重启去重、提醒置位。"""

import json
import logging
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from helpers import (
    FIXTURES,
    SRC_DIR,  # noqa: F401
    FakeSession,
    feed_item,
    make_config,
    today_payload,
    wechat_html,
)

from radar import RadarError
from radar.collector import Collector, InstanceLock, main
from radar.db import (
    PROCESSING_CLASSIFIED,
    PROCESSING_PARSE_FAILED,
    PROCESSING_RETRY_WAIT,
)
from radar.feedwe import FeedWeClient

TODAY = "feedwe.cloud/api/v1/articles/today"


def silent_logger() -> logging.Logger:
    logger = logging.getLogger("radar.test-collector")
    logger.setLevel(logging.CRITICAL)
    logger.propagate = False
    return logger


def article_html(title: str, body: str, account: str = "北化生物圈") -> str:
    return f"""<!doctype html><html><head>
<meta property="og:title" content="{title}">
<meta property="og:description" content="摘要">
</head><body><div id="js_name">{account}</div>
<div id="js_content"><p>{body}</p></div></body></html>"""


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config_path = make_config(self.root, history_backfill_size=0)
        self.session = FakeSession()
        self.logger = silent_logger()

    def tearDown(self):
        self.tmp.cleanup()

    def _collector(self, session=None) -> Collector:
        client = FeedWeClient(
            "test-secret-key",
            session=session or self.session,
        )
        return Collector(
            config_path=self.config_path,
            db_path=self.root / "data" / "radar.db",
            api_key="test-secret-key",
            client=client,
            article_delay_seconds=0,
            logger_=self.logger,
        )

    def _payload(self):
        return today_payload(
            [
                feed_item(
                    "活动报名｜宿舍学长招募",
                    "https://mp.weixin.qq.com/s/target1",
                    "北化生物圈",
                    "f1",
                ),
                feed_item(
                    "志愿者招募｜田径运动会参赛招募",
                    "https://mp.weixin.qq.com/s/target2",
                    "北化化工",
                    "f2",
                ),
                feed_item(
                    "央视新闻快讯",
                    "https://mp.weixin.qq.com/s/control",
                    "央视新闻",
                    "f3",
                ),
                feed_item(
                    "未知账号文章",
                    "https://mp.weixin.qq.com/s/unknown",
                    "某未知公众号",
                    "f4",
                ),
            ]
        )

    def _route_ok(self, session: FakeSession) -> None:
        session.route(TODAY, self._payload())
        session.route("mp.weixin.qq.com/s/target1", wechat_html("活动报名｜宿舍学长招募"))
        session.route("mp.weixin.qq.com/s/target2", wechat_html("志愿者招募｜田径运动会参赛招募", "北化化工"))

    def test_poll_inserts_targets_filters_unknown(self):
        self._route_ok(self.session)
        collector = self._collector()
        self.assertTrue(collector.poll_once())
        rows = collector.database.list_articles(limit=20)
        by_url = {row["url"]: row for row in rows}
        self.assertIn("https://mp.weixin.qq.com/s/target1", by_url)
        self.assertIn("https://mp.weixin.qq.com/s/target2", by_url)
        self.assertNotIn("https://mp.weixin.qq.com/s/unknown", by_url)

    def test_disabled_control_account_is_not_ingested(self):
        self._route_ok(self.session)
        collector = self._collector()
        collector.poll_once()
        rows = collector.database.list_articles(limit=20)
        control = [r for r in rows if "control" in r["url"]]
        self.assertEqual(control, [])

    def test_target_classified_and_alerted(self):
        self._route_ok(self.session)
        collector = self._collector()
        collector.poll_once()
        rows = collector.database.list_articles(limit=20)
        target = next(r for r in rows if "target1" in r["url"])
        self.assertEqual(target["processing_state"], PROCESSING_CLASSIFIED)
        alerts = collector.database.alerts_after_id(0)
        self.assertTrue(any(alert["article_id"] == target["id"] for alert in alerts))
        self.assertFalse(any("control" in row["url"] for row in rows))

    def test_enforce_mode_waits_for_ai_before_alerting(self):
        self._route_ok(self.session)
        collector = self._collector()
        collector.ai_settings = {"mode": "enforce", "model": "deepseek-v4-flash"}
        self.assertTrue(collector.poll_once())
        self.assertEqual(collector.database.alerts_after_id(0), [])
        with closing(collector.database.connect()) as connection:
            queued = connection.execute(
                "SELECT COUNT(*) FROM ai_reviews WHERE mode = 'enforce'"
            ).fetchone()[0]
        self.assertGreaterEqual(queued, 1)

    def test_enforce_mode_enqueues_all_four_rule_categories(self):
        session = FakeSession()
        items = [
            ("志愿者招募开始", "欢迎同学报名参加", "all-activity"),
            ("学术讲座", "具体安排请关注后续消息", "all-review"),
            ("喜报｜竞赛获奖名单", "比赛已经圆满结束", "all-news"),
            ("学院师资介绍", "学院教师队伍介绍", "all-normal"),
        ]
        session.route(
            TODAY,
            today_payload(
                [
                    feed_item(title, f"https://mp.weixin.qq.com/s/{external_id}", "北化生物圈", external_id)
                    for title, _body, external_id in items
                ]
            ),
        )
        for title, body, external_id in items:
            session.route(
                f"mp.weixin.qq.com/s/{external_id}",
                article_html(title, body).encode("utf-8"),
            )
        collector = self._collector(session)
        collector.ai_settings = {"mode": "enforce", "model": "deepseek-v4-flash"}
        self.assertTrue(collector.poll_once())
        with closing(collector.database.connect()) as connection:
            snapshots = [
                row[0]
                for row in connection.execute(
                    "SELECT rule_snapshot FROM ai_reviews ORDER BY id"
                ).fetchall()
            ]
        self.assertEqual(len(snapshots), 4)
        self.assertEqual(
            {json.loads(item)["article_kind"] for item in snapshots},
            {"活动候选", "待复核", "新闻/结果", "普通文章"},
        )

    def test_decoded_body_qr_is_used_by_rule_refinement(self):
        session = FakeSession()
        url = "https://mp.weixin.qq.com/s/body-qr"
        session.route(
            TODAY,
            today_payload([feed_item("学院近期安排", url, "北化生物圈", "body-qr")]),
        )
        session.route(
            "mp.weixin.qq.com/s/body-qr",
            article_html(
                "学院近期安排",
                '请扫描二维码查看活动安排<img data-src="https://mmbiz.qpic.cn/test/qr">',
            ).encode("utf-8"),
        )
        collector = self._collector(session)
        collector.media_processor.process_article_images = lambda *args, **kwargs: "decoded"
        self.assertTrue(collector.poll_once())
        row = collector.database.list_articles(limit=1)[0]
        self.assertEqual(row["article_kind"], "活动候选")
        self.assertEqual(row["screening_layer"], "B")

    def test_source_conflict_does_not_enter_ai(self):
        session = FakeSession()
        session.route(
            TODAY,
            today_payload(
                [
                    feed_item(
                        "志愿者招募开始",
                        "https://mp.weixin.qq.com/s/source-conflict",
                        "北化生物圈",
                        "source-conflict",
                    )
                ]
            ),
        )
        session.route(
            "mp.weixin.qq.com/s/source-conflict",
            article_html("志愿者招募开始", "欢迎同学报名参加", "其他公众号").encode("utf-8"),
        )
        collector = self._collector(session)
        collector.ai_settings = {"mode": "enforce", "model": "deepseek-v4-flash"}
        self.assertTrue(collector.poll_once())
        row = collector.database.list_articles(limit=1)[0]
        self.assertEqual(row["source_verification"], "conflict")
        with closing(collector.database.connect()) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM ai_reviews").fetchone()[0], 0)

    def test_second_poll_no_duplicates(self):
        self._route_ok(self.session)
        collector = self._collector()
        self.assertTrue(collector.poll_once())
        count_after_first = len(collector.database.list_articles(limit=50))
        self.assertTrue(collector.poll_once())
        count_after_second = len(collector.database.list_articles(limit=50))
        self.assertEqual(count_after_second, count_after_first)  # 重复轮询不重复入库

    def test_restart_collector_no_duplicates(self):
        self._route_ok(self.session)
        collector = self._collector()
        self.assertTrue(collector.poll_once())
        count_after_first = len(collector.database.list_articles(limit=50))
        collector2 = self._collector()
        self.assertTrue(collector2.poll_once())
        self.assertEqual(
            len(collector2.database.list_articles(limit=50)), count_after_first
        )

    def test_body_failure_keeps_record_and_alert(self):
        self.session.route(TODAY, self._payload())
        self.session.route(
            "mp.weixin.qq.com/s/target1",
            b"<html>broken</html>",
            fail_first=3,
            fail_mode="raise",
        )
        self.session.route(
            "mp.weixin.qq.com/s/target2",
            b"<html>broken</html>",
            fail_first=3,
            fail_mode="raise",
        )
        collector = self._collector()
        collector.body_parse_retries = 2
        collector.poll_once()
        rows = collector.database.list_articles(limit=20)
        for row in rows:
            if "target" in row["url"]:
                # §5.1：正文失败保留发现记录，不撤回、不阻塞其他文章
                self.assertEqual(row["processing_state"], PROCESSING_RETRY_WAIT)
                self.assertEqual(row["parse_attempts"], 1)
                self.assertTrue(row["next_retry_at"])
                alerts = collector.database.alerts_after_id(0)
                self.assertTrue(
                    any(alert["article_id"] == row["id"] for alert in alerts)
                )

    def test_401_marks_failure_no_retry(self):
        self.session.route(TODAY, None, fail_first=999, fail_mode="401")
        collector = self._collector()
        collector.poll_once()
        self.assertEqual(collector.feedwe_consecutive_failures, 1)
        self.assertEqual(collector.last_feedwe_error_class, "FeedWeAuthError")
        states = collector.database.source_states()
        failed = [s for s in states if s["consecutive_failures"] > 0]
        self.assertEqual(len(failed), 3)  # 三个 feedwe 来源都标记失败
        self.assertEqual(len(self.session.calls), 1)  # 401 不重试
        collector.poll_once()
        self.assertEqual(collector.feedwe_consecutive_failures, 1)
        self.assertEqual(len(self.session.calls), 1)  # 冷却期不重复请求或累计失败

    def test_missing_feedwe_key_keeps_collector_alive_without_network(self):
        collector = Collector(
            config_path=self.config_path,
            db_path=self.root / "data" / "radar.db",
            api_key="",
            article_delay_seconds=0,
            logger_=self.logger,
        )
        self.assertTrue(collector.poll_once())
        self.assertEqual(collector.feedwe_consecutive_failures, 0)
        self.assertEqual(collector.last_feedwe_error_class, "")
        self.assertEqual(self.session.calls, [])
        self.assertTrue(
            all(
                state["consecutive_failures"] == 0
                for state in collector.database.source_states()
            )
        )

    def test_one_bad_article_does_not_block_others(self):
        self.session.route(TODAY, self._payload())
        # target1 的正文 URL 未注册 → AssertionError 被单篇隔离捕获
        self.session.route(
            "mp.weixin.qq.com/s/target2", wechat_html("志愿者招募｜田径运动会参赛招募", "北化化工")
        )
        collector = self._collector()
        collector.poll_once()
        rows = collector.database.list_articles(limit=20)
        self.assertEqual(len(rows), 2)  # 目标 2；停用控制源和未知账号均被过滤
        good = next(r for r in rows if "target2" in r["url"])
        self.assertEqual(good["processing_state"], PROCESSING_CLASSIFIED)
        bad = next(r for r in rows if "target1" in r["url"])
        self.assertEqual(bad["processing_state"], PROCESSING_RETRY_WAIT)

    def test_body_failure_recovers_on_later_cycle_without_duplicate_alert(self):
        self.session.route(TODAY, self._payload())
        self.session.route(
            "mp.weixin.qq.com/s/target1",
            wechat_html("活动报名｜宿舍学长招募"),
            fail_first=1,
            fail_mode="raise",
        )
        self.session.route(
            "mp.weixin.qq.com/s/target2", wechat_html("志愿者招募｜田径运动会", "北化化工")
        )
        collector = self._collector()
        collector.poll_once()
        first = next(
            row
            for row in collector.database.list_articles(limit=20)
            if "target1" in row["url"]
        )
        self.assertEqual(first["processing_state"], PROCESSING_RETRY_WAIT)
        with closing(collector.database.connect()) as connection, connection:
            connection.execute(
                "UPDATE articles SET next_retry_at = '2000-01-01T00:00:00+00:00' WHERE id = ?",
                (first["id"],),
            )
        collector.poll_once()
        recovered = next(
            row
            for row in collector.database.list_articles(limit=20)
            if row["id"] == first["id"]
        )
        self.assertEqual(recovered["processing_state"], PROCESSING_CLASSIFIED)
        self.assertEqual(recovered["parse_attempts"], 2)
        discovery_alerts = [
            alert
            for alert in collector.database.alerts_after_id(0)
            if alert["article_id"] == first["id"]
            and alert["event_type"] == "discovery"
        ]
        self.assertEqual(len(discovery_alerts), 1)

    def test_manually_imports_public_link_without_feedwe_and_deduplicates(self):
        config = json.loads(self.config_path.read_text(encoding="utf-8"))
        config["feedwe"]["enabled"] = False
        self.config_path.write_text(json.dumps(config), encoding="utf-8")
        url = "https://mp.weixin.qq.com/s/manual"
        self.session.route(
            url,
            wechat_html("活动回顾", "北化化工").replace(
                "<head>",
                '<head><meta property="article:published_time" content="2026-08-04T10:00:00+08:00">',
            ),
        )
        db_path = self.root / "data" / "radar.db"
        log_path = self.root / "collector.log"
        args = ["--config", str(self.config_path), "--db", str(db_path), "--log", str(log_path)]
        with (
            patch("radar.collector.build_http_session", return_value=self.session),
            patch("radar.collector.build_logger", return_value=self.logger),
            patch("radar.collector.logger", self.logger),
            patch.dict("os.environ", {"FEEDWE_API_KEY": "", "RADAR_AI_MODE": "enforce"}),
        ):
            self.assertEqual(main([*args, "--import-url", url + "?scene=1"]), 0)
            self.assertEqual(main([*args, "--import-url", url + "#detail"]), 0)
        self.assertEqual(self.session.calls, [url, url])
        with closing(self._collector().database.connect()) as connection:
            rows = connection.execute("SELECT * FROM articles").fetchall()
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual(row["provider"], "wechat_manual")
            self.assertEqual(row["account_name"], "北化化工")
            self.assertEqual(row["source_verification"], "verified")
            self.assertEqual(row["processing_state"], PROCESSING_CLASSIFIED)
            self.assertEqual(row["published_at"], "2026-08-04T02:00:00+00:00")
            self.assertEqual(row["parse_attempts"], 1)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM ai_reviews").fetchone()[0], 1)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM alerts").fetchone()[0], 0)

    def test_manual_import_refuses_unconfirmed_or_disabled_accounts(self):
        collector = self._collector()
        url = "https://mp.weixin.qq.com/s/manual"
        for account in ("", "央视新闻", "其他公众号"):
            with self.subTest(account=account):
                self.session.route(url, wechat_html("活动报名", account))
                with self.assertRaisesRegex(RadarError, "启用的目标公众号"):
                    collector.import_wechat_url(url)
        self.assertEqual(collector.database.list_articles(), [])

    def test_manual_import_requires_same_collector_lock(self):
        data_dir = self.root / "data"
        lock = InstanceLock(data_dir / "collector.lock")
        self.assertTrue(lock.acquire())
        try:
            with (
                patch("radar.collector.Collector") as factory,
                patch("radar.collector.build_logger", return_value=self.logger),
                patch("radar.collector.logger", self.logger),
            ):
                result = main([
                    "--db", str(data_dir / "radar.db"),
                    "--log", str(self.root / "collector.log"),
                    "--import-url", "https://mp.weixin.qq.com/s/manual",
                ])
            self.assertEqual(result, 1)
            factory.assert_not_called()
        finally:
            lock.release()

    def test_http_success_without_body_is_retriable_and_manual_import_recovers(self):
        url = "https://mp.weixin.qq.com/s/target1"
        self.session.route(TODAY, today_payload([self._payload()["articles"][0]]))
        self.session.route(url, (FIXTURES / "wechat_unavailable.html").read_bytes())
        collector = self._collector()
        collector.ai_settings["mode"] = "enforce"
        collector.poll_once()
        original = collector.database.article_by_url(url)
        self.assertEqual(original["processing_state"], PROCESSING_RETRY_WAIT)
        with closing(collector.database.connect()) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM ai_reviews").fetchone()[0], 0)
        self.session.route(url, wechat_html("活动报名"))
        self.assertEqual(collector.import_wechat_url(url), "recovered")
        recovered = collector.database.article_by_url(url)
        self.assertEqual(recovered["id"], original["id"])
        self.assertEqual(recovered["provider"], "feedwe")
        self.assertEqual(recovered["external_id"], "f1")
        self.assertEqual(recovered["processing_state"], PROCESSING_CLASSIFIED)
        with closing(collector.database.connect()) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM ai_reviews").fetchone()[0], 1)

    def test_health_fields(self):
        self._route_ok(self.session)
        collector = self._collector()
        collector.poll_once()
        health = collector.health()
        for key in (
            "status",
            "database",
            "schema_version",
            "collector_last_started_at",
            "feedwe_consecutive_failures",
            "last_target_discovery_at",
            "awaiting_parse",
            "classified",
        ):
            self.assertIn(key, health)
        self.assertEqual(health["classified"], 2)

    def test_instance_lock_reclaims_dead_pid_and_preserves_live_owner(self):
        lock_path = self.root / "collector.lock"
        lock_path.write_text('{"pid": 99999999, "identity": "dead"}', encoding="utf-8")
        lock = InstanceLock(lock_path)
        self.assertTrue(lock.acquire())
        self.assertTrue(lock_path.exists())
        lock.release()
        self.assertFalse(lock_path.exists())

        live_owner = InstanceLock(lock_path)
        competing = InstanceLock(lock_path)
        self.assertTrue(live_owner.acquire())
        self.assertFalse(competing.acquire())
        competing.release()
        self.assertTrue(lock_path.exists())
        live_owner.release()


if __name__ == "__main__":
    unittest.main()
