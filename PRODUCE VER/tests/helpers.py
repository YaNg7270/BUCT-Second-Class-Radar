# -*- coding: utf-8 -*-
"""测试共享工具：路径引导、配置构造、假网络会话。"""

import json
import sys
from pathlib import Path
from urllib.parse import urlparse

SRC_DIR = Path(__file__).resolve().parent.parent / "src"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
for _path in (SRC_DIR, PROJECT_ROOT):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

FIXTURES = Path(__file__).resolve().parent / "fixtures"

DEFAULT_SOURCES = [
    {"name": "北化生物圈", "aliases": ["北化生物圈"], "provider": "feedwe", "alert": True, "enabled": True},
    {"name": "北化化工", "aliases": ["北化化工"], "provider": "feedwe", "alert": True, "enabled": True},
    {"name": "学在材院", "aliases": ["学在材院"], "provider": "feedwe", "alert": True, "enabled": True},
    {"name": "央视新闻", "aliases": ["央视新闻"], "provider": "feedwe", "alert": False, "enabled": False},
]


def make_config(
    tmp_path: Path,
    sources: list[dict] | None = None,
    *,
    poll_interval_seconds: int = 15,
    history_backfill_size: int = 0,
    min_refresh_interval_seconds: int = 30,
) -> Path:
    config = {
        "host": "127.0.0.1",
        "port": 8765,
        "min_refresh_interval_seconds": min_refresh_interval_seconds,
        "feedwe": {
            "enabled": True,
            "poll_interval_seconds": poll_interval_seconds,
            "history_backfill_size": history_backfill_size,
        },
        "sources": sources if sources is not None else DEFAULT_SOURCES,
    }
    path = tmp_path / "config.json"
    path.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def feed_item(
    title: str,
    url: str,
    account: str,
    external_id: str,
    published: str = "2026-08-04 10:00:00",
) -> dict:
    return {
        "id": external_id,
        "title": title,
        "url": url,
        "publishDate": published,
        "accountName": account,
    }


def wechat_html(title: str = "测试文章", account: str = "北化生物圈") -> str:
    return f"""<!doctype html>
<html><head>
<meta property="og:title" content="{title}">
<meta property="og:description" content="摘要">
<meta property="og:url" content="https://mp.weixin.qq.com/s/canonical">
</head><body>
<div id="js_name">{account}</div>
<div id="js_content">
<p>活动报名：化学工程学院2026级宿舍学长招募</p>
<p>活动时间：2026年8月20日 14:00</p>
<p>报名截止时间：2026年8月10日</p>
<p>活动地点：昌平校区 A201</p>
<p><a href="https://jinshuju.net/f/demo123">点击报名</a></p>
</div>
</body></html>"""


class FakeResponse:
    def __init__(self, content: bytes, status: int = 200, url: str = ""):
        self.content = content
        self.status_code = status
        self.url = url
        self.headers = {}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        import json as _json

        return _json.loads(self.content.decode("utf-8"))


class FakeSession:
    """URL → (成功载荷, 前N次失败, 失败模式) 的映射会话。

    fail_mode: "429" 返回限频响应；"raise" 抛出网络异常。
    """

    def __init__(self, routes: dict | None = None):
        self.routes: dict[str, tuple[object, int, str]] = routes or {}
        self.calls: list[str] = []
        self.failures: dict[str, int] = {}

    def route(self, url_pattern: str, payload: object, fail_first: int = 0, fail_mode: str = "429"):
        self.routes[url_pattern] = (payload, fail_first, fail_mode)

    def get(
        self, url: str, timeout: float = 15, headers: dict | None = None,
        *, allow_redirects: bool = True,
    ):
        self.calls.append(url)
        for pattern, (payload, fail_first, fail_mode) in self.routes.items():
            if pattern in url:
                count = self.failures.get(pattern, 0)
                if count < fail_first:
                    self.failures[pattern] = count + 1
                    if fail_mode == "raise":
                        import requests

                        raise requests.ConnectionError("connection reset")
                    if fail_mode == "401":
                        return FakeResponse(b'{"error":"unauthorized"}', status=401)
                    return FakeResponse(b'{"error":"rate_limited"}', status=429)
                if isinstance(payload, str):
                    payload = payload.encode("utf-8")
                if isinstance(payload, bytes):
                    return FakeResponse(payload, url=url)
                import json as _json

                return FakeResponse(
                    _json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                    url=url,
                )
        raise AssertionError(f"未注册的 URL：{url}")

    def close(self) -> None:
        pass


def today_payload(items: list[dict]) -> dict:
    return {"articles": items}
