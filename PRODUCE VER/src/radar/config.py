# -*- coding: utf-8 -*-
"""配置、环境变量与路径（指导书 §4、§8.2）。

- `config.json` 只保存非敏感配置；host 强制 127.0.0.1。
- 敏感项（FEEDWE_API_KEY、RADAR_ADMIN_TOKEN）只从环境变量读取，
  仓库内的 `.env.example` 只写变量名，不写真实值。
- 数据库统一存 UTC；页面展示北京时间（+08:00 固定偏移，无夏令时）。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from datetime import datetime, timedelta, timezone
from typing import Any

from . import RadarError

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent  # PRODUCE VER/
SRC_DIR = Path(__file__).resolve().parent.parent  # PRODUCE VER/src
PACKAGE_DIR = Path(__file__).resolve().parent  # PRODUCE VER/src/radar

DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.json"
EXAMPLE_CONFIG_PATH = PROJECT_ROOT / "config.example.json"
MIGRATIONS_DIR = PROJECT_ROOT / "migrations"
TEMPLATES_DIR = PROJECT_ROOT / "templates"
STATIC_DIR = PROJECT_ROOT / "static"

DATA_DIR = Path(os.environ.get("RADAR_DATA_DIR", str(PROJECT_ROOT / "data")))
LOG_DIR = Path(os.environ.get("RADAR_LOG_DIR", str(PROJECT_ROOT / "logs")))
BACKUP_DIR = Path(os.environ.get("RADAR_BACKUP_DIR", str(PROJECT_ROOT / "backups")))
MEDIA_DIR = Path(os.environ.get("RADAR_MEDIA_DIR", str(DATA_DIR / "media")))
DEFAULT_DB_PATH = DATA_DIR / "radar.db"
DEFAULT_LOG_PATH = LOG_DIR / "radar.log"

REQUEST_TIMEOUT_SECONDS = 15
REQUEST_RETRIES = 2  # §5.2 网络超时有限重试
MIN_FEEDWE_POLL_SECONDS = 15  # §5.2 15 秒轮询下限
MAX_FEEDWE_POLL_SECONDS = 600
MAX_HISTORY_BACKFILL = 100  # §3.4 历史回填上限，按允许列表过滤
DEFAULT_ARTICLE_DELAY_SECONDS = 1.0
DEFAULT_MIN_REFRESH_INTERVAL_SECONDS = 30  # POST /api/refresh 最短间隔（§9）
DEFAULT_BODY_PARSE_RETRIES = 3  # §5.1 微信正文下载最多重试次数
URGENCY_DEADLINE_WINDOW_HOURS = 48  # §6.3 明确截止时间不足 48 小时 → 高紧迫

BEIJING_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")  # 固定 +08:00
UTC_TZ = timezone.utc

FEEDWE_TODAY_URL = "https://feedwe.cloud/api/v1/articles/today"
FEEDWE_HISTORY_URL = "https://feedwe.cloud/api/v1/articles/history"
DEEPSEEK_CHAT_URL = "https://api.deepseek.com/chat/completions"
AI_PROMPT_VERSION = "ai-review-v2"

DISCLAIMER = "二课类别仅为程序候选，以学校或学院最终认定为准。"


def now_iso_utc() -> str:
    """数据库统一使用 UTC ISO 时间（指导书 §8.1）。"""
    # 保留微秒，确保同一秒内“发现→正文完善”的 revision 增量游标不漏记录。
    return datetime.now(UTC_TZ).isoformat(timespec="microseconds")


def beijing_display(iso_utc: str) -> str:
    """UTC ISO → 北京时间展示字符串；空值或不可解析原样返回。"""
    if not iso_utc:
        return ""
    try:
        return (
            datetime.fromisoformat(iso_utc)
            .astimezone(BEIJING_TZ)
            .replace(microsecond=0)
            .isoformat()
        )
    except ValueError:
        return iso_utc


def ensure_config(config_path: Path = DEFAULT_CONFIG_PATH) -> bool:
    if config_path.exists():
        return False
    if not EXAMPLE_CONFIG_PATH.exists():
        raise RadarError(f"缺少配置模板：{EXAMPLE_CONFIG_PATH}")
    import shutil

    shutil.copyfile(EXAMPLE_CONFIG_PATH, config_path)
    return True


def load_config(config_path: Path = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise RadarError(f"配置文件不存在：{config_path}") from exc
    except json.JSONDecodeError as exc:
        raise RadarError(
            f"config.json 格式错误：第 {exc.lineno} 行，第 {exc.colno} 列"
        ) from exc

    if config.get("host") != "127.0.0.1":
        raise RadarError("为保证本地安全，host 必须是 127.0.0.1")
    if not isinstance(config.get("sources"), list) or not config["sources"]:
        raise RadarError("config.json 必须包含非空 sources 数组")
    for source in config["sources"]:
        if not source.get("name"):
            raise RadarError("每个来源必须设置 name")
        source.setdefault("aliases", [source["name"]])
        source.setdefault("enabled", True)
        source.setdefault("alert", True)
        provider = source.setdefault("provider", "feedwe")
        if provider != "feedwe":
            # 正式版 v1 只支持 FeedWe（指导书 §5 采集链路设计）；
            # RSS 能力保留在 DEMO VER 基线中。
            raise RadarError(f"来源 {source['name']} 的 provider 只能是 feedwe")
    feedwe = config.setdefault("feedwe", {})
    feedwe.setdefault("enabled", True)
    feedwe["poll_interval_seconds"] = max(
        MIN_FEEDWE_POLL_SECONDS,
        min(
            int(feedwe.get("poll_interval_seconds", MIN_FEEDWE_POLL_SECONDS)),
            MAX_FEEDWE_POLL_SECONDS,
        ),
    )
    feedwe["history_backfill_size"] = max(
        0, min(int(feedwe.get("history_backfill_size", 50)), MAX_HISTORY_BACKFILL)
    )
    config.setdefault("port", 8765)
    config.setdefault(
        "min_refresh_interval_seconds", DEFAULT_MIN_REFRESH_INTERVAL_SECONDS
    )
    config.setdefault("body_parse_retries", DEFAULT_BODY_PARSE_RETRIES)
    return config


def get_feedwe_api_key() -> str:
    """只从环境变量读取（指导书 §8.2）；仓库、配置、日志中禁止出现密钥。"""
    return os.environ.get("FEEDWE_API_KEY", "").strip()


def get_admin_token() -> str:
    """管理令牌（POST /api/refresh 认证，§9）。未配置时管理接口直接拒绝。"""
    return os.environ.get("RADAR_ADMIN_TOKEN", "").strip()


def get_cursor_secret() -> str:
    """Stable HMAC secret for opaque mobile cursors; generated on the server."""
    return os.environ.get("RADAR_CURSOR_SECRET", "").strip()


def get_ai_config() -> dict[str, Any]:
    """DeepSeek review settings; secrets are environment-only."""
    mode = os.environ.get("RADAR_AI_MODE", "off").strip().lower()
    if mode not in {"off", "shadow", "enforce"}:
        mode = "off"
    return {
        "api_key": os.environ.get("DEEPSEEK_API_KEY", "").strip(),
        "mode": mode,
        "model": os.environ.get("RADAR_AI_MODEL", "deepseek-v4-flash").strip()
        or "deepseek-v4-flash",
        "timeout_seconds": max(
            5, min(int(os.environ.get("RADAR_AI_TIMEOUT_SECONDS", "20")), 60)
        ),
        "max_input_chars": max(
            2000, min(int(os.environ.get("RADAR_AI_MAX_INPUT_CHARS", "24000")), 100000)
        ),
        "max_attempts": max(
            1, min(int(os.environ.get("RADAR_AI_MAX_ATTEMPTS", "3")), 5)
        ),
    }


def get_mipush_config() -> dict[str, str]:
    """MiPush server credentials; AppSecret never enters config.json or responses."""
    return {
        "app_secret": os.environ.get("MIPUSH_APP_SECRET", "").strip(),
        "package_name": os.environ.get(
            "MIPUSH_PACKAGE_NAME", "com.buct.secondclassradar"
        ).strip(),
        "channel_id": os.environ.get("MIPUSH_CHANNEL_ID", "").strip(),
        "template_id": os.environ.get("MIPUSH_TEMPLATE_ID", "").strip(),
    }
