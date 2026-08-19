from __future__ import annotations

import argparse
import calendar
import hashlib
import html
import json
import logging
import os
import re
import shutil
import sqlite3
import ssl
import threading
import time
import webbrowser
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import feedparser
import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter


BASE_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = BASE_DIR / "config.json"
EXAMPLE_CONFIG_PATH = BASE_DIR / "config.example.json"
DEFAULT_DB_PATH = BASE_DIR / "data" / "radar.db"
DEFAULT_LOG_PATH = BASE_DIR / "logs" / "radar.log"

REQUEST_TIMEOUT_SECONDS = 15
REQUEST_RETRIES = 2
DEFAULT_ARTICLE_DELAY_SECONDS = 1.0
FEEDWE_TODAY_URL = "https://feedwe.cloud/api/v1/articles/today"
FEEDWE_HISTORY_URL = "https://feedwe.cloud/api/v1/articles/history"
MIN_FEEDWE_POLL_SECONDS = 11

TRACKING_QUERY_KEYS = {
    "scene",
    "sessionid",
    "clicktime",
    "enterid",
    "ascene",
    "subscene",
    "pass_ticket",
    "wx_header",
    "from",
    "isappinstalled",
    "source",
}

POSITIVE_KEYWORDS = (
    "报名",
    "招募",
    "讲座",
    "竞赛",
    "比赛",
    "志愿",
    "实践",
    "活动",
    "培训",
    "观众",
    "参赛",
    "参与",
    "截止",
    "宣讲",
    "征集",
    "工作坊",
    "沙龙",
)

ACTION_KEYWORDS = (
    "报名",
    "招募",
    "征集",
    "参与",
    "参赛",
    "观众",
    "截止",
    "工作坊",
    "沙龙",
    "讲座",
)

RESULT_KEYWORDS = ("喜报", "获奖", "结果", "公示", "回顾", "圆满结束", "顺利举办")

DIMENSION_KEYWORDS = {
    "德": ("团日", "党团", "思政", "青年大学习", "主题教育", "公益"),
    "智": ("学术", "讲座", "竞赛", "科创", "创新", "创业", "论文"),
    "体": ("体育", "运动", "健康", "心理", "跑步", "篮球", "足球"),
    "美": ("美育", "艺术", "文化", "音乐", "书画", "观展", "摄影"),
    "劳": ("劳动", "志愿", "实践", "服务", "社会实践", "宿舍卫生"),
}

DISCLAIMER = "二课类别仅为程序候选，以学校或学院最终认定为准。"


class RadarError(RuntimeError):
    pass


class FeedWeTLSAdapter(HTTPAdapter):
    """兼容会在TLS关闭阶段省略close_notify的FeedWe服务端。"""

    def init_poolmanager(self, connections: int, maxsize: int, block: bool = False, **pool_kwargs: Any) -> None:
        context = ssl.create_default_context()
        if hasattr(ssl, "OP_IGNORE_UNEXPECTED_EOF"):
            context.options |= ssl.OP_IGNORE_UNEXPECTED_EOF
        pool_kwargs["ssl_context"] = context
        super().init_poolmanager(connections, maxsize, block=block, **pool_kwargs)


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


def now_iso() -> str:
    return datetime.now().astimezone().replace(microsecond=0).isoformat()


def ensure_config(config_path: Path = DEFAULT_CONFIG_PATH) -> bool:
    if config_path.exists():
        return False
    if not EXAMPLE_CONFIG_PATH.exists():
        raise RadarError(f"缺少配置模板：{EXAMPLE_CONFIG_PATH}")
    shutil.copyfile(EXAMPLE_CONFIG_PATH, config_path)
    return True


def load_config(config_path: Path = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise RadarError(f"配置文件不存在：{config_path}") from exc
    except json.JSONDecodeError as exc:
        raise RadarError(f"config.json 格式错误：第 {exc.lineno} 行，第 {exc.colno} 列") from exc

    if config.get("host") != "127.0.0.1":
        raise RadarError("为保证本地安全，host 必须是 127.0.0.1")
    if not isinstance(config.get("sources"), list) or not config["sources"]:
        raise RadarError("config.json 必须包含非空 sources 数组")
    for source in config["sources"]:
        if not source.get("name"):
            raise RadarError("每个来源必须设置 name")
        source.setdefault("aliases", [source["name"]])
        source.setdefault("rss_url", "")
        source.setdefault("enabled", True)
        source.setdefault("provider", "rss")
        source.setdefault("alert", True)
        if source["provider"] not in {"rss", "feedwe"}:
            raise RadarError(f"来源 {source['name']} 的 provider 只能是 rss 或 feedwe")
    config.setdefault("poll_interval_minutes", 10)
    feedwe = config.setdefault("feedwe", {})
    feedwe.setdefault("enabled", False)
    feedwe["poll_interval_seconds"] = max(
        MIN_FEEDWE_POLL_SECONDS,
        int(feedwe.get("poll_interval_seconds", 15)),
    )
    feedwe["history_backfill_size"] = max(0, min(int(feedwe.get("history_backfill_size", 50)), 100))
    config.setdefault("port", 8765)
    return config


def get_feedwe_api_key() -> str:
    key = os.environ.get("FEEDWE_API_KEY", "").strip()
    if key or os.name != "nt":
        return key
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as registry_key:
            value, _ = winreg.QueryValueEx(registry_key, "FEEDWE_API_KEY")
        return str(value).strip()
    except (FileNotFoundError, OSError):
        return ""


def build_logger(log_path: Path = DEFAULT_LOG_PATH) -> logging.Logger:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(f"second_class_radar.{log_path}")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if logger.handlers:
        return logger
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setFormatter(formatter)
    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    logger.addHandler(console_handler)
    return logger


def normalize_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return url
    query = parse_qs(parsed.query, keep_blank_values=True)
    cleaned: list[tuple[str, str]] = []
    for key, values in query.items():
        lower_key = key.lower()
        if lower_key.startswith("utm_") or lower_key in TRACKING_QUERY_KEYS:
            continue
        for value in values:
            cleaned.append((key, value))
    cleaned.sort()
    return urlunparse(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            parsed.path.rstrip("/") or "/",
            "",
            urlencode(cleaned, doseq=True),
            "",
        )
    )


