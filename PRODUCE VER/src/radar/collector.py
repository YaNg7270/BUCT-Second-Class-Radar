# -*- coding: utf-8 -*-
"""唯一采集进程（指导书 §4、§5）。

`python -m radar.collector`：
1. 单实例（数据目录 PID 锁）；绝不在 Gunicorn worker 中运行。
2. 状态机 DISCOVERED → FETCHING → CLASSIFIED / PARSE_FAILED（§5.1）：
   发现即保存标题/链接并快速分类，可立即触发提醒；正文失败保留记录、
   不撤回、不重复提醒。
3. 限频与重试（§5.2）：15 秒轮询下限、429 指数退避、401 立即告警、
   网络超时有限重试、单调时钟防重叠。
4. 按来源允许列表过滤（§3.4）；控制账号（如央视新闻）只做延迟对照，
   不参与活动简报。
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import FeedWeAuthError, RADAR_VERSION, RadarError
from .article import fallback_article, verify_account
from .classify import assign_screening_layer, event_fingerprint, refine_with_body
from .config import (
    AI_PROMPT_VERSION,
    DEFAULT_ARTICLE_DELAY_SECONDS,
    DEFAULT_BODY_PARSE_RETRIES,
    DEFAULT_CONFIG_PATH,
    DEFAULT_DB_PATH,
    DEFAULT_LOG_PATH,
    MIN_FEEDWE_POLL_SECONDS,
    get_ai_config,
    get_feedwe_api_key,
    load_config,
    now_iso_utc,
)
from .db import PROCESSING_CLASSIFIED, Database
from .feedwe import FeedWeClient, build_http_session
from .media import MediaProcessor
from .wechat import fetch_wechat_article, normalize_wechat_article_url

logger = logging.getLogger("radar.collector")
FEEDWE_AUTH_RETRY_SECONDS = 600

LOCK_FILENAME = "collector.lock"


def build_logger(log_path: Path = DEFAULT_LOG_PATH) -> logging.Logger:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("radar")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if logger.handlers:
        return logger
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setFormatter(formatter)
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    logger.addHandler(console_handler)
    return logger


class InstanceLock:
    """单实例锁：PID不存在时立即回收；Linux同时校验进程启动标识。"""

    def __init__(self, lock_path: Path) -> None:
        self.lock_path = Path(lock_path)
        self.pid = os.getpid()
        self.identity = self._process_identity(self.pid)
        self.acquired = False

    @staticmethod
    def _process_identity(pid: int) -> str:
        if pid <= 0:
            return ""
        stat_path = Path(f"/proc/{pid}/stat")
        try:
            fields = stat_path.read_text(encoding="utf-8").split()
            if len(fields) > 21:
                return f"linux-start:{fields[21]}"
        except OSError:
            pass
        if os.name == "nt":
            # Windows 的 os.kill(pid, 0) 不是安全的只读存活探测。
            # 用受限查询句柄读取进程创建时间，同时防止 PID 复用误判。
            try:
                import ctypes
                from ctypes import wintypes

                process_query_limited_information = 0x1000
                handle = ctypes.windll.kernel32.OpenProcess(
                    process_query_limited_information, False, pid
                )
                if not handle:
                    return ""
                creation = wintypes.FILETIME()
                exit_time = wintypes.FILETIME()
                kernel = wintypes.FILETIME()
                user = wintypes.FILETIME()
                try:
                    ok = ctypes.windll.kernel32.GetProcessTimes(
                        handle,
                        ctypes.byref(creation),
                        ctypes.byref(exit_time),
                        ctypes.byref(kernel),
                        ctypes.byref(user),
                    )
                finally:
                    ctypes.windll.kernel32.CloseHandle(handle)
                if not ok:
                    return ""
                created = (creation.dwHighDateTime << 32) | creation.dwLowDateTime
                return f"windows-start:{created}"
            except (AttributeError, OSError, ValueError):
                return ""
        try:
            os.kill(pid, 0)
        except (OSError, ValueError):
            return ""
        return "alive"

    def _current_owner_alive(self) -> bool:
        try:
            raw = self.lock_path.read_text(encoding="utf-8").strip()
            if raw.startswith("{"):
                owner = json.loads(raw)
                pid = int(owner.get("pid", 0))
                expected_identity = str(owner.get("identity", ""))
            else:
                pid = int(raw.splitlines()[0])
                expected_identity = ""
        except (OSError, ValueError, json.JSONDecodeError, IndexError):
            try:
                return time.time() - self.lock_path.stat().st_mtime <= 300
            except OSError:
                return False
        identity = self._process_identity(pid)
        if not identity:
            return False
        return not expected_identity or identity == expected_identity

    def acquire(self) -> bool:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(
                self.lock_path,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                0o600,
            )
        except FileExistsError:
            if self._current_owner_alive():
                return False
            try:
                self.lock_path.unlink()
            except OSError:
                return False
            return self.acquire()
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(
                {"pid": self.pid, "identity": self.identity},
                handle,
                ensure_ascii=True,
            )
        self.acquired = True
        return True

    def release(self) -> None:
        if not self.acquired or not self.lock_path.exists():
            return
        try:
            owner = json.loads(self.lock_path.read_text(encoding="utf-8"))
            if int(owner.get("pid", 0)) != self.pid:
                return
            if owner.get("identity", "") != self.identity:
                return
        except (OSError, ValueError, json.JSONDecodeError):
            return
        try:
            self.lock_path.unlink()
            self.acquired = False
        except OSError:
            pass


class Collector:
    def __init__(
        self,
        config_path: Path = DEFAULT_CONFIG_PATH,
        db_path: Path = DEFAULT_DB_PATH,
        log_path: Path = DEFAULT_LOG_PATH,
        *,
        api_key: str | None = None,
        client: FeedWeClient | None = None,
        session: Any = None,
        article_delay_seconds: float = DEFAULT_ARTICLE_DELAY_SECONDS,
        body_parse_retries: int = DEFAULT_BODY_PARSE_RETRIES,
        logger_: logging.Logger | None = None,
    ) -> None:
        self.config_path = Path(config_path)
        self.config = load_config(self.config_path)
        self.database = Database(db_path)
        self.database.initialize()
        self.database.sync_sources(self.config["sources"])
        self.logger = logger_ or build_logger(log_path)
        self.article_delay_seconds = article_delay_seconds
        self.body_parse_retries = max(1, body_parse_retries)
        if client is None:
            api_key = api_key if api_key is not None else get_feedwe_api_key()
            session = session or build_http_session()
            client = FeedWeClient(api_key, session=session) if api_key else None
        self.client = client
        self.session = getattr(client, "session", None) or session or build_http_session()
        self.media_processor = MediaProcessor(self.database, self.session)
        self.ai_settings = get_ai_config()
        self.stop_event = threading.Event()
        self.poll_lock = threading.Lock()
        self.last_cycle_started_at = ""
        self.last_cycle_finished_at = ""
        self.last_success_at = ""
        self.feedwe_consecutive_failures = 0
        self.last_feedwe_error_class = ""
        self.feedwe_backfill_complete = False
        self.feedwe_auth_retry_not_before = 0.0
        self.feedwe_waiting_initialized = False
        self._monotonic_last_cycle = 0.0
        self.database.write_collector_runtime(
            status="starting", version=RADAR_VERSION
        )

    # ---- 来源匹配 ----

    def enabled_wechat_sources(self) -> list[dict[str, Any]]:
        return [
            source
            for source in self.config["sources"]
            if source.get("enabled", True) and source.get("provider") == "feedwe"
        ]

    def feedwe_sources(self) -> list[dict[str, Any]]:
        if not self.config.get("feedwe", {}).get("enabled", False):
            return []
        return self.enabled_wechat_sources()

    def source_for_account(self, account_name: str) -> dict[str, Any] | None:
        for source in self.enabled_wechat_sources():
            if verify_account(account_name, source) == "verified":
                return source
        return None

    def source_should_alert(self, source_name: str) -> bool:
        for source in self.config["sources"]:
            if source["name"] == source_name:
                return bool(source.get("alert", True))
        return False

    def source_by_name(self, source_name: str) -> dict[str, Any] | None:
        for source in self.enabled_wechat_sources():
            if source["name"] == source_name:
                return source
        return None

    # ---- 采集主流程 ----

    def sync_feedwe(self, *, history: bool = False) -> int:
        sources = self.feedwe_sources()
        if not sources:
            return 0
        if self.client is None:
            raise RadarError("未配置 FEEDWE_API_KEY")
        for source in sources:
            self.database.mark_source_check(source["name"])
        if history:
            size = self.config["feedwe"].get("history_backfill_size", 0)
            # 控制账号会灌满单页，跨页发现后由 _process_items 按允许列表过滤。
            items = self.client.discover_history(size)
        else:
            items = self.client.discover_today()
        inserted = self._process_items(items)
        for source in sources:
            self.database.mark_source_success(source["name"])
        return inserted

    def _process_items(self, items: list[dict[str, str]]) -> int:
        inserted = 0
        pending_enrichment: list[tuple[dict[str, Any], dict[str, str]]] = []
        for feed_item in items:
            source = self.source_for_account(feed_item["account_name"])
            if not source:
                continue  # §3.4 允许列表过滤
            try:
                source_id = self.database.source_id(source["name"])
                existing = self.database.article_by_url(feed_item["url"])
                if existing:
                    if existing["source_id"] == source_id:
                        self._update_feed_metadata(existing, feed_item)
                    continue

                if not self._save_discovered(source_id, feed_item, provider="feedwe"):
                    continue
                inserted += 1

                # Shadow/off 保持旧发现通知；enforce 下所有活动提醒等待 AI。
                if self.ai_settings["mode"] != "enforce":
                    self._maybe_alert(source, feed_item)

                if not source.get("alert", True):
                    continue  # 控制账号只做延迟对照，不下载正文
                pending_enrichment.append((source, feed_item))
            except Exception as exc:  # 单篇隔离，坏文章不阻塞其他文章
                self.logger.error(
                    "%s 文章处理失败：%s",
                    source["name"],
                    type(exc).__name__,
                )
        for index, (source, feed_item) in enumerate(pending_enrichment):
            self._fetch_and_refine(source, feed_item)
            if index + 1 < len(pending_enrichment) and self.article_delay_seconds > 0:
                if self.stop_event.wait(self.article_delay_seconds):
                    break
        return inserted

    def _save_discovered(
        self, source_id: int, item: dict[str, str], *, provider: str
    ) -> bool:
        article = fallback_article(item)
        article["account_name"] = item["account_name"]
        article["external_id"] = item.get("external_id", "")
        article["provider"] = provider
        article["source_verification"] = "verified"
        inserted, _reason = self.database.save_article(source_id, article)
        return inserted

    def import_wechat_url(self, value: str) -> str:
        """核验公开正文及发布账号，再进入现有处理流程。"""
        url = normalize_wechat_article_url(value)
        article = fetch_wechat_article(self.session, {"url": url})
        account = article["account_name"]
        source = self.source_for_account(account)
        if not source or not source.get("alert", True):
            raise RadarError("正文未能确认是启用的目标公众号")
        source_id = self.database.source_id(source["name"])
        existing = self.database.article_by_url(url)
        if existing:
            if existing["source_id"] != source_id:
                raise RadarError("链接已有记录与正文公众号冲突，需人工核对")
            if (
                existing["processing_state"] == PROCESSING_CLASSIFIED
                and existing["source_verification"] == "verified"
            ):
                return "exists"

        item = {
            "url": url,
            "title": article["title"],
            "published_at": article["published_at"],
            "summary": article["summary"],
            "account_name": account,
        }
        if not existing and not self._save_discovered(
            source_id, item, provider="wechat_manual"
        ):
            raise RadarError("导入链接已存在，请重试核验")
        if not self._fetch_and_refine(source, item, article=article):
            raise RadarError("文章已登记，正文处理待补偿")
        return "recovered" if existing else "imported"

    def _update_feed_metadata(
        self, existing: Any, feed_item: dict[str, str]
    ) -> None:
        """重复发现的文章只更新标题/摘要/发布时间（§5.3 不重复入库）。"""
        from contextlib import closing

        with closing(self.database.connect()) as connection:
            row = connection.execute(
                "SELECT title, summary, published_at FROM articles WHERE id = ?",
                (existing["id"],),
            ).fetchone()
            new_title = feed_item.get("title") or row["title"]
            new_summary = feed_item.get("summary") or row["summary"]
            new_published = feed_item.get("published_at") or row["published_at"]
            if (new_title, new_summary, new_published) != (
                row["title"],
                row["summary"],
                row["published_at"],
            ):
                connection.execute(
                    """
                    UPDATE articles
                    SET title = ?, summary = ?, published_at = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (new_title, new_summary, new_published, now_iso_utc(), existing["id"]),
                )
                connection.commit()

    def _maybe_alert(self, source: dict[str, Any], feed_item: dict[str, str]) -> None:
        if not source.get("alert", True):
            return
        from contextlib import closing

        with closing(self.database.connect()) as connection:
            row = connection.execute(
                "SELECT id, urgency, article_kind FROM articles WHERE normalized_url = ?",
                (feed_item["url"],),
            ).fetchone()
            if row:
                priority = "urgent" if row["urgency"] == "高" else "normal"
                _alert_id, created = self.database.queue_alert(
                    int(row["id"]),
                    event_type="discovery",
                    channel="internal",
                    priority=priority,
                    payload={"api_version": "mobile-api-v1"},
                )
                if created:
                    self.logger.info(
                        "发现新文章并加入提醒队列：%s｜%s",
                        source["name"],
                        feed_item["title"],
                    )

    def _fetch_and_refine(
        self,
        source: dict[str, Any],
        feed_item: dict[str, str],
        *,
        article: dict[str, Any] | None = None,
    ) -> bool:
        """补齐正文和分类；失败由数据库记录下轮退避时间。"""
        url = feed_item["url"]
        existing = self.database.article_by_url(url)
        previous_attempts = int(existing["parse_attempts"]) if existing else 0
        previous_layer = str(existing["screening_layer"] or "D") if existing else "D"
        attempt = previous_attempts + 1
        self.database.mark_fetching(url, attempt, self.body_parse_retries)
        try:
            if article is None:
                article = fetch_wechat_article(self.session, feed_item)
            if not article.get("account_name"):
                article["account_name"] = feed_item["account_name"]
            verification = verify_account(article["account_name"], source)
            qr_status = "missing"
            if existing and article.get("image_urls"):
                qr_status = self.media_processor.process_article_images(
                    int(existing["id"]),
                    list(article["image_urls"]),
                    source_verified=verification == "verified",
                )
            article["classification"] = refine_with_body(
                article.get("title", ""),
                article["classification"],
                article.get("content_text", ""),
                article.get("fields", {}),
                source_verified=verification == "verified",
                has_verified_qr=qr_status == "decoded",
            )
            assign_screening_layer(
                article["classification"], source_verified=verification == "verified"
            )
            fields = article.get("fields", {})
            article["event_fingerprint"] = event_fingerprint(
                article.get("title", ""), fields
            )
            self.database.update_article_details(url, article, verification)
            current = self.database.article_by_url(url)
            if current and verification == "verified" and self.ai_settings["mode"] in {
                "shadow",
                "enforce",
            }:
                self.database.enqueue_ai_review(
                    int(current["id"]),
                    prompt_version=AI_PROMPT_VERSION,
                    model=str(self.ai_settings["model"]),
                    mode=str(self.ai_settings["mode"]),
                )
            if (
                self.ai_settings["mode"] != "enforce"
                and current
                and previous_layer in {"C", "D"}
                and str(current["screening_layer"]) in {"A", "B"}
            ):
                self.database.queue_alert(
                    int(current["id"]),
                    event_type="classification_upgrade",
                    channel="internal",
                    priority="urgent" if current["screening_layer"] == "A" else "normal",
                    payload={"api_version": "mobile-api-v1"},
                )
            self.logger.info(
                "%s 正文解析完成：%s（%s）",
                source["name"],
                article.get("title", "")[:40],
                verification,
            )
            return True
        except Exception as exc:  # noqa: BLE001 单篇隔离
            delay_seconds = min(300, 15 * (2 ** max(0, attempt - 1)))
            next_retry_at = ""
            if attempt < self.body_parse_retries:
                next_retry_at = (
                    datetime.now(timezone.utc) + timedelta(seconds=delay_seconds)
                ).replace(microsecond=0).isoformat()
            self.database.mark_parse_failed(
                url,
                re_sanitize(str(exc)),
                next_retry_at,
                error_category=type(exc).__name__,
            )
            self.logger.warning(
                "%s 正文获取失败（累计 %d/%d 次）：%s，%s",
                source["name"],
                attempt,
                self.body_parse_retries,
                type(exc).__name__,
                f"下次重试 {next_retry_at}" if next_retry_at else "已达重试上限",
            )
            return False

    def _retry_pending_articles(self, limit: int = 10) -> int:
        retried = 0
        for row in self.database.pending_parse_articles(limit):
            source = self.source_by_name(str(row["source_name"]))
            if not source or not source.get("alert", True):
                continue
            feed_item = {
                "title": str(row["title"]),
                "url": str(row["normalized_url"]),
                "published_at": str(row["published_at"]),
                "summary": str(row["summary"]),
                "feed_content": "",
                "account_name": str(row["account_name"] or source["name"]),
                "external_id": str(row["external_id"]),
            }
            self._fetch_and_refine(source, feed_item)
            retried += 1
            if self.article_delay_seconds > 0 and self.stop_event.wait(
                self.article_delay_seconds
            ):
                break
        return retried

    # ---- 轮询循环 ----

    def poll_once(self) -> bool:
        """一轮同步；refresh_lock 防止重叠（手动刷新/定时轮询互斥）。"""
        if not self.poll_lock.acquire(blocking=False):
            return False
        self.last_cycle_started_at = now_iso_utc()
        self._persist_runtime("running")
        try:
            self.config = load_config(self.config_path)
            self.database.sync_sources(self.config["sources"])
            total = 0
            if self.feedwe_sources():
                if self.client is None:
                    if not self.feedwe_waiting_initialized:
                        self._mark_all_waiting("等待配置 FEEDWE_API_KEY")
                        self.feedwe_waiting_initialized = True
                    self.feedwe_consecutive_failures = 0
                    self.last_feedwe_error_class = ""
                elif time.monotonic() < self.feedwe_auth_retry_not_before:
                    pass
                else:
                    try:
                        total += self.sync_feedwe()
                        self.feedwe_consecutive_failures = 0
                        self.last_feedwe_error_class = ""
                        self.feedwe_auth_retry_not_before = 0.0
                        self.last_success_at = now_iso_utc()
                        self.logger.info("FeedWe 同步完成，新增 %d 篇", total)
                    except FeedWeAuthError as exc:
                        # 授权失效时进入10分钟冷却，避免每15秒请求和刷日志。
                        self.feedwe_consecutive_failures += 1
                        self.last_feedwe_error_class = "FeedWeAuthError"
                        self.feedwe_auth_retry_not_before = (
                            time.monotonic() + FEEDWE_AUTH_RETRY_SECONDS
                        )
                        self._mark_all_failures(str(exc))
                        self.logger.error("FeedWe 401：授权失效，10分钟后重试")
                    except Exception as exc:  # noqa: BLE001 来源级隔离
                        self.feedwe_consecutive_failures += 1
                        self.last_feedwe_error_class = type(exc).__name__
                        self._mark_all_failures(str(exc))
                        self.logger.error("FeedWe 同步失败：%s", type(exc).__name__)
            retried = self._retry_pending_articles()
            if retried:
                self.logger.info("正文补偿执行 %d 篇", retried)
            return True
        finally:
            self.last_cycle_finished_at = now_iso_utc()
            self._persist_runtime("idle")
            self.poll_lock.release()

    def _mark_all_failures(self, error: str) -> None:
        for source in self.feedwe_sources():
            self.database.mark_source_failure(source["name"], error)

    def _mark_all_waiting(self, reason: str) -> None:
        for source in self.feedwe_sources():
            self.database.mark_source_waiting(source["name"], reason)

    def run_forever(self) -> None:
        """轮询、跨进程刷新和心跳均由唯一collector串行执行。"""
        self.poll_once()
        next_poll = time.monotonic() + self.poll_interval_seconds()
        history_due = bool(
            self.client is not None
            and self.feedwe_sources()
            and self.config["feedwe"].get("history_backfill_size", 0)
        )
        history_not_before = max(
            time.monotonic() + MIN_FEEDWE_POLL_SECONDS,
            self.feedwe_auth_retry_not_before,
        )
        last_heartbeat = 0.0
        while not self.stop_event.is_set():
            now = time.monotonic()
            if now - last_heartbeat >= 5:
                self._persist_runtime("idle")
                last_heartbeat = now

            request = self.database.claim_control_request()
            if request:
                try:
                    success = self.poll_once()
                    self.database.finish_control_request(
                        int(request["id"]),
                        success=success,
                        result={"poll_executed": success},
                    )
                except Exception as exc:  # noqa: BLE001
                    self.database.finish_control_request(
                        int(request["id"]),
                        success=False,
                        error_class=type(exc).__name__,
                    )
                    self.logger.error("手动刷新失败：%s", type(exc).__name__)
                next_poll = time.monotonic() + self.poll_interval_seconds()
                continue

            if history_due and now >= history_not_before:
                try:
                    inserted = self.sync_feedwe(history=True)
                    self.feedwe_backfill_complete = True
                    self.logger.info("FeedWe 历史补漏完成，新增 %d 篇", inserted)
                except Exception as exc:  # noqa: BLE001
                    self.logger.error("FeedWe 历史补漏失败：%s", type(exc).__name__)
                history_due = False
                continue

            if now >= next_poll:
                self._monotonic_last_cycle = now
                self.poll_once()
                next_poll = time.monotonic() + self.poll_interval_seconds()
                continue

            self.stop_event.wait(min(1.0, max(0.05, next_poll - now)))

    def poll_interval_seconds(self) -> int:
        return int(self.config["feedwe"].get("poll_interval_seconds", 15))

    def request_poll(self) -> bool:
        """测试/命令行兼容入口；生产Web通过control_requests请求。"""
        self.database.create_control_request("refresh")
        return True

    def shutdown(self) -> None:
        self.stop_event.set()
        self._persist_runtime("stopping")
        close_session = getattr(self.session, "close", None)
        if close_session:
            close_session()

    def health(self) -> dict[str, Any]:
        counts = self.database.counts_by_state()
        return {
            "status": "ok" if self.database.is_healthy() else "error",
            "database": self.database.is_healthy(),
            "schema_version": self.database.schema_version(),
            "collector_last_started_at": self.last_cycle_started_at,
            "collector_last_finished_at": self.last_cycle_finished_at,
            "collector_last_success_at": self.last_success_at,
            "feedwe_consecutive_failures": self.feedwe_consecutive_failures,
            "feedwe_last_error_class": self.last_feedwe_error_class,
            "feedwe_key_configured": bool(get_feedwe_api_key()),
            "poll_interval_seconds": self.poll_interval_seconds(),
            "feedwe_backfill_complete": self.feedwe_backfill_complete,
            "last_target_discovery_at": self.database.latest_discovery_at(),
            "awaiting_parse": counts.get("DISCOVERED", 0) + counts.get("FETCHING", 0),
            "parse_failed": counts.get("PARSE_FAILED", 0),
            "classified": counts.get("CLASSIFIED", 0),
            "total_articles": sum(counts.values()),
        }

    def _persist_runtime(self, status: str) -> None:
        self.database.write_collector_runtime(
            status=status,
            last_cycle_started_at=self.last_cycle_started_at,
            last_cycle_finished_at=self.last_cycle_finished_at,
            last_success_at=self.last_success_at,
            feedwe_consecutive_failures=self.feedwe_consecutive_failures,
            last_error_class=self.last_feedwe_error_class,
            version=RADAR_VERSION,
        )


