# -*- coding: utf-8 -*-
"""微信正文解析与 URL 规范化（指导书 §4 目录树 article.py）。

- URL 规范化：只去掉确认的追踪参数（utm_* 等），保留 __biz/mid/idx/sn。
- 正文解析：账号名、标题、正文文本、时间/截止/地点/报名链接字段抽取；
  字段缺省留空，绝不编造（§6.6 原则）。
- 分类走 classify.py 的 V2 两阶段（标题快速路径 + 正文完善）。
"""

from __future__ import annotations

import hashlib
import html
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from bs4 import BeautifulSoup

from . import RadarError
from .classify import (
    ClassificationResult,
    classify_title,
    refine_with_body,
)
from .config import BEIJING_TZ, now_iso_utc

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


def normalize_url(url: str) -> str:
    """URL 规范化：去追踪参数、排序查询项、统一 scheme/netloc 小写。"""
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


def content_hash(content_text: str) -> str:
    return hashlib.sha256((content_text or "").encode("utf-8")).hexdigest()


def normalize_account_name(value: str) -> str:
    return re.sub(r"[\s·•—_-]+", "", (value or "")).casefold()


def verify_account(account_name: str, source: dict[str, Any]) -> str:
    """三态来源核验：已核验 / 未验证 / 冲突（§6 原则之二）。"""
    if not (account_name or "").strip():
        return "unverified"
    expected = {normalize_account_name(source["name"])}
    expected.update(normalize_account_name(item) for item in source.get("aliases", []))
    return "verified" if normalize_account_name(account_name) in expected else "conflict"


def first_meta(
    soup: BeautifulSoup, *, property_name: str = "", name: str = ""
) -> str:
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


DATE_FRAGMENT = (
    r"(?:20\d{2}[年./-])?\d{1,2}[月./-]\d{1,2}日?"
    r"(?:\s*(?:上午|下午|晚上)?\s*\d{1,2}(?:[:：]\d{2})?)?"
)


def extract_labeled_value(
    text: str, labels: tuple[str, ...], value_pattern: str
) -> str:
    label_pattern = "|".join(re.escape(label) for label in labels)
    match = re.search(
        rf"(?:^|[\n。；;])\s*(?:{label_pattern})\s*[:：]?\s*({value_pattern})",
        text,
        re.IGNORECASE | re.MULTILINE,
    )
    return re.sub(r"\s+", " ", match.group(1)).strip() if match else ""


def extract_fields(
    content_text: str, soup: BeautifulSoup | None = None
) -> dict[str, Any]:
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
    registration_start = extract_labeled_value(
        content_text,
        (
            "报名开始时间", "报名开启时间", "开放报名时间", "报名时间",
            "问卷开始时间", "问卷开放时间", "报名问卷开始时间",
        ),
        DATE_FRAGMENT,
    )
    if not registration_start:
        match = re.search(
            rf"(?:问卷|报名)(?:将)?于\s*({DATE_FRAGMENT})\s*"
            rf"(?:正式)?(?:开放|开启|开始)",
            content_text,
        )
        registration_start = match.group(1).strip() if match else ""
    location = extract_labeled_value(
        content_text,
        ("活动地点", "讲座地点", "比赛地点", "地点"),
        r"[^\n。；;]{2,60}",
    )
    signup_url = extract_signup_url(soup, content_text) if soup else ""
    activity_time_at = normalize_explicit_datetime(activity_time)
    registration_start_at = normalize_explicit_datetime(registration_start)
    deadline_at = normalize_explicit_datetime(deadline)
    return {
        "activity_time": activity_time,
        "activity_time_at": activity_time_at,
        "activity_time_resolution": "explicit" if activity_time_at else "unknown",
        "registration_start_raw": registration_start,
        "registration_start_at": registration_start_at,
        "registration_start_resolution": (
            "explicit" if registration_start_at else "unknown"
        ),
        "deadline": deadline,
        "deadline_at": deadline_at,
        "deadline_resolution": "explicit" if deadline_at else "unknown",
        "location": location,
        "signup_url": signup_url,
        "field_evidence": {
            "activity_time": activity_time,
            "registration_start": registration_start,
            "deadline": deadline,
            "location": location,
            "signup_url": signup_url,
        },
    }