def clean_text(value: str) -> str:
    soup = BeautifulSoup(value or "", "html.parser")
    text = soup.get_text("\n", strip=True)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def compact_text(value: str, limit: int = 240) -> str:
    text = re.sub(r"\s+", " ", clean_text(value))
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def normalize_account_name(value: str) -> str:
    return re.sub(r"[\s·•—_-]+", "", (value or "")).casefold()


def verify_account(account_name: str, source: dict[str, Any]) -> str:
    if not account_name.strip():
        return "unverified"
    expected = {normalize_account_name(source["name"])}
    expected.update(normalize_account_name(item) for item in source.get("aliases", []))
    return "verified" if normalize_account_name(account_name) in expected else "conflict"


def parse_feed_datetime(entry: Any) -> str:
    for field in ("published_parsed", "updated_parsed", "created_parsed"):
        value = entry.get(field)
        if value:
            timestamp = calendar.timegm(value)
            return datetime.fromtimestamp(timestamp, timezone.utc).astimezone().replace(microsecond=0).isoformat()
    for field in ("published", "updated", "created"):
        raw = entry.get(field)
        if raw:
            try:
                parsed = parsedate_to_datetime(raw)
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                return parsed.astimezone().replace(microsecond=0).isoformat()
            except (TypeError, ValueError, OverflowError):
                continue
    return ""


def parse_feed_bytes(content: bytes) -> list[dict[str, str]]:
    parsed = feedparser.parse(content)
    if parsed.bozo and not parsed.entries:
        raise RadarError(f"RSS 解析失败：{parsed.bozo_exception}")
    if not parsed.entries:
        raise RadarError("RSS 没有返回任何文章")

    result: list[dict[str, str]] = []
    for entry in parsed.entries:
        link = normalize_url(entry.get("link", ""))
        if not link:
            continue
        content_html = ""
        if entry.get("content"):
            content_html = entry["content"][0].get("value", "")
        summary_html = entry.get("summary", "") or entry.get("description", "")
        result.append(
            {
                "title": clean_text(entry.get("title", "")),
                "url": link,
                "published_at": parse_feed_datetime(entry),
                "summary": compact_text(summary_html),
                "feed_content": clean_text(content_html or summary_html),
            }
        )
    if not result:
        raise RadarError("RSS 条目均缺少有效链接")
    return result


def parse_feedwe_datetime(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return ""
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.now().astimezone().tzinfo)
    return parsed.astimezone().replace(microsecond=0).isoformat()


def parse_feedwe_payload(payload: Any) -> list[dict[str, str]]:
    if not isinstance(payload, dict) or not isinstance(payload.get("articles"), list):
        raise RadarError("FeedWe 返回格式无效")
    result: list[dict[str, str]] = []
    for item in payload["articles"]:
        if not isinstance(item, dict):
            continue
        url = normalize_url(str(item.get("url", "")))
        account_name = str(item.get("accountName", "")).strip()
        if not url or not account_name:
            continue
        title = clean_text(str(item.get("title", ""))) or "无标题"
        result.append(
            {
                "external_id": str(item.get("id", "")).strip(),
                "title": title,
                "url": url,
                "published_at": parse_feedwe_datetime(str(item.get("publishDate", ""))),
                "summary": "",
                "feed_content": title,
                "account_name": account_name,
            }
        )
    return result


def first_meta(soup: BeautifulSoup, *, property_name: str = "", name: str = "") -> str:
    attrs: dict[str, str] = {}
    if property_name:
        attrs["property"] = property_name
    if name:
        attrs["name"] = name
    tag = soup.find("meta", attrs=attrs)
    return tag.get("content", "").strip() if tag else ""


def extract_account_name(soup: BeautifulSoup, raw_html: str) -> str:
    selectors = ("#js_name", ".account_nickname", ".rich_media_meta_nickname")
    for selector in selectors:
        element = soup.select_one(selector)
        if element:
            value = element.get_text(" ", strip=True)
            if value:
                return value
    patterns = (
        r"nickname\s*=\s*['\"]([^'\"]+)['\"]",
        r'"nickname"\s*:\s*"([^"]+)"',
        r"nickname\s*=\s*htmlDecode\(['\"]([^'\"]+)['\"]\)",
    )
    for pattern in patterns:
        match = re.search(pattern, raw_html)
        if match:
            return html.unescape(match.group(1)).strip()
    return ""


def extract_signup_url(soup: BeautifulSoup, content_text: str) -> str:
    for link in soup.select("#js_content a[href], a[href]"):
        href = normalize_url(link.get("href", ""))
        label = link.get_text(" ", strip=True)
        if href.startswith(("http://", "https://")) and any(
            keyword in label for keyword in ("报名", "填写", "问卷", "申请", "参与")
        ):
            return href
    for match in re.findall(r"https?://[^\s<>\]\[\"']+", content_text):
        cleaned = normalize_url(match.rstrip("。，；;）)"))
        if cleaned and "mp.weixin.qq.com" not in cleaned:
            return cleaned
    return ""


DATE_FRAGMENT = r"(?:20\d{2}[年./-])?\d{1,2}[月./-]\d{1,2}日?(?:\s*(?:上午|下午|晚上)?\s*\d{1,2}(?:[:：]\d{2})?)?"


def extract_labeled_value(text: str, labels: tuple[str, ...], value_pattern: str) -> str:
    label_pattern = "|".join(re.escape(label) for label in labels)
    match = re.search(
        rf"(?:^|[\n。；;])\s*(?:{label_pattern})\s*[:：]?\s*({value_pattern})",
        text,
        re.IGNORECASE | re.MULTILINE,
    )
    return re.sub(r"\s+", " ", match.group(1)).strip() if match else ""


def extract_fields(content_text: str, soup: BeautifulSoup | None = None) -> dict[str, str]:
    activity_time = extract_labeled_value(
        content_text,
        ("活动时间", "讲座时间", "比赛时间", "培训时间", "时间"),
        DATE_FRAGMENT,
    )
    deadline = extract_labeled_value(
        content_text,
        ("报名截止时间", "报名截止", "截止时间", "截止日期"),
        DATE_FRAGMENT,
    )
    location = extract_labeled_value(
        content_text,
        ("活动地点", "讲座地点", "比赛地点", "地点"),
        r"[^\n。；;]{2,60}",
    )
    signup_url = extract_signup_url(soup, content_text) if soup else ""
    return {
        "activity_time": activity_time,
        "deadline": deadline,
        "location": location,
        "signup_url": signup_url,
    }


