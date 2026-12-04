# -*- coding: utf-8 -*-
"""已知公开微信文章链接的正文采集，与文章发现无关。"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit

import requests

from . import RadarError
from .article import normalize_url, parse_wechat_article

WECHAT_HOST = "mp.weixin.qq.com"
REDIRECT_STATUSES = {301, 302, 303, 307, 308}


def normalize_wechat_article_url(value: str) -> str:
    """接受标准短链或带有文章标识的长链。"""
    try:
        parsed = urlsplit(value.strip())
    except ValueError:
        raise RadarError("只接受公开的微信公众号文章链接") from None
    path = parsed.path.rstrip("/")
    query = parse_qs(parsed.query)
    article_path = re.fullmatch(r"/s/[A-Za-z0-9_-]+", path) or (
        path == "/s" and query.get("__biz") and query.get("mid")
    )
    if (
        parsed.scheme not in {"https", "http"}
        or parsed.netloc.lower() != WECHAT_HOST
        or not article_path
    ):
        raise RadarError("只接受公开的微信公众号文章链接")
    return normalize_url(value)


def fetch_wechat_article(
    session: requests.Session, item: dict[str, str]
) -> dict[str, Any]:
    url = normalize_wechat_article_url(item["url"])
    for _ in range(3):
        # 兼容数据库中的历史 HTTP 链接，请求统一使用 HTTPS。
        secure_url = "https:" + url.partition(":")[2]
        try:
            response = session.get(secure_url, timeout=15, allow_redirects=False)
            response.raise_for_status()
        except requests.RequestException as exc:
            raise RadarError(f"微信正文请求失败（{type(exc).__name__}）") from None
        if response.status_code in REDIRECT_STATUSES:
            location = response.headers.get("Location", "")
            if not location:
                raise RadarError("微信正文重定向缺少目标")
            url = normalize_wechat_article_url(urljoin(secure_url, location))
            continue
        raw_html = response.content.decode("utf-8", errors="replace")
        return parse_wechat_article(raw_html, item, require_body=True)
    raise RadarError("微信正文重定向次数过多")