def normalize_explicit_datetime(value: str) -> str:
    """只规范化正文明确给出年份的日期；不借文章发布时间补年份。"""
    match = re.search(
        r"(20\d{2})[年./-](\d{1,2})[月./-](\d{1,2})日?"
        r"(?:\s*(上午|下午|晚上)?\s*(\d{1,2})(?:[:：](\d{2}))?)?",
        value or "",
    )
    if not match:
        return ""
    hour = int(match.group(5) or 0)
    minute = int(match.group(6) or 0)
    period = match.group(4) or ""
    if period in {"下午", "晚上"} and hour < 12:
        hour += 12
    try:
        parsed = datetime(
            int(match.group(1)),
            int(match.group(2)),
            int(match.group(3)),
            hour,
            minute,
            tzinfo=BEIJING_TZ,
        )
    except ValueError:
        return ""
    return parsed.isoformat(timespec="minutes")


def extract_image_urls(soup: BeautifulSoup) -> list[str]:
    """保留正文图片顺序；下载端还会执行域名、MIME和大小限制。"""
    result: list[str] = []
    for image in soup.select("#js_content img"):
        url = (image.get("data-src") or image.get("src") or "").strip()
        if url.startswith("//"):
            url = f"https:{url}"
        if url.startswith(("http://", "https://")) and url not in result:
            result.append(url)
    return result


def parse_wechat_article(
    raw_html: str, feed_item: dict[str, str], *, require_body: bool = False
) -> dict[str, Any]:
    """正文解析 + V2 分类（标题快速路径 + 正文完善）。"""
    soup = BeautifulSoup(raw_html, "html.parser")
    title = first_meta(soup, property_name="og:title")
    if not title:
        title_element = soup.select_one("#activity-name, .rich_media_title")
        title = (
            title_element.get_text(" ", strip=True)
            if title_element
            else feed_item.get("title", "")
        )
    summary = first_meta(soup, property_name="og:description") or feed_item.get(
        "summary", ""
    )
    content_element = soup.select_one("#js_content")
    content_text = (
        content_element.get_text("\n", strip=True)
        if content_element
        else feed_item.get("feed_content", "") or clean_text(summary)
    )
    image_urls = extract_image_urls(soup)
    if require_body and (content_element is None or not (content_text or image_urls)):
        raise RadarError("微信返回的页面没有可用正文")
    account_name = extract_account_name(soup, raw_html)
    canonical_url = first_meta(soup, property_name="og:url") or feed_item["url"]
    fields = extract_fields(content_text, soup)
    published_at = feed_item.get("published_at", "") or _wechat_published_at(soup)

    title_result = classify_title(title or feed_item.get("title", ""))
    result = refine_with_body(
        title or feed_item.get("title", ""),
        title_result,
        content_text,
        fields,
    )

    return {
        "title": title.strip() or feed_item.get("title", "无标题"),
        "url": normalize_url(canonical_url),
        "published_at": published_at,
        "summary": compact_text(summary or content_text),
        "content_text": content_text,
        "account_name": account_name,
        "fields": fields,
        "image_urls": image_urls,
        "classification": result,
    }


def _wechat_published_at(soup: BeautifulSoup) -> str:
    value = first_meta(soup, property_name="article:published_time")
    if "T" in value or " " in value:
        try:
            published = datetime.fromisoformat(value)
        except ValueError:
            pass
        else:
            if published.tzinfo is None:
                published = published.replace(tzinfo=BEIJING_TZ)
            return published.astimezone(timezone.utc).replace(microsecond=0).isoformat()
    pattern = re.compile(r"""\bvar\s+ct\s*=\s*['"](\d{10})['"]""")
    script = soup.find("script", string=pattern)
    if script:
        timestamp = pattern.search(str(script.string))
        if timestamp:
            return datetime.fromtimestamp(int(timestamp.group(1)), timezone.utc).isoformat()
    return ""


def fallback_article(feed_item: dict[str, str]) -> dict[str, Any]:
    """正文不可用时的元数据兜底（§5.1：保留发现记录，不撤回不重复告警）。"""
    content_text = feed_item.get("feed_content", "") or feed_item.get(
        "summary", ""
    )
    fields = extract_fields(content_text)
    result = classify_title(feed_item.get("title", ""))
    result = refine_with_body(
        feed_item.get("title", ""), result, content_text, fields
    )
    return {
        "title": feed_item.get("title", "无标题"),
        "url": feed_item["url"],
        "published_at": feed_item.get("published_at", ""),
        "summary": feed_item.get("summary", ""),
        "content_text": content_text,
        "account_name": "",
        "fields": fields,
        "image_urls": [],
        "classification": result,
    }
