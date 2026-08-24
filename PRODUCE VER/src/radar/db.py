# -*- coding: utf-8 -*-
"""SQLite 访问层（指导书 §7）。

- WAL / busy_timeout=5000 / foreign_keys=ON；数据库只放本机磁盘。
- 版本化迁移（migrations/*.sql），迁移前自动在线备份，记录 schema_version。
- 文章级去重：主唯一键 (provider, external_id)，次唯一键 normalized_url，
  辅助 (source_id, content_hash)；检查-插入在同一事务内完成（§5.3）。
- 事件级聚合（§6.4）：events / article_events，仅展示，不删文章。
- 数据库统一存 UTC ISO；展示层转北京时间。
"""

from __future__ import annotations

import json
import hashlib
import hmac
import logging
import os
import re
import secrets
import sqlite3
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import RadarError
from .config import (
    BACKUP_DIR,
    DEFAULT_DB_PATH,
    MIGRATIONS_DIR,
    beijing_display,
    now_iso_utc,
)

logger = logging.getLogger("radar.db")

SCHEMA_VERSION_TABLE = """
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER NOT NULL,
    applied_at TEXT NOT NULL
);
"""

PROCESSING_DISCOVERED = "DISCOVERED"
PROCESSING_FETCHING = "FETCHING"
PROCESSING_CLASSIFIED = "CLASSIFIED"
PROCESSING_PARSE_FAILED = "PARSE_FAILED"
PROCESSING_RETRY_WAIT = "RETRY_WAIT"

CONTROL_PENDING = "PENDING"
CONTROL_RUNNING = "RUNNING"
CONTROL_COMPLETED = "COMPLETED"
CONTROL_FAILED = "FAILED"

ALERT_QUEUED = "QUEUED"
ALERT_PROVIDER_ACCEPTED = "PROVIDER_ACCEPTED"
ALERT_DEVICE_RECEIVED = "DEVICE_RECEIVED"
ALERT_OPENED = "OPENED"
ALERT_RETRY_WAIT = "RETRY_WAIT"
ALERT_FAILED = "FAILED"
ALERT_CANCELLED = "CANCELLED"

AI_DISABLED = "disabled"
AI_PENDING = "pending"
AI_RUNNING = "running"
AI_SUCCEEDED = "succeeded"
AI_RETRY_WAIT = "retry_wait"
AI_FAILED = "failed"

DUP_URL = "URL 重复"
DUP_EXTERNAL = "同源重复"
DUP_BODY = "同正文转载"
DUP_SAME_EVENT = "疑似同一事件"


def _has_current_hard_rule_evidence(
    snapshot: dict[str, Any], *, reference: datetime
) -> bool:
    """Return whether frozen deterministic fields prove a current/future activity."""
    for key in ("registration_start_at", "activity_time_at", "deadline_at"):
        raw = str(snapshot.get(key, "")).strip()
        if not raw:
            continue
        try:
            value = datetime.fromisoformat(raw)
        except ValueError:
            continue
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        if value >= reference:
            return True
    return False


def _ai_enforce_outcome(
    result: dict[str, Any],
    snapshot: dict[str, Any],
    *,
    reference: datetime,
) -> tuple[str, str, str, bool, str]:
    """Resolve the final kind/layer/relevance/manual-review outcome."""
    if result.get("accepted"):
        return (
            "活动候选",
            str(snapshot.get("screening_layer") or "C"),
            "高",
            False,
            "",
        )
    if result.get("confident_negative"):
        rule_kind = str(snapshot.get("article_kind", "普通文章"))
        hard_conflict = (
            result.get("confidence") == "medium"
            and rule_kind in {"活动候选", "待复核"}
            and _has_current_hard_rule_evidence(snapshot, reference=reference)
        )
        if not hard_conflict:
            kind = "新闻/结果" if result.get("decision") == "result_news" else "普通文章"
            return kind, "D", "低", False, ""
        return "待复核", "D", "无法判断", True, "rule_ai_conflict"
    return "待复核", "D", "无法判断", True, "ai_uncertain"