def re_sanitize(value: str) -> str:
    import re

    return re.sub(r"https?://\S+", "[URL]", str(value))[:300]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="雷达唯一采集进程")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH))
    parser.add_argument("--log", default=str(DEFAULT_LOG_PATH))
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--once", action="store_true", help="只执行一轮后退出")
    action.add_argument("--import-url", metavar="URL", help="导入一篇已知链接的公众号文章")
    args = parser.parse_args(argv)

    build_logger(Path(args.log))
    lock = InstanceLock(Path(args.db).parent / LOCK_FILENAME)
    if not lock.acquire():
        logger.error("已有采集进程在运行（%s），退出", lock.lock_path)
        return 1
    try:
        collector = Collector(
            config_path=Path(args.config),
            db_path=Path(args.db),
            log_path=Path(args.log),
        )
        if args.import_url is not None:
            result = collector.import_wechat_url(args.import_url)
            logger.info(
                "手工导入：%s",
                {"imported": "已入库", "recovered": "已补齐正文", "exists": "已存在"}[result],
            )
        elif args.once:
            collector.poll_once()
        else:
            collector.run_forever()
    except RadarError as exc:
        logger.error("采集操作失败：%s", exc)
        return 1
    finally:
        lock.release()
    return 0


if __name__ == "__main__":
    sys.exit(main())