def parse_explicit_future(value: str, reference: datetime | None = None) -> bool:
    if not value or not re.search(r"20\d{2}", value):
        return False
    reference = reference or datetime.now().astimezone()
    match = re.search(r"(20\d{2})[年./-](\d{1,2})[月./-](\d{1,2})", value)
    if not match:
        return False
    try:
        candidate = datetime(int(match.group(1)), int(match.group(2)), int(match.group(3)), tzinfo=reference.tzinfo)
    except ValueError:
        return False
    return candidate.date() >= reference.date()


def classify_article(title: str, content_text: str, fields: dict[str, str]) -> tuple[str, list[str]]:
    text = f"{title}\n{content_text}"
    has_positive = any(keyword in text for keyword in POSITIVE_KEYWORDS)
    has_action = any(keyword in text for keyword in ACTION_KEYWORDS)
    has_result = any(keyword in text for keyword in RESULT_KEYWORDS)
    has_explicit_future = parse_explicit_future(fields.get("activity_time", "")) or parse_explicit_future(
        fields.get("deadline", "")
    )

    if has_result and not has_action and not has_explicit_future:
        article_kind = "新闻/结果"
    elif has_positive or has_explicit_future or bool(fields.get("deadline")):
        article_kind = "活动候选"
    else:
        article_kind = "普通文章"

    dimensions = [
        dimension
        for dimension, keywords in DIMENSION_KEYWORDS.items()
        if any(keyword in text for keyword in keywords)
    ]
    return article_kind, dimensions


def parse_wechat_article(raw_html: str, feed_item: dict[str, str]) -> dict[str, Any]:
    soup = BeautifulSoup(raw_html, "html.parser")
    title = first_meta(soup, property_name="og:title")
    if not title:
        title_element = soup.select_one("#activity-name, .rich_media_title")
        title = title_element.get_text(" ", strip=True) if title_element else feed_item.get("title", "")
    summary = first_meta(soup, property_name="og:description") or feed_item.get("summary", "")
    content_element = soup.select_one("#js_content")
    content_text = (
        content_element.get_text("\n", strip=True)
        if content_element
        else feed_item.get("feed_content", "") or clean_text(summary)
    )
    account_name = extract_account_name(soup, raw_html)
    canonical_url = first_meta(soup, property_name="og:url") or feed_item["url"]
    fields = extract_fields(content_text, soup)
    article_kind, dimensions = classify_article(title, content_text, fields)
    return {
        "title": title.strip() or feed_item.get("title", "无标题"),
        "url": normalize_url(canonical_url),
        "published_at": feed_item.get("published_at", ""),
        "summary": compact_text(summary or content_text),
        "content_text": content_text,
        "account_name": account_name,
        "article_kind": article_kind,
        "dimensions": dimensions,
        **fields,
    }


def fallback_article(feed_item: dict[str, str]) -> dict[str, Any]:
    content_text = feed_item.get("feed_content", "") or feed_item.get("summary", "")
    fields = extract_fields(content_text)
    article_kind, dimensions = classify_article(feed_item.get("title", ""), content_text, fields)
    return {
        "title": feed_item.get("title", "无标题"),
        "url": feed_item["url"],
        "published_at": feed_item.get("published_at", ""),
        "summary": feed_item.get("summary", ""),
        "content_text": content_text,
        "account_name": "",
        "article_kind": article_kind,
        "dimensions": dimensions,
        **fields,
    }