@contextmanager
def _migration_lock(lock_path: Path):
    """Serialize schema migrations across Gunicorn workers and processes."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as lock_file:
        lock_file.seek(0, os.SEEK_END)
        if lock_file.tell() == 0:
            lock_file.write(b"0")
            lock_file.flush()
        lock_file.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


class Database:
    def __init__(
        self,
        path: Path = DEFAULT_DB_PATH,
        *,
        migrations_dir: Path = MIGRATIONS_DIR,
        backup_dir: Path | None = None,
    ) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.migrations_dir = Path(migrations_dir)
        self.backup_dir = Path(
            backup_dir
            if backup_dir is not None
            else (BACKUP_DIR if self.path == Path(DEFAULT_DB_PATH) else self.path.parent / "backups")
        )

    # ---- 连接与初始化 ----

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    def initialize(self) -> list[int]:
        """执行所有未应用的迁移（每次迁移前自动在线备份）。返回应用版本。"""
        with _migration_lock(self.path.with_suffix(self.path.suffix + ".migrate.lock")):
            with closing(self.connect()) as connection:
                connection.execute("PRAGMA journal_mode = WAL")
                connection.execute(SCHEMA_VERSION_TABLE)
                current = self._schema_version(connection)
                applied: list[int] = []
                for sql_path in sorted(self.migrations_dir.glob("*.sql")):
                    version = int(sql_path.name.split("_", 1)[0])
                    if version <= current:
                        continue
                    backup_target = (
                        self.backup_dir
                        / f"pre-migration-v{version}-{now_iso_utc().replace(':', '').replace('+', 'Z')}.db"
                    )
                    self._backup_connection(connection, backup_target)
                    with connection:
                        connection.executescript(sql_path.read_text(encoding="utf-8"))
                        connection.execute(
                            "INSERT INTO schema_version(version, applied_at) VALUES (?, ?)",
                            (version, now_iso_utc()),
                        )
                    current = version
                    applied.append(version)
                    logger.info("已应用数据库迁移 %s", sql_path.name)
        return applied

    def _schema_version(self, connection: sqlite3.Connection) -> int:
        row = connection.execute(
            "SELECT COALESCE(MAX(version), 0) FROM schema_version"
        ).fetchone()
        return int(row[0]) if row else 0

    def schema_version(self) -> int:
        with closing(self.connect()) as connection:
            return self._schema_version(connection)

    # ---- 备份 ----

    def backup_to(self, target_path: Path) -> Path:
        """§7.3 在线备份：sqlite3 backup API，绝不复制运行中的库文件。"""
        target_path = Path(target_path)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as source:
            self._backup_connection(source, target_path)
        logger.info("数据库已备份到 %s", target_path)
        return target_path

    def _backup_connection(
        self, source: sqlite3.Connection, target_path: Path
    ) -> None:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(
            sqlite3.connect(target_path)
        ) as target, target:
            source.backup(target)
        target_path.chmod(0o600)

    # ---- 来源 ----

    def sync_sources(self, sources: list[dict[str, Any]]) -> None:
        with closing(self.connect()) as connection, connection:
            for source in sources:
                connection.execute(
                    """
                    INSERT INTO sources(name, enabled, provider)
                    VALUES (?, ?, ?)
                    ON CONFLICT(name) DO UPDATE SET
                        enabled = excluded.enabled,
                        provider = excluded.provider
                    """,
                    (
                        source["name"],
                        int(bool(source.get("enabled", True))),
                        source.get("provider", "feedwe"),
                    ),
                )

    def source_id(self, name: str) -> int:
        with closing(self.connect()) as connection:
            row = connection.execute(
                "SELECT id FROM sources WHERE name = ?", (name,)
            ).fetchone()
        if not row:
            raise RadarError(f"数据库中找不到来源：{name}")
        return int(row["id"])

    def mark_source_check(self, name: str) -> None:
        with closing(self.connect()) as connection, connection:
            connection.execute(
                "UPDATE sources SET last_check_at = ? WHERE name = ?",
                (now_iso_utc(), name),
            )

    def mark_source_success(self, name: str) -> None:
        timestamp = now_iso_utc()
        with closing(self.connect()) as connection, connection:
            connection.execute(
                """
                UPDATE sources
                SET last_check_at = ?, last_success_at = ?,
                    consecutive_failures = 0, last_error = ''
                WHERE name = ?
                """,
                (timestamp, timestamp, name),
            )

    def mark_source_failure(self, name: str, error: str) -> None:
        # §8.2 日志红线：不写 Cookie/密钥/完整响应正文/个人账号信息
        safe_error = re.sub(r"https?://\S+", "[URL]", str(error))[:300]
        with closing(self.connect()) as connection, connection:
            connection.execute(
                """
                UPDATE sources
                SET last_check_at = ?, consecutive_failures = consecutive_failures + 1,
                    last_error = ?
                WHERE name = ?
                """,
                (now_iso_utc(), safe_error, name),
            )

    def mark_source_waiting(self, name: str, reason: str) -> None:
        """Record a non-failure configuration wait without inflating outage counts."""
        safe_reason = re.sub(r"https?://\S+", "[URL]", str(reason))[:300]
        with closing(self.connect()) as connection, connection:
            connection.execute(
                """
                UPDATE sources SET last_check_at = ?, consecutive_failures = 0,
                    last_error = ? WHERE name = ?
                """,
                (now_iso_utc(), safe_reason, name),
            )

    def source_states(self) -> list[dict[str, Any]]:
        with closing(self.connect()) as connection, connection:
            rows = connection.execute(
                """
                SELECT s.*, COUNT(a.id) AS article_count
                FROM sources s LEFT JOIN articles a ON a.source_id = s.id
                GROUP BY s.id ORDER BY s.id
                """
            ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            if not item["enabled"]:
                item["state"] = "已停用"
            elif item["consecutive_failures"] >= 3:
                item["state"] = "来源异常"
            elif item["consecutive_failures"] > 0:
                item["state"] = "同步失败"
            elif item["last_success_at"]:
                item["state"] = "正常"
            else:
                item["state"] = "等待首次同步"
            result.append(item)
        return result

    # ---- 文章保存（检查-插入事务，§5.3）----

    def _publish_to_discovery_seconds(self, published_at: str, discovered_at: str) -> int | None:
        try:
            from datetime import datetime

            published = datetime.fromisoformat(published_at)
            discovered = datetime.fromisoformat(discovered_at)
            return max(0, int((discovered - published).total_seconds()))
        except (ValueError, TypeError):
            return None

    def save_article(
        self, source_id: int, article: dict[str, Any]
    ) -> tuple[bool, str]:
        """检查-插入去重入库；返回 (是否新插入, 重复原因)。"""
        normalized_url = article.get("normalized_url") or article["url"]
        external_id = article.get("external_id", "")
        provider = article.get("provider", "feedwe")
        body_hash = content_hash_value(article.get("content_text", ""))
        timestamp = now_iso_utc()
        discovered_at = article.get("discovered_at") or timestamp
        with closing(self.connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            duplicate: sqlite3.Row | None = None
            reason = ""
            if provider and external_id:
                duplicate = connection.execute(
                    "SELECT id FROM articles WHERE provider = ? AND external_id = ?",
                    (provider, external_id),
                ).fetchone()
                if duplicate:
                    reason = DUP_EXTERNAL
            if not duplicate:
                duplicate = connection.execute(
                    "SELECT id FROM articles WHERE normalized_url = ?",
                    (normalized_url,),
                ).fetchone()
                if duplicate:
                    reason = DUP_URL
            if duplicate:
                connection.commit()
                return False, reason
            classification = article.get("classification")
            connection.execute(
                """
                INSERT INTO articles(
                    source_id, provider, external_id, title, url, normalized_url,
                    published_at, discovered_at, first_seen_at, summary, content_text,
                    content_hash, account_name, source_verification,
                    article_kind, second_class_relevance, urgency, dimensions,
                    activity_time, deadline, location, signup_url,
                    matched_rules, matched_terms, classification_reason,
                    classification_confidence, rule_version, event_fingerprint,
                    duplicate_reason, publish_to_discovery_seconds,
                    screening_layer, registration_start_raw, registration_start_at,
                    registration_start_resolution, activity_time_at,
                    activity_time_resolution, deadline_at, deadline_resolution,
                    field_evidence, parse_error_category, revision, summary_origin,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                          ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                          ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source_id,
                    provider,
                    external_id,
                    article["title"],
                    article["url"],
                    normalized_url,
                    article.get("published_at", ""),
                    discovered_at,
                    discovered_at,
                    article.get("summary", ""),
                    article.get("content_text", ""),
                    body_hash,
                    article.get("account_name", ""),
                    article.get("source_verification", "unverified"),
                    _audit(classification, "article_kind", ""),
                    _audit(classification, "second_class_relevance", ""),
                    _audit(classification, "urgency", ""),
                    json.dumps(_audit(classification, "dimensions", []), ensure_ascii=False),
                    _field(article, "activity_time"),
                    _field(article, "deadline"),
                    _field(article, "location"),
                    _field(article, "signup_url"),
                    json.dumps(_audit(classification, "matched_rules", []), ensure_ascii=False),
                    json.dumps(_audit(classification, "matched_terms", []), ensure_ascii=False),
                    _audit(classification, "classification_reason", ""),
                    _audit(classification, "classification_confidence", ""),
                    _audit(classification, "rule_version", ""),
                    article.get("event_fingerprint", ""),
                    article.get("duplicate_reason", ""),
                    self._publish_to_discovery_seconds(
                        article.get("published_at", ""), discovered_at
                    ),
                    _audit(classification, "screening_layer", "D"),
                    _field(article, "registration_start_raw"),
                    _field(article, "registration_start_at"),
                    _field(article, "registration_start_resolution", "unknown"),
                    _field(article, "activity_time_at"),
                    _field(article, "activity_time_resolution", "unknown"),
                    _field(article, "deadline_at"),
                    _field(article, "deadline_resolution", "unknown"),
                    json.dumps(
                        _field(article, "field_evidence", {}), ensure_ascii=False
                    ),
                    article.get("parse_error_category", ""),
                    1,
                    article.get("summary_origin", "deterministic"),
                    timestamp,
                    timestamp,
                ),
            )
            article_id = int(connection.execute("SELECT last_insert_rowid()").fetchone()[0])
            fingerprint = article.get("event_fingerprint", "")
            if fingerprint:
                self._link_event_connection(
                    connection, article_id, fingerprint, article["title"]
                )
            connection.commit()
        return True, ""

    # ---- 详情更新与状态机（§5.1）----

    def update_article_details(
        self, normalized_url: str, article: dict[str, Any], verification: str
    ) -> None:
        classification = article.get("classification")
        body_hash = content_hash_value(article.get("content_text", ""))
        timestamp = now_iso_utc()
        with closing(self.connect()) as connection, connection:
            row = connection.execute(
                "SELECT id, source_id, discovered_at FROM articles WHERE normalized_url = ?",
                (normalized_url,),
            ).fetchone()
            if not row:
                return
            duplicate_reason = article.get("duplicate_reason", "")
            if body_hash:
                same_body = connection.execute(
                    """
                    SELECT id FROM articles
                    WHERE source_id = ? AND content_hash = ? AND id != ?
                    LIMIT 1
                    """,
                    (row["source_id"], body_hash, row["id"]),
                ).fetchone()
                if same_body:
                    duplicate_reason = DUP_BODY
            connection.execute(
                """
                UPDATE articles
                SET title = ?, published_at = COALESCE(NULLIF(?, ''), published_at),
                    summary = ?, content_text = ?, content_hash = ?, duplicate_reason = ?,
                    account_name = ?, source_verification = ?,
                    article_kind = ?, second_class_relevance = ?, urgency = ?,
                    dimensions = ?, screening_layer = ?, activity_time = ?,
                    activity_time_at = ?, activity_time_resolution = ?,
                    registration_start_raw = ?, registration_start_at = ?,
                    registration_start_resolution = ?, deadline = ?, deadline_at = ?,
                    deadline_resolution = ?, location = ?, signup_url = ?,
                    field_evidence = ?, matched_rules = ?, matched_terms = ?,
                    classification_reason = ?, classification_confidence = ?,
                    rule_version = ?, processing_state = ?,
                    classified_at = ?, parse_error_category = '', next_retry_at = '',
                    revision = revision + 1, updated_at = ?
                WHERE normalized_url = ?
                """,
                (
                    article["title"],
                    article.get("published_at", ""),
                    article.get("summary", ""),
                    article.get("content_text", ""),
                    body_hash,
                    duplicate_reason,
                    article.get("account_name", ""),
                    verification,
                    _audit(classification, "article_kind", ""),
                    _audit(classification, "second_class_relevance", ""),
                    _audit(classification, "urgency", ""),
                    json.dumps(_audit(classification, "dimensions", []), ensure_ascii=False),
                    _audit(classification, "screening_layer", "D"),
                    _field(article, "activity_time"),
                    _field(article, "activity_time_at"),
                    _field(article, "activity_time_resolution", "unknown"),
                    _field(article, "registration_start_raw"),
                    _field(article, "registration_start_at"),
                    _field(article, "registration_start_resolution", "unknown"),
                    _field(article, "deadline"),
                    _field(article, "deadline_at"),
                    _field(article, "deadline_resolution", "unknown"),
                    _field(article, "location"),
                    _field(article, "signup_url"),
                    json.dumps(
                        _field(article, "field_evidence", {}), ensure_ascii=False
                    ),
                    json.dumps(_audit(classification, "matched_rules", []), ensure_ascii=False),
                    json.dumps(_audit(classification, "matched_terms", []), ensure_ascii=False),
                    _audit(classification, "classification_reason", ""),
                    _audit(classification, "classification_confidence", ""),
                    _audit(classification, "rule_version", ""),
                    PROCESSING_CLASSIFIED,
                    timestamp,
                    timestamp,
                    normalized_url,
                ),
            )
            fingerprint = article.get("event_fingerprint", "")
            if fingerprint:
                self._link_event_connection(
                    connection, row["id"], fingerprint, article["title"]
                )

    def mark_fetching(
        self, normalized_url: str, attempts: int, max_attempts: int = 3
    ) -> None:
        with closing(self.connect()) as connection, connection:
            connection.execute(
                """
                UPDATE articles SET processing_state = ?, parse_attempts = ?,
                    max_parse_attempts = ?, next_retry_at = '', parse_error = '',
                    updated_at = ?
                WHERE normalized_url = ?
                """,
                (
                    PROCESSING_FETCHING,
                    attempts,
                    max(1, max_attempts),
                    now_iso_utc(),
                    normalized_url,
                ),
            )

    def mark_parse_failed(
        self,
        normalized_url: str,
        error: str,
        next_retry_at: str = "",
        error_category: str = "",
    ) -> None:
        safe_error = re.sub(r"https?://\S+", "[URL]", str(error))[:300]
        with closing(self.connect()) as connection, connection:
            connection.execute(
                """
                UPDATE articles
                SET processing_state = ?, parse_error = ?, next_retry_at = ?,
                    parse_error_category = ?,
                    updated_at = ?
                WHERE normalized_url = ?
                """,
                (
                    PROCESSING_RETRY_WAIT if next_retry_at else PROCESSING_PARSE_FAILED,
                    safe_error,
                    next_retry_at,
                    error_category[:80] or "parse_error",
                    now_iso_utc(),
                    normalized_url,
                ),
            )

    def mark_alert_sent(self, article_id: int) -> None:
        with closing(self.connect()) as connection, connection:
            connection.execute(
                "UPDATE articles SET alert_sent_at = ? WHERE id = ?",
                (now_iso_utc(), article_id),
            )

    def pending_parse_articles(self, limit: int = 50) -> list[dict[str, Any]]:
        now = now_iso_utc()
        stale_fetch = (
            datetime.now(timezone.utc) - timedelta(minutes=5)
        ).replace(microsecond=0).isoformat()
        with closing(self.connect()) as connection:
            rows = connection.execute(
                """
                SELECT a.*, s.name AS source_name
                FROM articles a JOIN sources s ON s.id = a.source_id
                WHERE
                    a.processing_state = ?
                    OR (
                        a.processing_state IN (?, ?)
                        AND a.parse_attempts < a.max_parse_attempts
                        AND (a.next_retry_at = '' OR a.next_retry_at <= ?)
                    )
                    OR (
                        a.processing_state = ?
                        AND a.updated_at <= ?
                    )
                ORDER BY a.discovered_at ASC LIMIT ?
                """,
                (
                    PROCESSING_DISCOVERED,
                    PROCESSING_RETRY_WAIT,
                    PROCESSING_PARSE_FAILED,
                    now,
                    PROCESSING_FETCHING,
                    stale_fetch,
                    max(1, min(limit, 200)),
                ),
            ).fetchall()
        return [dict(row) for row in rows]

    def pending_parse_urls(self, limit: int = 50) -> list[tuple[int, str]]:
        return [
            (int(row["id"]), str(row["normalized_url"]))
            for row in self.pending_parse_articles(limit)
        ]

    def counts_by_state(self) -> dict[str, int]:
        with closing(self.connect()) as connection:
            rows = connection.execute(
                "SELECT processing_state, COUNT(*) AS n FROM articles GROUP BY processing_state"
            ).fetchall()
        return {str(row["processing_state"]): int(row["n"]) for row in rows}

    def latest_discovery_at(self) -> str:
        with closing(self.connect()) as connection:
            row = connection.execute(
                "SELECT MAX(discovered_at) AS t FROM articles"
            ).fetchone()
        return str(row["t"]) if row and row["t"] else ""

    # ---- collector 持久化状态与跨进程控制 ----

    def write_collector_runtime(
        self,
        *,
        status: str,
        heartbeat_at: str | None = None,
        last_cycle_started_at: str = "",
        last_cycle_finished_at: str = "",
        last_success_at: str = "",
        feedwe_consecutive_failures: int = 0,
        last_error_class: str = "",
        version: str = "",
    ) -> None:
        timestamp = heartbeat_at or now_iso_utc()
        counts = self.counts_by_state()
        with closing(self.connect()) as connection, connection:
            connection.execute(
                """
                INSERT INTO collector_runtime(
                    id, status, heartbeat_at, last_cycle_started_at,
                    last_cycle_finished_at, last_success_at,
                    feedwe_consecutive_failures, last_error_class,
                    awaiting_parse, parse_failed, version, updated_at
                ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    status = excluded.status,
                    heartbeat_at = excluded.heartbeat_at,
                    last_cycle_started_at = COALESCE(NULLIF(excluded.last_cycle_started_at, ''), collector_runtime.last_cycle_started_at),
                    last_cycle_finished_at = COALESCE(NULLIF(excluded.last_cycle_finished_at, ''), collector_runtime.last_cycle_finished_at),
                    last_success_at = COALESCE(NULLIF(excluded.last_success_at, ''), collector_runtime.last_success_at),
                    feedwe_consecutive_failures = excluded.feedwe_consecutive_failures,
                    last_error_class = excluded.last_error_class,
                    awaiting_parse = excluded.awaiting_parse,
                    parse_failed = excluded.parse_failed,
                    version = excluded.version,
                    updated_at = excluded.updated_at
                """,
                (
                    status,
                    timestamp,
                    last_cycle_started_at,
                    last_cycle_finished_at,
                    last_success_at,
                    max(0, feedwe_consecutive_failures),
                    last_error_class[:100],
                    counts.get(PROCESSING_DISCOVERED, 0)
                    + counts.get(PROCESSING_FETCHING, 0)
                    + counts.get(PROCESSING_RETRY_WAIT, 0),
                    counts.get(PROCESSING_PARSE_FAILED, 0),
                    version,
                    timestamp,
                ),
            )

    def collector_runtime(self, stale_after_seconds: int) -> dict[str, Any]:
        with closing(self.connect()) as connection:
            row = connection.execute(
                "SELECT * FROM collector_runtime WHERE id = 1"
            ).fetchone()
        runtime = dict(row) if row else {}
        runtime["heartbeat_stale"] = True
        heartbeat = runtime.get("heartbeat_at", "")
        if heartbeat:
            try:
                age = (
                    datetime.now(timezone.utc) - datetime.fromisoformat(heartbeat)
                ).total_seconds()
                runtime["heartbeat_age_seconds"] = max(0, int(age))
                runtime["heartbeat_stale"] = age > max(1, stale_after_seconds)
            except ValueError:
                runtime["heartbeat_age_seconds"] = None
        else:
            runtime["heartbeat_age_seconds"] = None
        return runtime

    def create_control_request(
        self, request_type: str = "refresh", min_interval_seconds: int = 0
    ) -> int | None:
        if request_type != "refresh":
            raise RadarError(f"不支持的控制请求：{request_type}")
        with closing(self.connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            latest = connection.execute(
                """
                SELECT requested_at FROM control_requests
                WHERE request_type = ? ORDER BY id DESC LIMIT 1
                """,
                (request_type,),
            ).fetchone()
            if latest and min_interval_seconds > 0:
                try:
                    age = (
                        datetime.now(timezone.utc)
                        - datetime.fromisoformat(latest["requested_at"])
                    ).total_seconds()
                    if age < min_interval_seconds:
                        connection.commit()
                        return None
                except ValueError:
                    pass
            cursor = connection.execute(
                """
                INSERT INTO control_requests(request_type, status, requested_at)
                VALUES (?, ?, ?)
                """,
                (request_type, CONTROL_PENDING, now_iso_utc()),
            )
            connection.commit()
            return int(cursor.lastrowid)

    def claim_control_request(self) -> dict[str, Any] | None:
        with closing(self.connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT * FROM control_requests
                WHERE status = ? ORDER BY id ASC LIMIT 1
                """,
                (CONTROL_PENDING,),
            ).fetchone()
            if not row:
                connection.commit()
                return None
            started_at = now_iso_utc()
            connection.execute(
                """
                UPDATE control_requests SET status = ?, started_at = ?
                WHERE id = ? AND status = ?
                """,
                (CONTROL_RUNNING, started_at, row["id"], CONTROL_PENDING),
            )
            connection.commit()
            item = dict(row)
            item["status"] = CONTROL_RUNNING
            item["started_at"] = started_at
            return item

    def finish_control_request(
        self,
        request_id: int,
        *,
        success: bool,
        result: dict[str, Any] | None = None,
        error_class: str = "",
    ) -> None:
        with closing(self.connect()) as connection, connection:
            connection.execute(
                """
                UPDATE control_requests
                SET status = ?, finished_at = ?, result_json = ?, error_class = ?
                WHERE id = ?
                """,
                (
                    CONTROL_COMPLETED if success else CONTROL_FAILED,
                    now_iso_utc(),
                    json.dumps(result or {}, ensure_ascii=False),
                    error_class[:100],
                    request_id,
                ),
            )

    def control_request(self, request_id: int) -> dict[str, Any] | None:
        with closing(self.connect()) as connection:
            row = connection.execute(
                "SELECT * FROM control_requests WHERE id = ?", (request_id,)
            ).fetchone()
        if not row:
            return None
        item = dict(row)
        try:
            item["result"] = json.loads(item.pop("result_json") or "{}")
        except json.JSONDecodeError:
            item["result"] = {}
        return item

    # ---- 提醒队列 ----

    def queue_alert(
        self,
        article_id: int,
        *,
        event_type: str = "discovery",
        channel: str = "internal",
        device_id: int = 0,
        priority: str = "normal",
        payload: dict[str, Any] | None = None,
    ) -> tuple[int, bool]:
        with closing(self.connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                """
                SELECT id FROM alerts
                WHERE article_id = ? AND event_type = ? AND channel = ? AND device_id = ?
                """,
                (article_id, event_type, channel, device_id),
            ).fetchone()
            if existing:
                connection.commit()
                return int(existing["id"]), False
            cursor = connection.execute(
                """
                INSERT INTO alerts(
                    article_id, event_type, channel, device_id, priority,
                    status, payload_json, queued_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    article_id,
                    event_type,
                    channel,
                    device_id,
                    priority,
                    ALERT_QUEUED,
                    json.dumps(payload or {}, ensure_ascii=False),
                    now_iso_utc(),
                ),
            )
            connection.commit()
            return int(cursor.lastrowid), True

    def alerts_after_id(self, after_id: int, limit: int = 100) -> list[dict[str, Any]]:
        with closing(self.connect()) as connection:
            rows = connection.execute(
                """
                SELECT al.*, a.title, a.url, a.article_kind, a.urgency,
                       s.name AS source_name
                FROM alerts al
                JOIN articles a ON a.id = al.article_id
                JOIN sources s ON s.id = a.source_id
                WHERE al.id > ? ORDER BY al.id ASC LIMIT ?
                """,
                (max(0, after_id), max(1, min(limit, 200))),
            ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["payload"] = json.loads(item.pop("payload_json") or "{}")
            except json.JSONDecodeError:
                item["payload"] = {}
            result.append(item)
        return result

    def alert_counts_by_state(self) -> dict[str, int]:
        with closing(self.connect()) as connection:
            rows = connection.execute(
                "SELECT status, COUNT(*) AS n FROM alerts GROUP BY status"
            ).fetchall()
        return {str(row["status"]): int(row["n"]) for row in rows}

    def active_devices(self, *, require_reg_id: bool = False) -> list[dict[str, Any]]:
        clauses = ["revoked_at = ''"]
        if require_reg_id:
            clauses.append("reg_id != ''")
        with closing(self.connect()) as connection:
            rows = connection.execute(
                f"SELECT * FROM devices WHERE {' AND '.join(clauses)} ORDER BY id"
            ).fetchall()
        return [dict(row) for row in rows]

    def create_pairing_code(self, ttl_seconds: int = 600) -> tuple[int, str, str]:
        """Create an eight-digit one-time code; only its salted PBKDF2 hash is stored."""
        code = f"{secrets.randbelow(100_000_000):08d}"
        salt = secrets.token_hex(16)
        digest = _pairing_hash(code, salt)
        created_at = now_iso_utc()
        expires_at = (
            datetime.now(timezone.utc) + timedelta(seconds=max(60, ttl_seconds))
        ).replace(microsecond=0).isoformat()
        with closing(self.connect()) as connection, connection:
            cursor = connection.execute(
                """
                INSERT INTO pairing_codes(code_salt, code_hash, expires_at, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (salt, digest, expires_at, created_at),
            )
        return int(cursor.lastrowid), code, expires_at

    def consume_pairing_code(
        self,
        code: str,
        *,
        client_device_id: str = "",
        device_name: str = "",
    ) -> dict[str, Any] | None:
        code = (code or "").strip()
        if not re.fullmatch(r"\d{8}", code):
            return None
        now = now_iso_utc()
        with closing(self.connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            candidates = connection.execute(
                """
                SELECT * FROM pairing_codes
                WHERE used_at = '' AND expires_at >= ?
                ORDER BY id DESC LIMIT 20
                """,
                (now,),
            ).fetchall()
            match = next(
                (
                    row
                    for row in candidates
                    if hmac.compare_digest(
                        _pairing_hash(code, row["code_salt"]), row["code_hash"]
                    )
                ),
                None,
            )
            if match is None:
                connection.commit()
                return None
            updated = connection.execute(
                "UPDATE pairing_codes SET used_at = ? WHERE id = ? AND used_at = ''",
                (now, match["id"]),
            )
            if updated.rowcount != 1:
                connection.rollback()
                return None
            token = secrets.token_urlsafe(32)
            public_id = str(uuid.uuid4())
            cursor = connection.execute(
                """
                INSERT INTO devices(
                    public_id, token_hash, name, client_device_id, created_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    public_id,
                    _token_hash(token),
                    device_name[:80],
                    client_device_id.strip()[:128],
                    now,
                ),
            )
            connection.commit()
        return {
            "id": int(cursor.lastrowid),
            "device_id": public_id,
            "device_token": token,
        }

    def device_for_token(self, token: str) -> dict[str, Any] | None:
        if not token:
            return None
        digest = _token_hash(token)
        with closing(self.connect()) as connection:
            row = connection.execute(
                "SELECT * FROM devices WHERE token_hash = ? AND revoked_at = ''",
                (digest,),
            ).fetchone()
        return dict(row) if row else None

    def register_device(
        self,
        device_row_id: int,
        *,
        reg_id: str,
        app_version: str = "",
        push_provider: str = "mipush",
    ) -> None:
        if push_provider != "mipush":
            raise RadarError("mobile-api-v1 只支持 mipush")
        with closing(self.connect()) as connection, connection:
            connection.execute(
                """
                UPDATE devices SET reg_id = ?, app_version = ?, push_provider = ?,
                    last_registered_at = ? WHERE id = ? AND revoked_at = ''
                """,
                (
                    reg_id.strip()[:512],
                    app_version.strip()[:40],
                    push_provider,
                    now_iso_utc(),
                    device_row_id,
                ),
            )

    def revoke_device(self, public_id: str) -> bool:
        with closing(self.connect()) as connection, connection:
            cursor = connection.execute(
                "UPDATE devices SET revoked_at = ? WHERE public_id = ? AND revoked_at = ''",
                (now_iso_utc(), public_id),
            )
        return cursor.rowcount == 1

    def add_media(
        self,
        article_id: int,
        *,
        purpose: str,
        storage_path: str,
        mime_type: str,
        size_bytes: int,
        width: int,
        height: int,
        sha256: str,
        qr_status: str,
        decoded_url: str = "",
    ) -> tuple[int, bool]:
        with closing(self.connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT id FROM media WHERE article_id = ? AND purpose = ? AND sha256 = ?",
                (article_id, purpose, sha256),
            ).fetchone()
            if existing:
                connection.commit()
                return int(existing["id"]), False
            cursor = connection.execute(
                """
                INSERT INTO media(
                    article_id, purpose, storage_path, mime_type, size_bytes,
                    width, height, sha256, qr_status, decoded_url, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    article_id,
                    purpose,
                    storage_path,
                    mime_type,
                    max(0, size_bytes),
                    max(0, width),
                    max(0, height),
                    sha256,
                    qr_status,
                    decoded_url,
                    now_iso_utc(),
                ),
            )
            connection.execute(
                "UPDATE articles SET qr_status = ?, revision = revision + 1, updated_at = ? WHERE id = ?",
                (qr_status, now_iso_utc(), article_id),
            )
            connection.commit()
            return int(cursor.lastrowid), True

    def media_by_id(self, media_id: int) -> dict[str, Any] | None:
        with closing(self.connect()) as connection:
            row = connection.execute(
                "SELECT * FROM media WHERE id = ?", (media_id,)
            ).fetchone()
        return dict(row) if row else None

    def media_for_article(self, article_id: int) -> list[dict[str, Any]]:
        with closing(self.connect()) as connection:
            rows = connection.execute(
                "SELECT * FROM media WHERE article_id = ? ORDER BY id", (article_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def platform_media_by_id(self, media_id: int) -> dict[str, Any] | None:
        """Return media only while its article belongs to the public A layer."""
        with closing(self.connect()) as connection:
            row = connection.execute(
                """
                SELECT m.*
                FROM media m JOIN articles a ON a.id = m.article_id
                WHERE m.id = ? AND a.screening_layer = 'A'
                """,
                (media_id,),
            ).fetchone()
        return dict(row) if row else None

    def platform_activity_snapshot(self) -> tuple[list[dict[str, Any]], int]:
        """Read the current A-layer snapshot and its change high-water atomically."""
        with closing(self.connect()) as connection:
            connection.execute("BEGIN")
            high_water_row = connection.execute(
                "SELECT COALESCE(MAX(sequence), 0) FROM platform_activity_changes"
            ).fetchone()
            rows = connection.execute(
                """
                SELECT a.*, s.name AS source_name
                FROM articles a JOIN sources s ON s.id = a.source_id
                WHERE a.screening_layer = 'A'
                ORDER BY CASE WHEN a.urgency = '高' THEN 0 ELSE 1 END,
                         a.discovered_at DESC, a.id DESC
                """
            ).fetchall()
            connection.commit()
        return (
            [serialize_article(dict(row)) for row in rows],
            int(high_water_row[0]) if high_water_row else 0,
        )

    def platform_activity_changes(
        self, after_sequence: int, limit: int = 50
    ) -> list[dict[str, Any]]:
        """Return ordered A-layer change signals projected to current state."""
        bounded_limit = max(1, min(limit, 101))
        result: list[dict[str, Any]] = []
        with closing(self.connect()) as connection:
            events = connection.execute(
                """
                SELECT sequence, article_id, revision, changed_at
                FROM platform_activity_changes
                WHERE sequence > ?
                ORDER BY sequence ASC
                LIMIT ?
                """,
                (max(0, after_sequence), bounded_limit),
            ).fetchall()
            for event in events:
                row = connection.execute(
                    """
                    SELECT a.*, s.name AS source_name
                    FROM articles a JOIN sources s ON s.id = a.source_id
                    WHERE a.id = ?
                    """,
                    (event["article_id"],),
                ).fetchone()
                current = serialize_article(dict(row)) if row else None
                is_current_a = bool(
                    current and current.get("screening_layer") == "A"
                )
                result.append(
                    {
                        "sequence": int(event["sequence"]),
                        "article_id": int(event["article_id"]),
                        "revision": int(
                            current.get("revision", event["revision"])
                            if current
                            else event["revision"]
                        ),
                        "changed_at": str(
                            current.get("updated_at", event["changed_at"])
                            if current
                            else event["changed_at"]
                        ),
                        "article": current if is_current_a else None,
                    }
                )
        return result

    def mobile_article(self, article_id: int) -> dict[str, Any] | None:
        with closing(self.connect()) as connection:
            row = connection.execute(
                """
                SELECT a.*, s.name AS source_name
                FROM articles a JOIN sources s ON s.id = a.source_id
                WHERE a.id = ?
                """,
                (article_id,),
            ).fetchone()
        return serialize_article(dict(row)) if row else None

    def mobile_articles(
        self,
        *,
        after_updated_at: str = "",
        after_id: int = 0,
        source: str = "",
        screening_layer: str = "",
        dimension: str = "",
        within_24h: bool = False,
        updated_since: str = "",
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        clauses = ["1 = 1"]
        parameters: list[Any] = []
        if after_updated_at:
            clauses.append("(a.updated_at > ? OR (a.updated_at = ? AND a.id > ?))")
            parameters.extend((after_updated_at, after_updated_at, after_id))
        if updated_since:
            clauses.append("a.updated_at >= ?")
            parameters.append(updated_since)
        if source:
            clauses.append("s.name = ?")
            parameters.append(source)
        if screening_layer:
            clauses.append("a.screening_layer = ?")
            parameters.append(screening_layer)
        if dimension:
            clauses.append("a.dimensions LIKE ?")
            parameters.append(f'%"{dimension}"%')
        if within_24h:
            cutoff = (
                datetime.now(timezone.utc) - timedelta(hours=24)
            ).replace(microsecond=0).isoformat()
            clauses.append("a.discovered_at >= ?")
            parameters.append(cutoff)
        parameters.append(max(1, min(limit, 101)))
        with closing(self.connect()) as connection:
            rows = connection.execute(
                f"""
                SELECT a.*, s.name AS source_name
                FROM articles a JOIN sources s ON s.id = a.source_id
                WHERE {' AND '.join(clauses)}
                ORDER BY a.updated_at ASC, a.id ASC LIMIT ?
                """,
                parameters,
            ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            cursor_updated_at = item.get("updated_at", "")
            serialized = serialize_article(item)
            serialized["_cursor_updated_at"] = cursor_updated_at
            result.append(serialized)
        return result

    def fanout_internal_alerts(self) -> int:
        devices = self.active_devices(require_reg_id=True)
        if not devices:
            return 0
        with closing(self.connect()) as connection:
            rows = connection.execute(
                "SELECT * FROM alerts WHERE channel = 'internal' AND status = ? ORDER BY id",
                (ALERT_QUEUED,),
            ).fetchall()
        created = 0
        for alert in rows:
            try:
                payload = json.loads(alert["payload_json"] or "{}")
            except json.JSONDecodeError:
                payload = {}
            for device in devices:
                if str(alert["queued_at"]) < str(device["created_at"]):
                    continue  # 新配对设备只补简报，不补发配对前的历史通知
                _, was_created = self.queue_alert(
                    int(alert["article_id"]),
                    event_type=str(alert["event_type"]),
                    channel="mipush",
                    device_id=int(device["id"]),
                    priority=str(alert["priority"]),
                    payload=payload,
                )
                created += int(was_created)
            with closing(self.connect()) as connection, connection:
                connection.execute(
                    "UPDATE alerts SET status = ?, provider_accepted_at = ? WHERE id = ?",
                    (ALERT_PROVIDER_ACCEPTED, now_iso_utc(), alert["id"]),
                )
        return created

    def dispatchable_alerts(self, limit: int = 50) -> list[dict[str, Any]]:
        now = now_iso_utc()
        with closing(self.connect()) as connection:
            rows = connection.execute(
                """
                SELECT al.*, a.title, a.screening_layer, s.name AS source_name,
                       d.reg_id, d.public_id AS device_public_id
                FROM alerts al
                JOIN articles a ON a.id = al.article_id
                JOIN sources s ON s.id = a.source_id
                JOIN devices d ON d.id = al.device_id
                WHERE al.channel = 'mipush' AND d.revoked_at = '' AND d.reg_id != ''
                  AND al.status IN (?, ?)
                  AND (al.next_retry_at = '' OR al.next_retry_at <= ?)
                ORDER BY al.queued_at ASC LIMIT ?
                """,
                (ALERT_QUEUED, ALERT_RETRY_WAIT, now, max(1, min(limit, 100))),
            ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            try:
                item["payload"] = json.loads(item.pop("payload_json") or "{}")
            except json.JSONDecodeError:
                item["payload"] = {}
            result.append(item)
        return result

    def mark_alert_provider_accepted(self, alert_id: int, provider_message_id: str) -> None:
        with closing(self.connect()) as connection, connection:
            connection.execute(
                """
                UPDATE alerts SET status = ?, attempts = attempts + 1,
                    provider_message_id = ?, provider_accepted_at = ?,
                    next_retry_at = '', last_error = '' WHERE id = ?
                """,
                (
                    ALERT_PROVIDER_ACCEPTED,
                    provider_message_id[:200],
                    now_iso_utc(),
                    alert_id,
                ),
            )

    def mark_alert_failure(
        self, alert_id: int, error: str, *, max_attempts: int = 3
    ) -> None:
        safe_error = re.sub(r"https?://\S+", "[URL]", error)[:200]
        with closing(self.connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT attempts FROM alerts WHERE id = ?", (alert_id,)
            ).fetchone()
            attempts = int(row["attempts"] if row else 0) + 1
            if attempts >= max_attempts:
                state = ALERT_FAILED
                next_retry = ""
            else:
                state = ALERT_RETRY_WAIT
                next_retry = (
                    datetime.now(timezone.utc) + timedelta(seconds=15 * (2 ** (attempts - 1)))
                ).replace(microsecond=0).isoformat()
            connection.execute(
                """
                UPDATE alerts SET status = ?, attempts = ?, next_retry_at = ?,
                    last_error = ? WHERE id = ?
                """,
                (state, attempts, next_retry, safe_error, alert_id),
            )
            connection.commit()

    def advance_delivery(self, alert_id: int, device_id: int, event: str) -> bool:
        if event not in {"received", "opened"}:
            return False
        with closing(self.connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM alerts WHERE id = ? AND device_id = ? AND channel = 'mipush'",
                (alert_id, device_id),
            ).fetchone()
            if not row:
                connection.commit()
                return False
            timestamp = now_iso_utc()
            if event == "received":
                connection.execute(
                    """
                    UPDATE alerts SET status = CASE WHEN status = ? THEN status ELSE ? END,
                        device_received_at = COALESCE(NULLIF(device_received_at, ''), ?)
                    WHERE id = ?
                    """,
                    (ALERT_OPENED, ALERT_DEVICE_RECEIVED, timestamp, alert_id),
                )
            else:
                connection.execute(
                    """
                    UPDATE alerts SET status = ?,
                        device_received_at = COALESCE(NULLIF(device_received_at, ''), ?),
                        opened_at = COALESCE(NULLIF(opened_at, ''), ?)
                    WHERE id = ?
                    """,
                    (ALERT_OPENED, timestamp, timestamp, alert_id),
                )
            connection.commit()
        return True

    # ---- 事件级聚合（§6.4）----

    def _link_event_connection(
        self,
        connection: sqlite3.Connection,
        article_id: int,
        fingerprint: str,
        title: str,
    ) -> None:
        row = connection.execute(
            "SELECT id FROM events WHERE fingerprint = ?", (fingerprint,)
        ).fetchone()
        timestamp = now_iso_utc()
        if row:
            event_id = int(row["id"])
        else:
            cursor = connection.execute(
                """
                INSERT INTO events(fingerprint, canonical_title, first_article_id,
                                   status, created_at, updated_at)
                VALUES (?, ?, ?, 'suspected', ?, ?)
                """,
                (fingerprint, title, article_id, timestamp, timestamp),
            )
            event_id = int(cursor.lastrowid)
        connection.execute(
            """
            INSERT OR IGNORE INTO article_events(article_id, event_id, duplicate_reason)
            VALUES (?, ?, ?)
            """,
            (article_id, event_id, DUP_SAME_EVENT),
        )

    def event_count(self) -> int:
        with closing(self.connect()) as connection:
            row = connection.execute("SELECT COUNT(*) AS n FROM events").fetchone()
        return int(row["n"]) if row else 0

    # ---- DeepSeek AI review queue ----

    def enqueue_ai_review(
        self,
        article_id: int,
        *,
        prompt_version: str,
        model: str,
        mode: str,
    ) -> bool:
        """Idempotently enqueue one article and freeze its deterministic result."""
        timestamp = now_iso_utc()
        with closing(self.connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            article = connection.execute(
                "SELECT * FROM articles WHERE id = ?", (article_id,)
            ).fetchone()
            if not article:
                connection.rollback()
                return False
            snapshot = {
                "article_kind": article["article_kind"],
                "second_class_relevance": article["second_class_relevance"],
                "screening_layer": article["screening_layer"],
                "classification_reason": article["classification_reason"],
                "classification_confidence": article["classification_confidence"],
                "dimensions": json.loads(article["dimensions"] or "[]"),
                "urgency": article["urgency"],
                "rule_version": article["rule_version"],
                "matched_rules": json.loads(article["matched_rules"] or "[]"),
                "registration_start_at": article["registration_start_at"],
                "activity_time_at": article["activity_time_at"],
                "deadline_at": article["deadline_at"],
            }
            try:
                preserved_snapshot = json.loads(article["rule_snapshot"] or "{}")
            except json.JSONDecodeError:
                preserved_snapshot = {}
            if isinstance(preserved_snapshot, dict) and preserved_snapshot.get(
                "article_kind"
            ):
                snapshot = preserved_snapshot
            input_hash = hashlib.sha256(
                (str(article["title"]) + "\n" + str(article["content_text"])).encode("utf-8")
            ).hexdigest()
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO ai_reviews(
                    article_id, prompt_version, model, mode, state, input_hash,
                    rule_snapshot, requested_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    article_id,
                    prompt_version,
                    model,
                    mode,
                    AI_PENDING,
                    input_hash,
                    json.dumps(snapshot, ensure_ascii=False),
                    timestamp,
                    timestamp,
                ),
            )
            created = cursor.rowcount == 1
            if created and mode == "enforce":
                connection.execute(
                    """
                    UPDATE articles SET ai_state = ?, classification_origin = 'pending',
                        rule_snapshot = ?, article_kind = '待复核', screening_layer = 'D',
                        review_required = 0, review_reason = '',
                        revision = revision + 1, updated_at = ? WHERE id = ?
                    """,
                    (AI_PENDING, json.dumps(snapshot, ensure_ascii=False), timestamp, article_id),
                )
            connection.commit()
        return created

    def enqueue_ai_backfill(
        self,
        *,
        limit: int,
        prompt_version: str,
        model: str,
        mode: str,
        all_articles: bool,
    ) -> int:
        with closing(self.connect()) as connection:
            clause = "" if all_articles else "AND article_kind IN ('活动候选', '待复核')"
            rows = connection.execute(
                f"""
                SELECT id FROM articles
                WHERE source_verification = 'verified' {clause}
                ORDER BY id DESC LIMIT ?
                """,
                (max(0, min(limit, 500)),),
            ).fetchall()
        return sum(
            1
            for row in rows
            if self.enqueue_ai_review(
                int(row["id"]),
                prompt_version=prompt_version,
                model=model,
                mode=mode,
            )
        )

    def claim_ai_review(self, *, stale_after_seconds: int = 300) -> dict[str, Any] | None:
        now = now_iso_utc()
        stale_before = (
            datetime.now(timezone.utc) - timedelta(seconds=stale_after_seconds)
        ).isoformat(timespec="microseconds")
        with closing(self.connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute(
                """
                UPDATE ai_reviews SET state = ?, next_retry_at = ?, updated_at = ?
                WHERE state = ? AND started_at != '' AND started_at <= ?
                """,
                (AI_RETRY_WAIT, now, now, AI_RUNNING, stale_before),
            )
            review = connection.execute(
                """
                SELECT * FROM ai_reviews
                WHERE state = ? OR (state = ? AND (next_retry_at = '' OR next_retry_at <= ?))
                ORDER BY requested_at, id LIMIT 1
                """,
                (AI_PENDING, AI_RETRY_WAIT, now),
            ).fetchone()
            if not review:
                connection.commit()
                return None
            connection.execute(
                """
                UPDATE ai_reviews SET state = ?, attempts = attempts + 1,
                    started_at = ?, updated_at = ?, last_error_code = '' WHERE id = ?
                """,
                (AI_RUNNING, now, now, review["id"]),
            )
            review = connection.execute(
                "SELECT * FROM ai_reviews WHERE id = ?", (review["id"],)
            ).fetchone()
            article = connection.execute(
                """
                SELECT a.*, s.name AS source_name FROM articles a
                JOIN sources s ON s.id = a.source_id WHERE a.id = ?
                """,
                (review["article_id"],),
            ).fetchone()
            connection.commit()
        if not article:
            return None
        return {"review": dict(review), "article": serialize_article(dict(article))}

    def complete_ai_review(
        self,
        review_id: int,
        result: dict[str, Any],
        *,
        actual_model: str,
        prompt_tokens: int = 0,
        completion_tokens: int = 0,
    ) -> tuple[int, bool, bool, str, str]:
        timestamp = now_iso_utc()
        with closing(self.connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            review = connection.execute(
                "SELECT * FROM ai_reviews WHERE id = ?", (review_id,)
            ).fetchone()
            if not review:
                connection.rollback()
                raise RadarError("AI review not found")
            connection.execute(
                """
                UPDATE ai_reviews SET state = ?, result_json = ?, evidence_json = ?,
                    prompt_tokens = ?, completion_tokens = ?, completed_at = ?,
                    updated_at = ?, next_retry_at = '', last_error_code = '' WHERE id = ?
                """,
                (
                    AI_SUCCEEDED,
                    json.dumps(result, ensure_ascii=False),
                    json.dumps(result.get("evidence", []), ensure_ascii=False),
                    max(0, int(prompt_tokens)),
                    max(0, int(completion_tokens)),
                    timestamp,
                    timestamp,
                    review_id,
                ),
            )
            article_id = int(review["article_id"])
            accepted = bool(result.get("accepted"))
            if review["mode"] == "enforce":
                try:
                    snapshot = json.loads(review["rule_snapshot"] or "{}")
                except json.JSONDecodeError:
                    snapshot = {}
                reference = datetime.fromisoformat(timestamp)
                kind, layer, relevance, review_required, review_reason = (
                    _ai_enforce_outcome(result, snapshot, reference=reference)
                )
                summary = str(result.get("summary", "")).strip()
                connection.execute(
                    """
                    UPDATE articles SET ai_state = ?, ai_summary = ?, ai_fields = ?,
                        ai_evidence = ?, ai_model_version = ?, ai_confidence = ?,
                        classification_origin = 'ai', article_kind = ?,
                        second_class_relevance = ?, screening_layer = ?, dimensions = ?,
                        review_required = ?, review_reason = ?,
                        classification_reason = ?, summary = CASE WHEN ? != '' THEN ? ELSE summary END,
                        summary_origin = CASE WHEN ? != '' THEN 'ai' ELSE summary_origin END,
                        revision = revision + 1, updated_at = ? WHERE id = ?
                    """,
                    (
                        AI_SUCCEEDED,
                        summary,
                        json.dumps(result.get("field_candidates", {}), ensure_ascii=False),
                        json.dumps(result.get("evidence", []), ensure_ascii=False),
                        actual_model,
                        result.get("confidence", "low"),
                        kind,
                        relevance,
                        layer,
                        json.dumps(result.get("dimensions", []), ensure_ascii=False),
                        int(review_required),
                        review_reason,
                        f"AI复核：{result.get('reason', '')}"[:300],
                        summary,
                        summary,
                        summary,
                        timestamp,
                        article_id,
                    ),
                )
            connection.commit()
        return (
            article_id,
            accepted,
            review_required if review["mode"] == "enforce" else False,
            review_reason if review["mode"] == "enforce" else "",
            str(review["mode"]),
        )

    def reconcile_confident_negative_conflicts(
        self, *, apply: bool = False
    ) -> list[dict[str, Any]]:
        """Reapply the current enforce policy to stored successful conflicts."""
        timestamp = now_iso_utc()
        reference = datetime.fromisoformat(timestamp)
        with closing(self.connect()) as connection:
            if apply:
                connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                """
                SELECT a.id AS article_id, a.title, a.article_kind, a.revision,
                       r.result_json, r.rule_snapshot
                FROM articles a JOIN ai_reviews r ON r.article_id = a.id
                WHERE a.review_reason = 'rule_ai_conflict'
                  AND r.mode = 'enforce' AND r.state = ?
                  AND r.id = (
                      SELECT MAX(r2.id) FROM ai_reviews r2
                      WHERE r2.article_id = a.id
                  )
                ORDER BY a.id
                """,
                (AI_SUCCEEDED,),
            ).fetchall()
            candidates: list[dict[str, Any]] = []
            for row in rows:
                try:
                    result = json.loads(row["result_json"] or "{}")
                    snapshot = json.loads(row["rule_snapshot"] or "{}")
                except json.JSONDecodeError:
                    continue
                kind, layer, relevance, review_required, _review_reason = (
                    _ai_enforce_outcome(result, snapshot, reference=reference)
                )
                if not result.get("confident_negative") or review_required:
                    continue
                pending_alerts = connection.execute(
                    """
                    SELECT COUNT(*) AS n FROM alerts
                    WHERE article_id = ? AND event_type = 'ai_review_required'
                      AND status IN (?, ?)
                    """,
                    (row["article_id"], ALERT_QUEUED, ALERT_RETRY_WAIT),
                ).fetchone()
                item = {
                    "article_id": int(row["article_id"]),
                    "title": str(row["title"]),
                    "from_kind": str(row["article_kind"]),
                    "to_kind": kind,
                    "decision": str(result.get("decision", "")),
                    "confidence": str(result.get("confidence", "")),
                    "queued_alerts": int(pending_alerts["n"] if pending_alerts else 0),
                }
                candidates.append(item)
                if not apply:
                    continue
                connection.execute(
                    """
                    UPDATE articles SET ai_state = ?, classification_origin = 'ai',
                        article_kind = ?, second_class_relevance = ?, screening_layer = ?,
                        review_required = 0, review_reason = '',
                        classification_reason = ?, revision = revision + 1,
                        updated_at = ? WHERE id = ?
                    """,
                    (
                        AI_SUCCEEDED,
                        kind,
                        relevance,
                        layer,
                        f"AI复核：{result.get('reason', '')}"[:300],
                        timestamp,
                        row["article_id"],
                    ),
                )
                connection.execute(
                    """
                    UPDATE alerts SET status = ?, next_retry_at = '', last_error = ''
                    WHERE article_id = ? AND event_type = 'ai_review_required'
                      AND status IN (?, ?)
                    """,
                    (
                        ALERT_CANCELLED,
                        row["article_id"],
                        ALERT_QUEUED,
                        ALERT_RETRY_WAIT,
                    ),
                )
            if apply:
                connection.commit()
        return candidates

    def fail_ai_review(self, review_id: int, error_code: str, *, max_attempts: int) -> str:
        timestamp = now_iso_utc()
        safe_code = re.sub(r"[^A-Za-z0-9_.-]", "_", str(error_code))[:80]
        with closing(self.connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            review = connection.execute(
                "SELECT * FROM ai_reviews WHERE id = ?", (review_id,)
            ).fetchone()
            if not review:
                connection.rollback()
                return AI_FAILED
            attempts = int(review["attempts"])
            state = AI_FAILED if attempts >= max_attempts else AI_RETRY_WAIT
            delays = (30, 120, 600)
            next_retry = ""
            if state == AI_RETRY_WAIT:
                next_retry = (
                    datetime.now(timezone.utc) + timedelta(seconds=delays[min(attempts - 1, 2)])
                ).isoformat(timespec="microseconds")
            connection.execute(
                """
                UPDATE ai_reviews SET state = ?, next_retry_at = ?, last_error_code = ?,
                    updated_at = ? WHERE id = ?
                """,
                (state, next_retry, safe_code, timestamp, review_id),
            )
            if review["mode"] == "enforce":
                review_required = int(state == AI_FAILED)
                connection.execute(
                    """
                    UPDATE articles SET ai_state = ?, classification_origin = 'pending',
                        article_kind = '待复核', screening_layer = 'D',
                        review_required = ?, review_reason = ?,
                        classification_reason = CASE WHEN ? = 1 THEN ? ELSE classification_reason END,
                        revision = revision + 1, updated_at = ? WHERE id = ?
                    """,
                    (
                        state,
                        review_required,
                        "ai_failed" if review_required else "",
                        review_required,
                        f"AI复核失败：{safe_code}"[:300],
                        timestamp,
                        review["article_id"],
                    ),
                )
            connection.commit()
        return state

    def retry_ai_review(
        self,
        article_id: int,
        *,
        prompt_version: str,
        model: str,
        mode: str,
    ) -> bool:
        if self.enqueue_ai_review(
            article_id,
            prompt_version=prompt_version,
            model=model,
            mode=mode,
        ):
            return True
        timestamp = now_iso_utc()
        with closing(self.connect()) as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """
                UPDATE ai_reviews SET state = ?, attempts = 0, next_retry_at = '',
                    result_json = '{}', evidence_json = '[]', last_error_code = '',
                    completed_at = '', updated_at = ?
                WHERE article_id = ? AND prompt_version = ? AND state IN (?, ?)
                """,
                (
                    AI_PENDING,
                    timestamp,
                    article_id,
                    prompt_version,
                    AI_FAILED,
                    AI_RETRY_WAIT,
                ),
            )
            if cursor.rowcount:
                connection.execute(
                    """
                    UPDATE articles SET ai_state = ?, classification_origin = 'pending',
                        article_kind = '待复核', screening_layer = 'D',
                        review_required = 0, review_reason = '',
                        revision = revision + 1, updated_at = ? WHERE id = ?
                    """,
                    (AI_PENDING, timestamp, article_id),
                )
            connection.commit()
        return cursor.rowcount > 0

    def write_ai_runtime(
        self, *, status: str, mode: str, model: str, error_code: str = "", success: bool = False
    ) -> None:
        timestamp = now_iso_utc()
        with closing(self.connect()) as connection, connection:
            connection.execute(
                """
                UPDATE ai_runtime SET status = ?, mode = ?, model = ?, heartbeat_at = ?,
                    last_success_at = CASE WHEN ? THEN ? ELSE last_success_at END,
                    last_error_code = ?, updated_at = ? WHERE id = 1
                """,
                (status, mode, model, timestamp, int(success), timestamp, error_code[:80], timestamp),
            )

    def ai_status(self, *, stale_after_seconds: int = 60) -> dict[str, Any]:
        with closing(self.connect()) as connection:
            runtime = connection.execute("SELECT * FROM ai_runtime WHERE id = 1").fetchone()
            counts = connection.execute(
                "SELECT state, COUNT(*) AS n FROM ai_reviews GROUP BY state"
            ).fetchall()
            usage = connection.execute(
                """
                SELECT COALESCE(SUM(prompt_tokens), 0), COALESCE(SUM(completion_tokens), 0)
                FROM ai_reviews WHERE completed_at >= ?
                """,
                ((datetime.now(timezone.utc) - timedelta(hours=24)).isoformat(),),
            ).fetchone()
            review_required = connection.execute(
                "SELECT COUNT(*) FROM articles WHERE review_required = 1"
            ).fetchone()[0]
            oldest_pending = connection.execute(
                """
                SELECT MIN(requested_at) FROM ai_reviews
                WHERE state IN (?, ?, ?)
                """,
                (AI_PENDING, AI_RUNNING, AI_RETRY_WAIT),
            ).fetchone()[0]
        payload = dict(runtime) if runtime else {"status": AI_DISABLED, "mode": "off"}
        payload["counts"] = {row["state"]: int(row["n"]) for row in counts}
        payload["tokens_24h"] = {
            "prompt": int(usage[0]) if usage else 0,
            "completion": int(usage[1]) if usage else 0,
        }
        payload["review_required"] = int(review_required)
        try:
            payload["oldest_pending_age_seconds"] = max(
                0,
                int(
                    (
                        datetime.now(timezone.utc)
                        - datetime.fromisoformat(str(oldest_pending))
                    ).total_seconds()
                ),
            )
        except (TypeError, ValueError):
            payload["oldest_pending_age_seconds"] = None
        heartbeat = payload.get("heartbeat_at", "")
        try:
            age = max(0, int((datetime.now(timezone.utc) - datetime.fromisoformat(heartbeat)).total_seconds()))
        except (TypeError, ValueError):
            age = None
        payload["heartbeat_age_seconds"] = age
        payload["heartbeat_stale"] = age is None or age > stale_after_seconds
        return payload

    def ai_review_report(self, limit: int = 500) -> list[dict[str, Any]]:
        with closing(self.connect()) as connection:
            rows = connection.execute(
                """
                SELECT r.*, a.title, a.article_kind AS current_article_kind,
                    s.name AS source_name
                FROM ai_reviews r JOIN articles a ON a.id = r.article_id
                JOIN sources s ON s.id = a.source_id
                ORDER BY r.id DESC LIMIT ?
                """,
                (max(1, min(limit, 1000)),),
            ).fetchall()
        output = []
        for row in rows:
            item = dict(row)
            for key, fallback in (("result_json", {}), ("evidence_json", []), ("rule_snapshot", {})):
                try:
                    item[key] = json.loads(item.get(key) or json.dumps(fallback))
                except json.JSONDecodeError:
                    item[key] = fallback
            output.append(item)
        return output

    # ---- 查询（web 层用）----

    def article_by_url(self, normalized_url: str) -> sqlite3.Row | None:
        with closing(self.connect()) as connection:
            return connection.execute(
                "SELECT * FROM articles WHERE normalized_url = ?", (normalized_url,)
            ).fetchone()

    def list_articles(
        self,
        *,
        source: str = "",
        kind: str = "",
        dimension: str = "",
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        parameters: list[Any] = []
        if source:
            clauses.append("s.name = ?")
            parameters.append(source)
        if kind == "activity":
            clauses.append("a.article_kind = '活动候选' AND a.source_verification = 'verified'")
        elif kind == "news":
            clauses.append("a.article_kind = '新闻/结果'")
        elif kind == "normal":
            clauses.append("a.article_kind = '普通文章'")
        elif kind == "review":
            clauses.append("a.article_kind = '待复核'")
        elif kind == "unverified":
            clauses.append("a.source_verification != 'verified'")
        if dimension:
            clauses.append("a.dimensions LIKE ?")
            parameters.append(f'%"{dimension}"%')
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        parameters.append(max(1, min(limit, 500)))
        with closing(self.connect()) as connection, connection:
            rows = connection.execute(
                f"""
                SELECT a.*, s.name AS source_name
                FROM articles a JOIN sources s ON s.id = a.source_id
                {where_sql}
                ORDER BY COALESCE(NULLIF(a.published_at, ''), a.discovered_at) DESC
                LIMIT ?
                """,
                parameters,
            ).fetchall()
        return [serialize_article(dict(row)) for row in rows]

    def articles_after_id(self, after_id: int, limit: int = 100) -> list[dict[str, Any]]:
        with closing(self.connect()) as connection, connection:
            rows = connection.execute(
                """
                SELECT a.*, s.name AS source_name
                FROM articles a JOIN sources s ON s.id = a.source_id
                WHERE a.id > ? ORDER BY a.id ASC LIMIT ?
                """,
                (max(0, after_id), max(1, min(limit, 200))),
            ).fetchall()
        return [serialize_article(dict(row)) for row in rows]

    def is_healthy(self, *, require_writable: bool = False) -> bool:
        try:
            with closing(self.connect()) as connection:
                connection.execute("SELECT 1").fetchone()
                if require_writable:
                    connection.execute("BEGIN IMMEDIATE")
                    connection.execute(
                        "UPDATE collector_runtime SET heartbeat_at = heartbeat_at WHERE id = 1"
                    )
                    connection.rollback()
            return True
        except sqlite3.Error:
            return False


def content_hash_value(content_text: str) -> str:
    content = (content_text or "").strip()
    if not content:
        return ""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _pairing_hash(code: str, salt_hex: str) -> str:
    try:
        salt = bytes.fromhex(salt_hex)
    except ValueError:
        salt = salt_hex.encode("utf-8")
    return hashlib.pbkdf2_hmac(
        "sha256", code.encode("utf-8"), salt, 120_000
    ).hex()


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _audit(classification: Any, key: str, default: Any) -> Any:
    if classification is None:
        return default
    return getattr(classification, key, None) or default


def _field(article: dict[str, Any], key: str, default: Any = "") -> Any:
    """Read extracted fields from the canonical nested payload, with legacy fallback."""
    fields = article.get("fields")
    if isinstance(fields, dict) and key in fields:
        value = fields.get(key)
        return default if value is None else value
    value = article.get(key, default)
    return default if value is None else value


def serialize_article(row: dict[str, Any]) -> dict[str, Any]:
    """行 → JSON（时间转北京时间展示；维度/审计字段反序列化）。"""
    for key in (
        "dimensions",
        "matched_rules",
        "matched_terms",
    ):
        try:
            row[key] = json.loads(row.get(key) or "[]")
        except json.JSONDecodeError:
            row[key] = []
    for key in ("field_evidence", "ai_fields", "ai_evidence", "rule_snapshot"):
        try:
            row[key] = json.loads(row.get(key) or "{}")
        except json.JSONDecodeError:
            row[key] = {}
    for key in (
        "discovered_at",
        "published_at",
        "first_seen_at",
        "classified_at",
        "alert_sent_at",
        "created_at",
        "updated_at",
    ):
        if row.get(key):
            row[key] = beijing_display(row[key])
    row["review_required"] = bool(row.get("review_required", False))
    return row
