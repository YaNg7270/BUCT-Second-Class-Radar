# -*- coding: utf-8 -*-
"""在线备份脚本（指导书 §7.3）。

- 使用 sqlite3 `Connection.backup()`，绝不复制运行中的库文件。
- 留存：7 份每日 + 4 份每周；至少每月做一次恢复演练（--verify）。
- 用法：
    python scripts/backup.py [--db 数据库路径] [--backup-dir 备份目录]
                             [--keep-daily 7] [--keep-weekly 4] [--verify]
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from radar.config import BACKUP_DIR, BEIJING_TZ, DEFAULT_DB_PATH
from radar.db import Database

BACKUP_PREFIX = "radar-"


def _stamp(dt: datetime) -> str:
    return dt.strftime("%Y%m%d-%H%M%S")


def retention_plan(existing: list[Path], keep_daily: int, keep_weekly: int) -> list[Path]:
    """保留最近 keep_daily 份每日 + keep_weekly 份每周（按文件名时间戳）。"""
    files = sorted(existing, reverse=True)
    daily_kept: set[Path] = set()
    for file in files[:keep_daily]:
        daily_kept.add(file)
    weekly_kept: set[Path] = set()
    cutoff = datetime.now(BEIJING_TZ) - timedelta(days=7)
    weekly_candidates = []
    for file in files:
        try:
            stamp = datetime.strptime(file.stem.replace(BACKUP_PREFIX, ""), "%Y%m%d-%H%M%S")
            stamp = stamp.replace(tzinfo=BEIJING_TZ)
        except ValueError:
            continue
        if stamp < cutoff:
            weekly_candidates.append((stamp, file))
    weekly_candidates.sort(reverse=True)
    seen_weeks: set[tuple[int, int]] = set()
    for _stamp_dt, file in weekly_candidates:
        week = (_stamp_dt.isocalendar().year, _stamp_dt.isocalendar().week)
        if week in seen_weeks:
            continue
        seen_weeks.add(week)
        weekly_kept.add(file)
        if len(seen_weeks) >= keep_weekly:
            break
    kept = daily_kept | weekly_kept
    return [file for file in files if file not in kept]


def run_backup(db_path: Path, backup_dir: Path, keep_daily: int, keep_weekly: int, verify: bool) -> Path:
    target = backup_dir / f"{BACKUP_PREFIX}{_stamp(datetime.now(BEIJING_TZ))}.db"
    database = Database(db_path)
    database.backup_to(target)
    if verify:
        with closing(sqlite3.connect(target)) as connection:
            rows = connection.execute("SELECT COUNT(*) FROM articles").fetchone()
            print(f"恢复演练：备份库可打开，articles 行数 = {rows[0]}")
    existing = sorted(backup_dir.glob(f"{BACKUP_PREFIX}*.db"))
    for stale in retention_plan(existing, keep_daily, keep_weekly):
        stale.unlink()
        print(f"已清理过期备份：{stale.name}")
    print(f"备份完成：{target}")
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="雷达数据库在线备份")
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH))
    parser.add_argument("--backup-dir", default=str(BACKUP_DIR))
    parser.add_argument("--keep-daily", type=int, default=7)
    parser.add_argument("--keep-weekly", type=int, default=4)
    parser.add_argument("--verify", action="store_true", help="备份后打开校验")
    args = parser.parse_args(argv)
    try:
        run_backup(
            Path(args.db),
            Path(args.backup_dir),
            args.keep_daily,
            args.keep_weekly,
            args.verify,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"备份失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