class Database:
    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def initialize(self) -> None:
        with closing(self.connect()) as connection, connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS sources (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    rss_url TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    last_success_at TEXT NOT NULL DEFAULT '',
                    last_check_at TEXT NOT NULL DEFAULT '',
                    consecutive_failures INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS articles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_id INTEGER NOT NULL REFERENCES sources(id),
                    title TEXT NOT NULL,
                    url TEXT NOT NULL UNIQUE,
                    published_at TEXT NOT NULL DEFAULT '',
                    discovered_at TEXT NOT NULL,
                    summary TEXT NOT NULL DEFAULT '',
                    content_text TEXT NOT NULL DEFAULT '',
                    content_hash TEXT NOT NULL,
                    account_name TEXT NOT NULL DEFAULT '',
                    source_verification TEXT NOT NULL,
                    article_kind TEXT NOT NULL,
                    activity_time TEXT NOT NULL DEFAULT '',
                    deadline TEXT NOT NULL DEFAULT '',
                    location TEXT NOT NULL DEFAULT '',
                    signup_url TEXT NOT NULL DEFAULT '',
                    dimensions TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_articles_source ON articles(source_id);
                CREATE INDEX IF NOT EXISTS idx_articles_discovered ON articles(discovered_at DESC);
                CREATE INDEX IF NOT EXISTS idx_articles_kind ON articles(article_kind);
                CREATE INDEX IF NOT EXISTS idx_articles_hash ON articles(source_id, content_hash);
                """
            )

    def sync_sources(self, sources: list[dict[str, Any]]) -> None:
        with closing(self.connect()) as connection, connection:
            for source in sources:
                connection.execute(
                    """
                    INSERT INTO sources(name, rss_url, enabled)
                    VALUES (?, ?, ?)
                    ON CONFLICT(name) DO UPDATE SET
                        rss_url = excluded.rss_url,
                        enabled = excluded.enabled
                    """,
                    (source["name"], source.get("rss_url", "").strip(), int(bool(source.get("enabled", True)))),
                )

    def source_id(self, name: str) -> int:
        with closing(self.connect()) as connection, connection:
            row = connection.execute("SELECT id FROM sources WHERE name = ?", (name,)).fetchone()
        if not row:
            raise RadarError(f"数据库中找不到来源：{name}")
        return int(row["id"])

    def article_by_url(self, url: str) -> sqlite3.Row | None:
        with closing(self.connect()) as connection, connection:
            return connection.execute("SELECT * FROM articles WHERE url = ?", (url,)).fetchone()

    def update_feed_metadata(self, url: str, title: str, summary: str, published_at: str) -> None:
        with closing(self.connect()) as connection, connection:
            row = connection.execute(
                "SELECT title, summary, published_at FROM articles WHERE url = ?", (url,)
            ).fetchone()
            if not row:
                return
            new_title = title or row["title"]
            new_summary = summary or row["summary"]
            new_published = published_at or row["published_at"]
            if (new_title, new_summary, new_published) != (
                row["title"],
                row["summary"],
                row["published_at"],
            ):
                connection.execute(
                    """
                    UPDATE articles
                    SET title = ?, summary = ?, published_at = ?, updated_at = ?
                    WHERE url = ?
                    """,
                    (new_title, new_summary, new_published, now_iso(), url),
                )

    def update_article_details(self, url: str, article: dict[str, Any], verification: str) -> None:
        content_hash = hashlib.sha256(article.get("content_text", "").encode("utf-8")).hexdigest()
        with closing(self.connect()) as connection, connection:
            connection.execute(
                """
                UPDATE articles
                SET title = ?, published_at = COALESCE(NULLIF(?, ''), published_at),
                    summary = ?, content_text = ?, content_hash = ?, account_name = ?,
                    source_verification = ?, article_kind = ?, activity_time = ?,
                    deadline = ?, location = ?, signup_url = ?, dimensions = ?, updated_at = ?
                WHERE url = ?
                """,
                (
                    article["title"],
                    article.get("published_at", ""),
                    article.get("summary", ""),
                    article.get("content_text", ""),
                    content_hash,
                    article.get("account_name", ""),
                    verification,
                    article["article_kind"],
                    article.get("activity_time", ""),
                    article.get("deadline", ""),
                    article.get("location", ""),
                    article.get("signup_url", ""),
                    json.dumps(article.get("dimensions", []), ensure_ascii=False),
                    now_iso(),
                    url,
                ),
            )

    def save_article(self, source_id: int, article: dict[str, Any], verification: str) -> bool:
        content_hash = hashlib.sha256(article.get("content_text", "").encode("utf-8")).hexdigest()
        timestamp = now_iso()
        with closing(self.connect()) as connection, connection:
            duplicate = connection.execute(
                "SELECT id FROM articles WHERE url = ? OR (source_id = ? AND content_hash = ?)",
                (article["url"], source_id, content_hash),
            ).fetchone()
            if duplicate:
                return False
            connection.execute(
                """
                INSERT INTO articles(
                    source_id, title, url, published_at, discovered_at, summary,
                    content_text, content_hash, account_name, source_verification,
                    article_kind, activity_time, deadline, location, signup_url,
                    dimensions, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source_id,
                    article["title"],
                    article["url"],
                    article.get("published_at", ""),
                    timestamp,
                    article.get("summary", ""),
                    article.get("content_text", ""),
                    content_hash,
                    article.get("account_name", ""),
                    verification,
                    article["article_kind"],
                    article.get("activity_time", ""),
                    article.get("deadline", ""),
                    article.get("location", ""),
                    article.get("signup_url", ""),
                    json.dumps(article.get("dimensions", []), ensure_ascii=False),
                    timestamp,
                    timestamp,
                ),
            )
        return True

    def mark_source_check(self, name: str) -> None:
        with closing(self.connect()) as connection, connection:
            connection.execute("UPDATE sources SET last_check_at = ? WHERE name = ?", (now_iso(), name))

    def mark_source_success(self, name: str) -> None:
        timestamp = now_iso()
        with closing(self.connect()) as connection, connection:
            connection.execute(
                """
                UPDATE sources
                SET last_check_at = ?, last_success_at = ?, consecutive_failures = 0, last_error = ''
                WHERE name = ?
                """,
                (timestamp, timestamp, name),
            )

    def mark_source_failure(self, name: str, error: str) -> None:
        safe_error = re.sub(r"https?://\S+", "[URL]", str(error))[:300]
        with closing(self.connect()) as connection, connection:
            connection.execute(
                """
                UPDATE sources
                SET last_check_at = ?, consecutive_failures = consecutive_failures + 1, last_error = ?
                WHERE name = ?
                """,
                (now_iso(), safe_error, name),
            )

    def status(self) -> list[dict[str, Any]]:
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
                state = "已停用"
            elif not item["rss_url"]:
                state = "等待配置"
            elif item["consecutive_failures"] >= 3:
                state = "来源异常"
            elif item["consecutive_failures"] > 0:
                state = "同步失败"
            elif item["last_success_at"]:
                state = "正常"
            else:
                state = "等待首次同步"
            item["state"] = state
            result.append(item)
        return result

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

    def is_healthy(self) -> bool:
        try:
            with closing(self.connect()) as connection, connection:
                connection.execute("SELECT 1").fetchone()
            return True
        except sqlite3.Error:
            return False


