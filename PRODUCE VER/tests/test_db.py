# -*- coding: utf-8 -*-
"""db.py 单元测试：迁移、去重、重启幂等、事件聚合、备份（§5.3、§6.4、§7）。"""

import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from helpers import SRC_DIR  # noqa: F401

from radar.config import MIGRATIONS_DIR
from radar.db import (
    DUP_BODY,
    DUP_EXTERNAL,
    DUP_SAME_EVENT,
    DUP_URL,
    PROCESSING_CLASSIFIED,
    PROCESSING_DISCOVERED,
    PROCESSING_RETRY_WAIT,
    Database,
)
from radar.classify import ClassificationResult

BASE_ARTICLE = {
    "title": "活动报名｜测试",
    "url": "https://mp.weixin.qq.com/s/abc",
    "published_at": "2026-08-04T02:00:00+00:00",
    "summary": "",
    "content_text": "活动报名：测试内容",
    "account_name": "北化生物圈",
    "source_verification": "verified",
    "provider": "feedwe",
    "external_id": "f1",
    "classification": ClassificationResult(article_kind="活动候选"),
}


def article(**overrides) -> dict:
    item = dict(BASE_ARTICLE)
    item.update(overrides)
    return item


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "data" / "radar.db"
        self.backup_dir = self.root / "backups"
        self.migrations_dir = MIGRATIONS_DIR
        self.db = Database(
            self.db_path,
            migrations_dir=self.migrations_dir,
            backup_dir=self.backup_dir,
        )
        self.db.initialize()
        self.db.sync_sources(
            [{"name": "北化生物圈", "enabled": True, "provider": "feedwe"}]
        )
        self.source_id = self.db.source_id("北化生物圈")

    def tearDown(self):
        self.tmp.cleanup()

    def test_migrations_applied(self):
        self.assertEqual(self.db.schema_version(), 8)
        with closing(self.db.connect()) as connection:
            columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(articles)").fetchall()
            }
        for expected in (
            "processing_state",
            "parse_attempts",
            "parse_error",
            "alert_sent_at",
            "classified_at",
            "external_id",
            "matched_rules",
            "event_fingerprint",
            "publish_to_discovery_seconds",
            "next_retry_at",
            "max_parse_attempts",
            "review_required",
            "review_reason",
        ):
            self.assertIn(expected, columns)
        with closing(self.db.connect()) as connection:
            tables = {
                row["name"]
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
        for expected in (
            "collector_runtime",
            "control_requests",
            "alerts",
            "platform_activity_changes",
        ):
            self.assertIn(expected, tables)

    def test_concurrent_initialization_applies_each_migration_once(self):
        concurrent_path = self.root / "concurrent" / "radar.db"
        concurrent_backups = self.root / "concurrent-backups"

        def initialize_database():
            return Database(
                concurrent_path,
                migrations_dir=self.migrations_dir,
                backup_dir=concurrent_backups,
            ).initialize()

        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(lambda _: initialize_database(), range(4)))

        applied_versions = [version for result in results for version in result]
        self.assertEqual(applied_versions, [1, 2, 3, 4, 5, 6, 7, 8])
        self.assertEqual(Database(concurrent_path).schema_version(), 8)

    def test_pragmas_set(self):
        with closing(self.db.connect()) as connection:
            self.assertEqual(
                connection.execute("PRAGMA journal_mode").fetchone()[0], "wal"
            )
            self.assertEqual(
                connection.execute("PRAGMA busy_timeout").fetchone()[0], 5000
            )
            self.assertEqual(
                connection.execute("PRAGMA foreign_keys").fetchone()[0], 1
            )

    def test_migrate_from_v1_schema(self):
        # 构造只有 001 的旧库 → initialize 应补齐 002
        old_path = self.root / "old.db"
        with closing(sqlite3.connect(old_path)) as connection, connection:
            connection.executescript(
                (self.migrations_dir / "001_initial.sql").read_text(encoding="utf-8")
            )
            connection.execute(
                "CREATE TABLE schema_version (version INTEGER NOT NULL, applied_at TEXT NOT NULL)"
            )
            connection.execute(
                "INSERT INTO schema_version(version, applied_at) VALUES (1, '2026-08-04')"
            )
        upgraded = Database(
            old_path,
            migrations_dir=self.migrations_dir,
            backup_dir=self.backup_dir,
        )
        applied = upgraded.initialize()
        self.assertEqual(applied, [2, 3, 4, 5, 6, 7, 8])
        self.assertEqual(upgraded.schema_version(), 8)
        self.assertTrue((self.backup_dir).exists())
        self.assertTrue(any(self.backup_dir.glob("*.db")))

    def test_dedup_by_external_id(self):
        self.assertTrue(self.db.save_article(self.source_id, article())[0])
        ok, reason = self.db.save_article(
            self.source_id, article(url="https://mp.weixin.qq.com/s/other")
        )
        self.assertFalse(ok)
        self.assertEqual(reason, DUP_EXTERNAL)

    def test_dedup_by_normalized_url(self):
        self.assertTrue(self.db.save_article(self.source_id, article())[0])
        ok, reason = self.db.save_article(
            self.source_id, article(external_id="f2")
        )
        self.assertFalse(ok)
        self.assertEqual(reason, DUP_URL)

    def test_dedup_by_content_hash(self):
        self.assertTrue(self.db.save_article(self.source_id, article())[0])
        ok, reason = self.db.save_article(
            self.source_id,
            article(external_id="f2", url="https://mp.weixin.qq.com/s/other"),
        )
        self.assertTrue(ok)
        self.assertEqual(reason, "")
        self.db.update_article_details(
            "https://mp.weixin.qq.com/s/other",
            article(external_id="f2", url="https://mp.weixin.qq.com/s/other"),
            "verified",
        )
        row = next(
            item
            for item in self.db.list_articles(limit=10)
            if item["external_id"] == "f2"
        )
        self.assertEqual(row["duplicate_reason"], DUP_BODY)

    def test_restart_no_duplicates(self):
        self.assertTrue(self.db.save_article(self.source_id, article())[0])
        reopened = Database(
            self.db_path,
            migrations_dir=self.migrations_dir,
            backup_dir=self.backup_dir,
        )
        reopened.initialize()
        ok, _ = reopened.save_article(self.source_id, article())
        self.assertFalse(ok)  # 重启后仍不重复入库（§5.3）

    def test_event_aggregation(self):
        self.db.save_article(
            self.source_id,
            article(
                external_id="f1",
                url="https://mp.weixin.qq.com/s/a",
                content_text="活动报名：化学工程学院内容",
                event_fingerprint="meet-54",
                title="北京化工大学第54届田径运动会化学工程学院参赛招募",
            ),
        )
        self.db.save_article(
            self.source_id,
            article(
                external_id="f2",
                url="https://mp.weixin.qq.com/s/b",
                content_text="活动报名：材料学院内容",
                event_fingerprint="meet-54",
                title="北京化工大学第54届田径运动会材料学院参赛招募",
            ),
        )
        self.assertEqual(self.db.event_count(), 1)
        with closing(self.db.connect()) as connection:
            rows = connection.execute("SELECT * FROM article_events").fetchall()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["duplicate_reason"], DUP_SAME_EVENT)

    def test_processing_state_transitions(self):
        self.db.save_article(self.source_id, article())
        with closing(self.db.connect()) as connection:
            row = connection.execute(
                "SELECT processing_state FROM articles WHERE external_id = 'f1'"
            ).fetchone()
            self.assertEqual(row["processing_state"], PROCESSING_DISCOVERED)
        self.db.mark_fetching("https://mp.weixin.qq.com/s/abc", 1)
        self.db.update_article_details(
            "https://mp.weixin.qq.com/s/abc",
            article(content_text="完整正文内容"),
            "verified",
        )
        with closing(self.db.connect()) as connection:
            row = connection.execute(
                "SELECT processing_state, classified_at FROM articles WHERE external_id = 'f1'"
            ).fetchone()
            self.assertEqual(row["processing_state"], PROCESSING_CLASSIFIED)
            self.assertTrue(row["classified_at"])

    def test_parse_failed_keeps_record(self):
        self.db.save_article(self.source_id, article())
        self.db.mark_fetching("https://mp.weixin.qq.com/s/abc", 1, max_attempts=3)
        self.db.mark_parse_failed(
            "https://mp.weixin.qq.com/s/abc",
            "网络请求失败：ConnectionError https://secret.example/path",
            "2099-01-01T00:00:00+00:00",
        )
        with closing(self.db.connect()) as connection:
            row = connection.execute(
                "SELECT processing_state, parse_attempts, parse_error, next_retry_at "
                "FROM articles WHERE external_id = 'f1'"
            ).fetchone()
            self.assertEqual(row["processing_state"], PROCESSING_RETRY_WAIT)
            self.assertEqual(row["parse_attempts"], 1)
            self.assertIn("ConnectionError", row["parse_error"])
            self.assertNotIn("secret.example", row["parse_error"])
            self.assertEqual(row["next_retry_at"], "2099-01-01T00:00:00+00:00")

    def test_runtime_control_and_alert_are_persistent(self):
        self.db.save_article(self.source_id, article())
        self.db.write_collector_runtime(status="idle", version="test")
        runtime = self.db.collector_runtime(stale_after_seconds=30)
        self.assertEqual(runtime["status"], "idle")
        self.assertFalse(runtime["heartbeat_stale"])

        request_id = self.db.create_control_request("refresh", min_interval_seconds=5)
        self.assertIsNotNone(request_id)
        self.assertIsNone(
            self.db.create_control_request("refresh", min_interval_seconds=5)
        )
        claimed = self.db.claim_control_request()
        self.assertEqual(claimed["id"], request_id)
        self.db.finish_control_request(request_id, success=True, result={"inserted": 1})
        self.assertEqual(self.db.control_request(request_id)["status"], "COMPLETED")

        alert_id, created = self.db.queue_alert(1, payload={"api": "mobile-api-v1"})
        self.assertTrue(created)
        duplicate_id, duplicate_created = self.db.queue_alert(
            1, payload={"api": "mobile-api-v1"}
        )
        self.assertEqual(duplicate_id, alert_id)
        self.assertFalse(duplicate_created)
        self.assertEqual(self.db.alerts_after_id(0)[0]["payload"]["api"], "mobile-api-v1")

    def test_backup_and_restore(self):
        self.db.save_article(self.source_id, article())
        target = self.backup_dir / "test-backup.db"
        self.db.backup_to(target)
        self.assertTrue(target.exists())
        with closing(sqlite3.connect(target)) as connection:
            count = connection.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
        self.assertEqual(count, 1)
        # 恢复演练：打开备份并查询最新记录
        with closing(sqlite3.connect(target)) as connection:
            row = connection.execute(
                "SELECT title FROM articles ORDER BY id DESC LIMIT 1"
            ).fetchone()
        self.assertEqual(row[0], "活动报名｜测试")

    def test_publish_to_discovery_seconds(self):
        self.db.save_article(self.source_id, article())
        with closing(self.db.connect()) as connection:
            row = connection.execute(
                "SELECT publish_to_discovery_seconds FROM articles WHERE external_id = 'f1'"
            ).fetchone()
        self.assertIsNotNone(row["publish_to_discovery_seconds"])
        self.assertGreaterEqual(row["publish_to_discovery_seconds"], 0)


if __name__ == "__main__":
    unittest.main()
