# -*- coding: utf-8 -*-
"""scripts/backup.py 测试：备份创建、恢复校验、留存策略（§7.3）。"""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from helpers import SRC_DIR  # noqa: F401

from radar.db import Database
from radar.classify import ClassificationResult
from scripts.backup import BACKUP_PREFIX, retention_plan, run_backup


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "radar.db"
        self.backup_dir = self.root / "backups"
        self.db = Database(self.db_path)
        self.db.initialize()
        self.db.sync_sources(
            [{"name": "北化生物圈", "enabled": True, "provider": "feedwe"}]
        )
        self.source_id = self.db.source_id("北化生物圈")
        self.db.save_article(
            self.source_id,
            {
                "title": "活动报名｜测试",
                "url": "https://mp.weixin.qq.com/s/abc",
                "published_at": "2026-08-04T02:00:00+00:00",
                "content_text": "内容",
                "account_name": "北化生物圈",
                "source_verification": "verified",
                "provider": "feedwe",
                "external_id": "f1",
                "classification": ClassificationResult(article_kind="活动候选"),
            },
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_backup_created_and_verified(self):
        target = run_backup(self.db_path, self.backup_dir, 7, 4, verify=False)
        self.assertTrue(target.exists())
        self.assertTrue(target.name.startswith(BACKUP_PREFIX))
        with closing(sqlite3.connect(target)) as connection:
            count = connection.execute("SELECT COUNT(*) FROM articles").fetchone()[0]
        self.assertEqual(count, 1)

    def test_verify_flag_reopens_backup(self):
        run_backup(self.db_path, self.backup_dir, 7, 4, verify=True)  # 不抛错即通过

    def test_retention_keeps_recent_deletes_old(self):
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        now = datetime.now()
        for days_ago in (1, 2, 3, 10, 20):
            stamp = (now - timedelta(days=days_ago)).strftime("%Y%m%d-%H%M%S")
            (self.backup_dir / f"{BACKUP_PREFIX}{stamp}.db").write_bytes(b"x")
        files = sorted(self.backup_dir.glob(f"{BACKUP_PREFIX}*.db"))
        stale = retention_plan(files, keep_daily=3, keep_weekly=1)
        stale_names = [f.name for f in stale]
        # 3 份最新保留；1 份每周（10 天前那批中选一）
        self.assertEqual(len(files) - len(stale), 4)
        self.assertNotIn(files[-1].name, stale_names)  # 最新的永不删

    def test_backup_works_with_wal(self):
        run_backup(self.db_path, self.backup_dir, 7, 4, verify=False)


if __name__ == "__main__":
    unittest.main()