def parse_stored_datetime(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def serialize_article(row: dict[str, Any]) -> dict[str, Any]:
    try:
        row["dimensions"] = json.loads(row.get("dimensions") or "[]")
    except json.JSONDecodeError:
        row["dimensions"] = []
    discovered = parse_stored_datetime(row.get("discovered_at", ""))
    published = parse_stored_datetime(row.get("published_at", ""))
    now = datetime.now().astimezone()
    row["discovered_within_24h"] = bool(discovered and now - discovered <= timedelta(hours=24))
    row["discovery_delay_seconds"] = (
        max(0, int((discovered - published).total_seconds()))
        if discovered and published
        else None
    )
    deadline_value = row.get("deadline", "")
    row["deadline_soon"] = False
    if re.search(r"20\d{2}", deadline_value):
        match = re.search(r"(20\d{2})[年./-](\d{1,2})[月./-](\d{1,2})", deadline_value)
        if match:
            try:
                deadline_date = datetime(
                    int(match.group(1)), int(match.group(2)), int(match.group(3)), tzinfo=now.tzinfo
                )
                row["deadline_soon"] = timedelta(0) <= deadline_date - now <= timedelta(hours=48)
            except ValueError:
                pass
    return row


@dataclass
class FetchResult:
    content: bytes
    url: str


class RadarApp:
    def __init__(
        self,
        config_path: Path = DEFAULT_CONFIG_PATH,
        db_path: Path = DEFAULT_DB_PATH,
        log_path: Path = DEFAULT_LOG_PATH,
        *,
        article_delay_seconds: float = DEFAULT_ARTICLE_DELAY_SECONDS,
        session: requests.Session | None = None,
    ):
        self.config_path = config_path
        self.config = load_config(config_path)
        self.database = Database(db_path)
        self.database.initialize()
        self.database.sync_sources(self.config["sources"])
        self.logger = build_logger(log_path)
        self.article_delay_seconds = article_delay_seconds
        self.session = session or build_http_session()
        if session is not None:
            self.session.headers.update(
                {
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 Chrome/124.0 Safari/537.36"
                    )
                }
            )
        self.stop_event = threading.Event()
        self.refresh_lock = threading.Lock()
        self.worker_thread: threading.Thread | None = None
        self.last_cycle_started_at = ""
        self.last_cycle_finished_at = ""
        self.feedwe_backfill_complete = False

    def reload_config(self) -> None:
        self.config = load_config(self.config_path)
        self.database.sync_sources(self.config["sources"])

    def fetch(self, url: str) -> FetchResult:
        last_error: Exception | None = None
        for attempt in range(REQUEST_RETRIES + 1):
            try:
                response = self.session.get(url, timeout=REQUEST_TIMEOUT_SECONDS)
                response.raise_for_status()
                return FetchResult(response.content, response.url)
            except requests.RequestException as exc:
                last_error = exc
                if attempt < REQUEST_RETRIES:
                    time.sleep(1 + attempt * 2)
        raise RadarError(f"网络请求失败：{type(last_error).__name__}") from last_error

    def fetch_feedwe_json(self, url: str) -> Any:
        api_key = get_feedwe_api_key()
        if not api_key:
            raise RadarError("未配置 FEEDWE_API_KEY")
        last_error: Exception | None = None
        for attempt in range(REQUEST_RETRIES + 1):
            try:
                response = self.session.get(
                    url,
                    timeout=REQUEST_TIMEOUT_SECONDS,
                    headers={"x-api-key": api_key},
                )
                response.raise_for_status()
                return json.loads(response.content.decode("utf-8"))
            except (requests.RequestException, UnicodeDecodeError, json.JSONDecodeError) as exc:
                last_error = exc
                if attempt < REQUEST_RETRIES:
                    time.sleep(MIN_FEEDWE_POLL_SECONDS)
        raise RadarError(f"FeedWe 请求失败：{type(last_error).__name__}") from last_error

    def feedwe_sources(self) -> list[dict[str, Any]]:
        if not self.config.get("feedwe", {}).get("enabled", False):
            return []
        return [
            source
            for source in self.config["sources"]
            if source.get("enabled", True) and source.get("provider") == "feedwe"
        ]

    def source_for_account(self, account_name: str) -> dict[str, Any] | None:
        normalized = normalize_account_name(account_name)
        for source in self.feedwe_sources():
            expected = {normalize_account_name(source["name"])}
            expected.update(normalize_account_name(alias) for alias in source.get("aliases", []))
            if normalized in expected:
                return source
        return None

    def source_should_alert(self, source_name: str) -> bool:
        for source in self.config["sources"]:
            if source["name"] == source_name:
                return bool(source.get("alert", True))
        return False

    def annotate_articles(self, articles: list[dict[str, Any]]) -> list[dict[str, Any]]:
        for article in articles:
            article["alert_enabled"] = self.source_should_alert(article["source_name"])
            article["source_role"] = "目标账号" if article["alert_enabled"] else "延迟对照"
        return articles

    def sync_feedwe_items(self, items: list[dict[str, str]]) -> int:
        inserted = 0
        fetched_articles = 0
        for feed_item in items:
            source = self.source_for_account(feed_item["account_name"])
            if not source:
                continue
            try:
                existing = self.database.article_by_url(feed_item["url"])
                if existing:
                    self.database.update_feed_metadata(
                        feed_item["url"],
                        feed_item["title"],
                        feed_item.get("summary", ""),
                        feed_item.get("published_at", ""),
                    )
                    continue

                preliminary = fallback_article(feed_item)
                preliminary["account_name"] = feed_item["account_name"]
                source_id = self.database.source_id(source["name"])
                if not self.database.save_article(source_id, preliminary, "verified"):
                    continue
                inserted += 1

                if not source.get("alert", True):
                    continue
                if fetched_articles and self.article_delay_seconds:
                    time.sleep(self.article_delay_seconds)
                fetched_articles += 1
                try:
                    article_result = self.fetch(feed_item["url"])
                    raw_html = article_result.content.decode("utf-8", errors="replace")
                    article = parse_wechat_article(raw_html, feed_item)
                    if not article.get("account_name"):
                        article["account_name"] = feed_item["account_name"]
                    verification = verify_account(article["account_name"], source)
                    self.database.update_article_details(feed_item["url"], article, verification)
                except RadarError as exc:
                    self.logger.warning("%s 文章正文获取失败，已保留FeedWe元数据：%s", source["name"], exc)
            except Exception as exc:  # 单篇隔离，避免坏文章阻塞其他公众号
                self.logger.error("%s 文章处理失败：%s", source["name"], type(exc).__name__)
        return inserted

    def sync_feedwe(self, *, history: bool = False) -> int:
        sources = self.feedwe_sources()
        if not sources:
            return 0
        for source in sources:
            self.database.mark_source_check(source["name"])
        url = FEEDWE_TODAY_URL
        if history:
            size = self.config["feedwe"].get("history_backfill_size", 50)
            if not size:
                return 0
            url = f"{FEEDWE_HISTORY_URL}?{urlencode({'begin': 0, 'size': size})}"
        items = parse_feedwe_payload(self.fetch_feedwe_json(url))
        inserted = self.sync_feedwe_items(items)
        for source in sources:
            self.database.mark_source_success(source["name"])
        return inserted

    def sync_source(self, source: dict[str, Any]) -> int:
        name = source["name"]
        rss_url = source.get("rss_url", "").strip()
        if not source.get("enabled", True) or not rss_url:
            return 0
        self.database.mark_source_check(name)
        rss_result = self.fetch(rss_url)
        feed_items = parse_feed_bytes(rss_result.content)
        source_id = self.database.source_id(name)
        inserted = 0
        fetched_articles = 0
        for feed_item in feed_items:
            feed_item["url"] = normalize_url(feed_item["url"])
            existing = self.database.article_by_url(feed_item["url"])
            if existing:
                self.database.update_feed_metadata(
                    feed_item["url"],
                    feed_item.get("title", ""),
                    feed_item.get("summary", ""),
                    feed_item.get("published_at", ""),
                )
                continue

            if fetched_articles and self.article_delay_seconds:
                time.sleep(self.article_delay_seconds)
            fetched_articles += 1
            try:
                article_result = self.fetch(feed_item["url"])
                raw_html = article_result.content.decode("utf-8", errors="replace")
                article = parse_wechat_article(raw_html, feed_item)
            except RadarError as exc:
                self.logger.warning("%s 文章正文获取失败，使用RSS摘要：%s", name, exc)
                article = fallback_article(feed_item)

            verification = verify_account(article.get("account_name", ""), source)
            if self.database.save_article(source_id, article, verification):
                inserted += 1
        self.database.mark_source_success(name)
        return inserted

    def poll_once(self) -> bool:
        if not self.refresh_lock.acquire(blocking=False):
            return False
        self.last_cycle_started_at = now_iso()
        try:
            self.reload_config()
            total = 0
            feedwe_sources = self.feedwe_sources()
            if feedwe_sources and get_feedwe_api_key():
                try:
                    inserted = self.sync_feedwe()
                    total += inserted
                    self.logger.info("FeedWe 同步完成，新增 %d 篇", inserted)
                except Exception as exc:
                    for source in feedwe_sources:
                        self.database.mark_source_failure(source["name"], str(exc))
                    self.logger.error("FeedWe 同步失败：%s", type(exc).__name__)
            for source in self.config["sources"]:
                if (
                    not source.get("enabled", True)
                    or source.get("provider") != "rss"
                    or not source.get("rss_url", "").strip()
                ):
                    continue
                try:
                    inserted = self.sync_source(source)
                    total += inserted
                    self.logger.info("%s 同步完成，新增 %d 篇", source["name"], inserted)
                except Exception as exc:  # 来源级隔离，避免一个来源阻塞另外两个
                    self.database.mark_source_failure(source["name"], str(exc))
                    self.logger.error("%s 同步失败：%s", source["name"], type(exc).__name__)
            self.logger.info("本轮同步完成，共新增 %d 篇", total)
            return True
        finally:
            self.last_cycle_finished_at = now_iso()
            self.refresh_lock.release()

    def worker_loop(self) -> None:
        self.poll_once()
        if self.feedwe_sources() and get_feedwe_api_key() and self.config["feedwe"].get("history_backfill_size", 0):
            if not self.stop_event.wait(MIN_FEEDWE_POLL_SECONDS):
                try:
                    inserted = self.sync_feedwe(history=True)
                    self.feedwe_backfill_complete = True
                    self.logger.info("FeedWe 历史补漏完成，新增 %d 篇", inserted)
                except Exception as exc:
                    self.logger.error("FeedWe 历史补漏失败：%s", type(exc).__name__)
        while not self.stop_event.wait(self.poll_interval_seconds()):
            self.poll_once()

    def poll_interval_seconds(self) -> int:
        if self.feedwe_sources():
            return int(self.config["feedwe"].get("poll_interval_seconds", 15))
        return max(1, int(self.config.get("poll_interval_minutes", 10))) * 60

    def start_worker(self) -> None:
        if self.worker_thread and self.worker_thread.is_alive():
            return
        self.worker_thread = threading.Thread(target=self.worker_loop, name="radar-worker", daemon=True)
        self.worker_thread.start()

    def trigger_refresh(self) -> bool:
        if self.refresh_lock.locked():
            return False
        threading.Thread(target=self.poll_once, name="manual-refresh", daemon=True).start()
        return True

    def shutdown(self) -> None:
        self.stop_event.set()
        close_session = getattr(self.session, "close", None)
        if close_session:
            close_session()
        for handler in list(self.logger.handlers):
            handler.flush()
            handler.close()
            self.logger.removeHandler(handler)

    def health(self) -> dict[str, Any]:
        return {
            "status": "ok" if self.database.is_healthy() else "error",
            "database": self.database.is_healthy(),
            "worker_alive": bool(self.worker_thread and self.worker_thread.is_alive()),
            "refreshing": self.refresh_lock.locked(),
            "last_cycle_started_at": self.last_cycle_started_at,
            "last_cycle_finished_at": self.last_cycle_finished_at,
            "feedwe_enabled": bool(self.feedwe_sources()),
            "feedwe_key_configured": bool(get_feedwe_api_key()),
            "poll_interval_seconds": self.poll_interval_seconds(),
            "feedwe_backfill_complete": self.feedwe_backfill_complete,
        }

    def source_status(self) -> list[dict[str, Any]]:
        statuses = self.database.status()
        configured = {source["name"]: source for source in self.config["sources"]}
        for item in statuses:
            source = configured.get(item["name"], {})
            item["provider"] = source.get("provider", "rss")
            item["alert_enabled"] = bool(source.get("alert", True))
            if item["provider"] != "feedwe" or not item["enabled"]:
                continue
            if not get_feedwe_api_key():
                item["state"] = "等待API密钥"
            elif item["consecutive_failures"] >= 3:
                item["state"] = "来源异常"
            elif item["consecutive_failures"] > 0:
                item["state"] = "同步失败"
            elif item["last_success_at"]:
                item["state"] = "正常"
            else:
                item["state"] = "等待首次同步"
        return statuses


