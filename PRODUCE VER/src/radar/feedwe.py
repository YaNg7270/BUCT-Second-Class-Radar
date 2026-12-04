# -*- coding: utf-8 -*-
"""FeedWe 客户端（指导书 §5.1、§5.2）。

- 15 秒轮询下限、单实例采集（Gunicorn worker 中禁止创建）。
- 429：读取服务端消息，指数退避，不并发重试。
- 401：密钥无效 → 立即抛 FeedWeAuthError（健康告警，不无限重试）。
- 网络超时：有限重试（REQUEST_RETRIES）。
- `x-api-key` 只发送给 FeedWe 地址；日志不记录响应正文与密钥。
"""

from __future__ import annotations

import json
import logging
import re
import ssl
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import requests
from requests.adapters import HTTPAdapter

from . import FeedWeAuthError, RadarError
from .config import (
    BEIJING_TZ,
    FEEDWE_HISTORY_URL,
    FEEDWE_TODAY_URL,
    REQUEST_RETRIES,
    REQUEST_TIMEOUT_SECONDS,
    UTC_TZ,
)

logger = logging.getLogger("radar.feedwe")

_FEEDWE_DATETIME_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M")


class FeedWeTLSAdapter(HTTPAdapter):
    """兼容会在 TLS 关闭阶段省略 close_notify 的 FeedWe 服务端。"""

    def init_poolmanager(
        self,
        connections: int,
        maxsize: int,
        block: bool = False,
        **pool_kwargs: Any,
    ) -> None:
        context = ssl.create_default_context()
        if hasattr(ssl, "OP_IGNORE_UNEXPECTED_EOF"):
            context.options |= ssl.OP_IGNORE_UNEXPECTED_EOF
        pool_kwargs["ssl_context"] = context
        super().init_poolmanager(
            connections, maxsize, block=block, **pool_kwargs
        )


def build_http_session() -> requests.Session:
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 Chrome/124.0 Safari/537.36"
            )
        }
    )
    session.mount("https://feedwe.cloud/", FeedWeTLSAdapter())
    return session


def parse_feedwe_datetime(value: str) -> str:
    """FeedWe 时间（北京时间，无时区）→ UTC ISO；解析失败返回空串。"""
    value = (value or "").strip()
    if not value:
        return ""
    parsed: datetime | None = None
    for fmt in _FEEDWE_DATETIME_FORMATS:
        try:
            parsed = datetime.strptime(value, fmt)
            break
        except ValueError:
            continue
    if parsed is None:
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return ""
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=BEIJING_TZ)
    return parsed.astimezone(UTC_TZ).replace(microsecond=0).isoformat()


def _feedwe_articles(payload: Any) -> list[Any]:
    if not isinstance(payload, dict) or not isinstance(payload.get("articles"), list):
        raise RadarError("FeedWe 返回格式无效")
    return payload["articles"]


def parse_feedwe_payload(payload: Any) -> list[dict[str, str]]:
    """FeedWe JSON → 规范化文章列表（与 DEMO 基线同构）。"""
    result: list[dict[str, str]] = []
    for item in _feedwe_articles(payload):
        if not isinstance(item, dict):
            continue
        from .article import normalize_url

        url = normalize_url(str(item.get("url", "")))
        account_name = str(item.get("accountName", "")).strip()
        if not url or not account_name:
            continue
        from .article import clean_text

        title = clean_text(str(item.get("title", ""))) or "无标题"
        result.append(
            {
                "external_id": str(item.get("id", "")).strip(),
                "title": title,
                "url": url,
                "published_at": parse_feedwe_datetime(
                    str(item.get("publishDate", ""))
                ),
                "summary": "",
                "feed_content": title,
                "account_name": account_name,
            }
        )
    return result


class FeedWeClient:
    """FeedWe 只读客户端：轮询今日文章、一次性历史回填。"""

    def __init__(
        self,
        api_key: str,
        session: requests.Session | None = None,
    ) -> None:
        if not api_key.strip():
            raise RadarError("未配置 FEEDWE_API_KEY（只从环境变量读取）")
        self.api_key = api_key
        self.session = session or build_http_session()

    def discover_today(self) -> list[dict[str, str]]:
        return parse_feedwe_payload(self.fetch_today())

    def discover_history(self, page_size: int) -> list[dict[str, str]]:
        return parse_feedwe_payload(self.fetch_history_paged(page_size))

    def fetch_today(self) -> Any:
        return self._get_json(FEEDWE_TODAY_URL)

    def fetch_history(self, size: int) -> Any:
        from urllib.parse import urlencode

        if size <= 0:
            return {"articles": []}
        url = f"{FEEDWE_HISTORY_URL}?{urlencode({'begin': 0, 'size': size})}"
        return self._get_json(url)

    def fetch_history_paged(self, size: int = 50, max_pages: int = 4) -> Any:
        """§3.4：历史回填跨页抓取，本地按允许列表过滤 + 显式页数上限。

        控制账号（如央视新闻）会灌满最近一页，必须翻页才能到达目标账号
        的文章；翻页上限防止无界拉取。
        """
        from urllib.parse import urlencode

        if size <= 0 or max_pages <= 0:
            return {"articles": []}
        articles: list[Any] = []
        for page in range(max_pages):
            begin = page * size
            url = f"{FEEDWE_HISTORY_URL}?{urlencode({'begin': begin, 'size': size})}"
            items = _feedwe_articles(self._get_json(url))
            articles.extend(items)
            if len(items) < size:
                break  # 不足一页 → 已到尾部
        return {"articles": articles}

    def _get_json(self, url: str) -> Any:
        """§5.2：429 指数退避、401 立即告警、网络错误有限重试。"""
        backoff_seconds = 2.0
        last_error: Exception | None = None
        for attempt in range(REQUEST_RETRIES + 1):
            try:
                response = self.session.get(
                    url,
                    timeout=REQUEST_TIMEOUT_SECONDS,
                    headers={"x-api-key": self.api_key},
                    allow_redirects=False,
                )
            except requests.RequestException as exc:
                last_error = exc
                logger.warning(
                    "FeedWe 网络错误（第 %d 次）：%s",
                    attempt + 1,
                    type(exc).__name__,
                )
                if attempt < REQUEST_RETRIES:
                    time.sleep(1 + attempt * 2)
                continue

            if response.status_code == 401:
                raise FeedWeAuthError("FeedWe 401：API 密钥无效，请立即轮换并告警")
            if response.status_code == 429:
                retry_after = response.headers.get("Retry-After")
                try:
                    wait = max(backoff_seconds, float(retry_after or 0))
                except ValueError:
                    wait = backoff_seconds
                logger.warning(
                    "FeedWe 429 限频，%ds 后重试（第 %d/%d 次）",
                    wait,
                    attempt + 1,
                    REQUEST_RETRIES + 1,
                )
                if attempt < REQUEST_RETRIES:
                    time.sleep(wait)
                    backoff_seconds *= 2
                    continue
                raise RadarError("FeedWe 429 限频：重试次数耗尽") from None
            if response.status_code >= 300:
                # 不记录响应正文（§8.2 日志红线）
                raise RadarError(
                    f"FeedWe HTTP {response.status_code}（不记录响应正文）"
                )
            try:
                return json.loads(response.content.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                last_error = exc
                if attempt < REQUEST_RETRIES:
                    time.sleep(1 + attempt * 2)
                continue
        raise RadarError(
            f"FeedWe 请求失败：{type(last_error).__name__}"
        ) from last_error

    def close(self) -> None:
        close = getattr(self.session, "close", None)
        if close:
            close()