INDEX_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>北化第二课堂雷达</title>
  <style>
    :root{--bg:#f4f6f8;--card:#fff;--ink:#1f2937;--muted:#667085;--line:#e4e7ec;--blue:#155eef;--green:#067647;--red:#b42318;--amber:#b54708}
    *{box-sizing:border-box} body{margin:0;background:var(--bg);color:var(--ink);font-family:"Microsoft YaHei",system-ui,sans-serif}
    main{max-width:1180px;margin:auto;padding:28px 20px 60px} h1{font-size:28px;margin:0 0 7px}.sub{color:var(--muted);margin:0 0 24px}
    .toolbar,.filters{display:flex;gap:10px;flex-wrap:wrap;align-items:center}.toolbar{justify-content:space-between;margin-bottom:18px}
    button,select{border:1px solid var(--line);border-radius:9px;background:#fff;padding:9px 12px;font:inherit}button{background:var(--blue);color:white;border-color:var(--blue);cursor:pointer}button.secondary{background:#fff;color:var(--blue)}button:disabled{opacity:.55;cursor:wait}
    .cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px;margin-bottom:18px}.card{background:var(--card);border:1px solid var(--line);border-radius:13px;padding:16px;box-shadow:0 1px 2px #1018280d}.card h3{margin:0 0 8px}.meta{font-size:13px;color:var(--muted);line-height:1.65}.state{font-weight:700}.ok{color:var(--green)}.bad{color:var(--red)}.wait{color:var(--amber)}
    .notice{background:#fff7ed;border:1px solid #fed7aa;color:#9a3412;border-radius:10px;padding:11px 14px;margin:14px 0 18px}
    .panel{background:var(--card);border:1px solid var(--line);border-radius:13px;overflow:hidden}.panel-head{padding:15px 16px;border-bottom:1px solid var(--line);display:flex;justify-content:space-between;gap:12px;align-items:center}
    .list{display:grid}.article{padding:16px;border-bottom:1px solid var(--line)}.article:last-child{border-bottom:0}.title{font-size:17px;font-weight:700;color:#173b71;text-decoration:none}.title:hover{text-decoration:underline}
    .tags{display:flex;gap:7px;flex-wrap:wrap;margin:8px 0}.tag{font-size:12px;padding:3px 8px;border-radius:999px;background:#eef4ff;color:#3538cd}.tag.warn{background:#fff4e5;color:#b54708}.tag.badge-red{background:#fee4e2;color:#b42318}.tag.gray{background:#f2f4f7;color:#475467}
    .summary{font-size:14px;color:#475467;line-height:1.65}.fields{font-size:13px;color:#344054;display:flex;gap:16px;flex-wrap:wrap;margin-top:9px}.empty{text-align:center;padding:50px;color:var(--muted)}
    @media(max-width:760px){.cards{grid-template-columns:1fr}.panel-head{align-items:flex-start;flex-direction:column}.article{padding:14px}.toolbar{align-items:flex-start}}
  </style>
</head>
<body><main>
  <h1>北化第二课堂雷达</h1>
  <p class="sub">北化生物圈 · 北化化工 · 学在材院</p>
  <div class="toolbar"><div id="health" class="meta">正在读取状态…</div><div><button id="alerts" class="secondary">开启桌面提醒</button> <button id="refresh">立即刷新</button></div></div>
  <section id="cards" class="cards"></section>
  <div class="notice">二课类别仅为程序候选，以学校或学院最终认定为准。FeedWe邮箱负责手机兜底；保持本页面打开，可获得桌面提醒和声音。</div>
  <section class="panel">
    <div class="panel-head"><strong>文章与活动候选</strong><div class="filters">
      <select id="source"><option value="">全部公众号</option></select>
      <select id="kind"><option value="">全部文章</option><option value="activity">活动候选</option><option value="news">新闻/结果</option><option value="normal">普通文章</option><option value="unverified">来源待核验/冲突</option></select>
      <select id="dimension"><option value="">全部五育</option><option>德</option><option>智</option><option>体</option><option>美</option><option>劳</option></select>
    </div></div>
    <div id="articles" class="list"><div class="empty">正在加载…</div></div>
  </section>
</main>
<script>
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt=v=>v?new Date(v).toLocaleString('zh-CN',{hour12:false}):'—';
const fmtDelay=v=>v===null||v===undefined?'—':v<60?`${v}秒`:`${Math.floor(v/60)}分${v%60}秒`;
function stateClass(s){return s==='正常'?'ok':s.startsWith('等待')?'wait':'bad'}
async function loadStatus(){
  const data=await fetch('/api/status').then(r=>r.json());
  document.getElementById('cards').innerHTML=data.sources.map(s=>`<article class="card"><h3>${esc(s.name)}</h3><div class="state ${stateClass(s.state)}">${esc(s.state)}</div><div class="meta">${s.provider==='feedwe'?'FeedWe API':'RSS'} · ${s.alert_enabled?'桌面提醒':'延迟对照'}<br>最近成功：${esc(fmt(s.last_success_at))}<br>连续失败：${s.consecutive_failures}<br>已收录：${s.article_count} 篇${s.last_error?`<br>错误：${esc(s.last_error)}`:''}</div></article>`).join('');
  const select=document.getElementById('source'), current=select.value;
  select.innerHTML='<option value="">全部公众号</option>'+data.sources.map(s=>`<option value="${esc(s.name)}">${esc(s.name)}</option>`).join('');select.value=current;
  const keyState=data.feedwe_enabled?(data.feedwe_key_configured?'FeedWe密钥已配置':'等待FeedWe密钥'):'RSS模式';
  document.getElementById('health').textContent=data.refreshing?'正在同步…':`${keyState} · 每${data.poll_interval_seconds}秒检查 · 最近完成：${fmt(data.last_cycle_finished_at)}`;
}
async function loadArticles(){
  const p=new URLSearchParams({
    source:document.getElementById('source').value,
    kind:document.getElementById('kind').value,
    dimension:document.getElementById('dimension').value,
    limit:'200'
  });
  const data=await fetch('/api/articles?'+p).then(r=>r.json());
  const box=document.getElementById('articles');
  if(!data.articles.length){box.innerHTML='<div class="empty">暂无符合条件的文章</div>';return}
  box.innerHTML=data.articles.map(a=>{
    const verify=a.source_verification==='verified'?'来源已核验':a.source_verification==='conflict'?'来源冲突':'来源未验证';
    const tags=[`<span class="tag gray">${esc(a.source_name)}</span>`,`<span class="tag">${esc(a.article_kind)}</span>`,...a.dimensions.map(d=>`<span class="tag">${esc(d)}育候选</span>`)];
    if(!a.alert_enabled)tags.push('<span class="tag gray">延迟对照</span>');
    if(a.discovered_within_24h)tags.push('<span class="tag warn">24小时内发现</span>');if(a.deadline_soon)tags.push('<span class="tag badge-red">即将截止</span>');if(a.source_verification!=='verified')tags.push(`<span class="tag badge-red">${verify}</span>`);
    const fields=[a.activity_time&&`时间：${esc(a.activity_time)}`,a.deadline&&`截止：${esc(a.deadline)}`,a.location&&`地点：${esc(a.location)}`].filter(Boolean).map(x=>`<span>${x}</span>`).join('');
    const safeUrl=/^https?:\/\//.test(a.url)?esc(a.url):'#';
    return `<article class="article"><a class="title" href="${safeUrl}" target="_blank" rel="noopener noreferrer">${esc(a.title)}</a><div class="tags">${tags.join('')}</div><div class="summary">${esc(a.summary||'暂无摘要')}</div>${fields?`<div class="fields">${fields}</div>`:''}<div class="meta">发布：${esc(fmt(a.published_at))}　发现：${esc(fmt(a.discovered_at))}　发现延迟：${esc(fmtDelay(a.discovery_delay_seconds))}${a.account_name?`　页面账号：${esc(a.account_name)}`:''}</div></article>`;
  }).join('');
}
async function loadAll(){try{await Promise.all([loadStatus(),loadArticles()])}catch(e){document.getElementById('health').textContent='读取失败：'+e.message}}
let alertCursor=null,audioContext=null;
function beep(){
  if(!audioContext)return;
  const osc=audioContext.createOscillator(),gain=audioContext.createGain();
  osc.frequency.value=880;gain.gain.setValueAtTime(.18,audioContext.currentTime);gain.gain.exponentialRampToValueAtTime(.001,audioContext.currentTime+.7);
  osc.connect(gain);gain.connect(audioContext.destination);osc.start();osc.stop(audioContext.currentTime+.7);
}
function showAlert(a){
  beep();
  if(Notification.permission!=='granted')return;
  const note=new Notification(`北化活动雷达｜${a.source_name}`,{body:a.title,tag:`article-${a.id}`,requireInteraction:true});
  note.onclick=()=>{window.open(a.url,'_blank','noopener');note.close()};
}
async function pollAlerts(){
  try{
    const after=alertCursor===null?0:alertCursor,data=await fetch(`/api/alerts?after_id=${after}`).then(r=>r.json());
    if(alertCursor!==null)data.articles.forEach(showAlert);
    alertCursor=data.latest_id;
  }catch(e){}
}
document.getElementById('alerts').addEventListener('click',async e=>{
  if(!('Notification' in window)){e.target.textContent='浏览器不支持通知';return}
  const permission=await Notification.requestPermission();
  if(permission!=='granted'){e.target.textContent='桌面提醒未获允许';return}
  audioContext=audioContext||new (window.AudioContext||window.webkitAudioContext)();await audioContext.resume();
  e.target.textContent='桌面提醒已开启';beep();new Notification('北化活动雷达',{body:'桌面提醒测试成功'});
});
for(const id of ['source','kind','dimension'])document.getElementById(id).addEventListener('change',loadArticles);
document.getElementById('refresh').addEventListener('click',async e=>{e.target.disabled=true;await fetch('/api/refresh',{method:'POST'});setTimeout(async()=>{await loadAll();e.target.disabled=false},1000)});
loadAll();pollAlerts();setInterval(loadAll,15000);setInterval(pollAlerts,5000);
</script></body></html>"""


def make_handler(app: RadarApp) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "SecondClassRadar/1.0"

        def log_message(self, format_string: str, *args: Any) -> None:
            app.logger.info("HTTP %s", format_string % args)

        def send_bytes(self, content: bytes, content_type: str, status: int = 200) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(content)

        def send_json(self, payload: Any, status: int = 200) -> None:
            self.send_bytes(
                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                "application/json; charset=utf-8",
                status,
            )

        def do_GET(self) -> None:  # noqa: N802 - http.server接口命名
            parsed = urlparse(self.path)
            query = parse_qs(parsed.query)
            if parsed.path == "/":
                self.send_bytes(INDEX_HTML.encode("utf-8"), "text/html; charset=utf-8")
                return
            if parsed.path == "/api/status":
                health = app.health()
                self.send_json({"sources": app.source_status(), **health})
                return
            if parsed.path == "/api/articles":
                articles = app.database.list_articles(
                    source=query.get("source", [""])[0],
                    kind=query.get("kind", [""])[0],
                    dimension=query.get("dimension", [""])[0],
                    limit=int(query.get("limit", ["200"])[0]) if query.get("limit", ["200"])[0].isdigit() else 200,
                )
                self.send_json({"articles": app.annotate_articles(articles), "disclaimer": DISCLAIMER})
                return
            if parsed.path == "/api/alerts":
                raw_after_id = query.get("after_id", ["0"])[0]
                after_id = int(raw_after_id) if raw_after_id.isdigit() else 0
                articles = app.annotate_articles(app.database.articles_after_id(after_id))
                alert_articles = [article for article in articles if article["alert_enabled"]]
                latest_id = max([after_id, *(article["id"] for article in articles)])
                self.send_json({"articles": alert_articles, "latest_id": latest_id})
                return
            if parsed.path == "/healthz":
                health = app.health()
                self.send_json(health, HTTPStatus.OK if health["database"] else HTTPStatus.SERVICE_UNAVAILABLE)
                return
            self.send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:  # noqa: N802 - http.server接口命名
            parsed = urlparse(self.path)
            if parsed.path == "/api/refresh":
                accepted = app.trigger_refresh()
                self.send_json(
                    {"accepted": accepted, "message": "已开始刷新" if accepted else "已有刷新任务正在运行"},
                    HTTPStatus.ACCEPTED if accepted else HTTPStatus.CONFLICT,
                )
                return
            self.send_json({"error": "not found"}, HTTPStatus.NOT_FOUND)

    return Handler


def make_server(app: RadarApp, host: str, port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), make_handler(app))


def main() -> int:
    parser = argparse.ArgumentParser(description="北化第二课堂FeedWe本地监测Demo")
    parser.add_argument("--open-browser", action="store_true", help="服务启动后打开本地页面")
    args = parser.parse_args()

    try:
        created = ensure_config(DEFAULT_CONFIG_PATH)
        config = load_config(DEFAULT_CONFIG_PATH)
        radar = RadarApp(DEFAULT_CONFIG_PATH, DEFAULT_DB_PATH, DEFAULT_LOG_PATH)
        server = make_server(radar, config["host"], int(config["port"]))
    except (RadarError, OSError) as exc:
        print(f"启动失败：{exc}")
        return 1

    if created:
        print("已创建 config.json，请配置 FEEDWE_API_KEY 后重新启动或点击立即刷新。")
    print("FeedWe API Key：" + ("已配置" if get_feedwe_api_key() else "未配置"))
    print(f"本地页面：http://{config['host']}:{config['port']}")
    radar.start_worker()
    if args.open_browser:
        threading.Timer(0.6, webbrowser.open, args=(f"http://{config['host']}:{config['port']}",)).start()
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\n正在停止…")
    finally:
        radar.shutdown()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
