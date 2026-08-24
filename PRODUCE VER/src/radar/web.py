# -*- coding: utf-8 -*-
"""Flask Web API（指导书 §4、§9、§10）。

- `create_app()` 为应用工厂：Linux 下由 Gunicorn 加载
  `'radar.web:create_app()'`，仅监听 127.0.0.1:8765；
  Windows 本地运行 `python -m radar.web`（Flask 开发服务器，仅本机）。
- Web worker 中绝不启动采集线程（§3.2）；刷新通过 POST /api/refresh
  转交给独立 collector 进程。
- 安全：管理员令牌 + CSRF 头 + 最短刷新间隔；安全响应头；HTML 自动转义；
  链接只接受 http/https；不启用 debug、不回显堆栈（§9）。
"""

from __future__ import annotations

import logging
import secrets
import csv
import io
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify, render_template, request, send_file

from . import RADAR_VERSION
from .config import (
    AI_PROMPT_VERSION,
    DEFAULT_CONFIG_PATH,
    DEFAULT_DB_PATH,
    DISCLAIMER,
    MEDIA_DIR,
    get_admin_token,
    get_ai_config,
    get_cursor_secret,
    get_feedwe_api_key,
    load_config,
    now_iso_utc,
)
from .db import Database, serialize_article
from .mobile import (
    API_VERSION,
    DIMENSIONS,
    PLATFORM_API_VERSION,
    SCREENING_LAYERS,
    CursorError,
    brief_dto,
    decode_cursor,
    encode_cursor,
)

logger = logging.getLogger("radar.web")

URGENCY_RANK = {"高": 0, "中": 1, "无": 2, "无法判断": 3}

SAFE_HTML_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}


def _safe_link(value: str) -> str:
    """§9 链接只接受 http/https，其余一律置空。"""
    value = (value or "").strip()
    if value.lower().startswith(("http://", "https://")):
        return value
    return ""


def create_app(
    config_path: Path = DEFAULT_CONFIG_PATH,
    db_path: Path = DEFAULT_DB_PATH,
    *,
    admin_token: str | None = None,
) -> Flask:
    app = Flask(
        __name__,
        template_folder=str(Path(__file__).resolve().parent.parent.parent / "templates"),
        static_folder=str(Path(__file__).resolve().parent.parent.parent / "static"),
    )
    app.json.ensure_ascii = False
    app.config["MAX_CONTENT_LENGTH"] = 64 * 1024

    database = Database(db_path)
    database.initialize()
    cursor_secret = get_cursor_secret() or (
        admin_token if admin_token is not None else get_admin_token()
    )

    @app.after_request
    def apply_security_headers(response: Any) -> Any:
        for header, value in SAFE_HTML_HEADERS.items():
            response.headers.setdefault(header, value)
        return response

    def _load_config() -> dict[str, Any]:
        try:
            return load_config(config_path)
        except Exception:  # noqa: BLE001 配置损坏时用默认结构兜底
            return {"sources": [], "feedwe": {"enabled": False}, "port": 8765}

    def _admin_authorized(*, require_csrf: bool = False) -> bool:
        token = get_admin_token() if admin_token is None else admin_token
        if not token:
            return False
        if request.headers.get("Authorization", "") != f"Bearer {token}":
            return False
        return not require_csrf or request.headers.get("X-CSRF-Token", "") == token

    @app.errorhandler(404)
    def not_found(_error: Any) -> Any:
        return jsonify({"error": "not_found"}), 404

    @app.errorhandler(405)
    def method_not_allowed(_error: Any) -> Any:
        return jsonify({"error": "method_not_allowed"}), 405

    @app.errorhandler(500)
    def internal_error(_error: Any) -> Any:
        # §9 不回显堆栈
        logger.exception("Web 内部错误")
        return jsonify({"error": "internal_error"}), 500

    @app.get("/")
    def index() -> str:
        config = _load_config()
        return render_template(
            "index.html",
            disclaimer=DISCLAIMER,
            port=config.get("port", 8765),
            feedwe_enabled=config.get("feedwe", {}).get("enabled", False),
            version=RADAR_VERSION,
        )

    @app.get("/healthz")
    def healthz() -> Any:
        config = _load_config()
        poll_interval = int(
            config.get("feedwe", {}).get("poll_interval_seconds", 15)
        )
        database_readable = database.is_healthy()
        database_writable = database.is_healthy(require_writable=True)
        runtime = database.collector_runtime(max(30, poll_interval * 2))
        healthy = bool(
            database_readable
            and database_writable
            and not runtime.get("heartbeat_stale", True)
            and runtime.get("status") not in {"stopping", "stopped", "error"}
        )
        payload = dict(runtime)
        payload.update(
            {
                "status": "ok" if healthy else "error",
                "database": database_readable,
                "database_writable": database_writable,
                "schema_version": database.schema_version(),
            }
        )
        payload["web_version"] = RADAR_VERSION
        payload["push_alerts"] = database.alert_counts_by_state()
        payload["ai"] = database.ai_status()
        return jsonify(payload), 200 if healthy else 503

    @app.get("/api/status")
    def api_status() -> Any:
        config = _load_config()
        statuses = database.source_states()
        configured = {source["name"]: source for source in config["sources"]}
        for item in statuses:
            source = configured.get(item["name"], {})
            item["provider"] = source.get("provider", "feedwe")
            item["alert_enabled"] = bool(source.get("alert", True))
            if not source.get("enabled", bool(item.get("enabled", True))):
                item["state"] = "已停用"
            elif not get_feedwe_api_key():
                item["state"] = "等待API密钥"
            elif "401" in item.get("last_error", "") or "授权" in item.get(
                "last_error", ""
            ):
                item["state"] = "FeedWe授权失效"
            elif item["consecutive_failures"] >= 3:
                item["state"] = "来源异常"
            elif item["consecutive_failures"] > 0:
                item["state"] = "同步失败"
            elif item["last_success_at"]:
                item["state"] = "正常"
            else:
                item["state"] = "等待首次同步"
        return jsonify(
            {
                "sources": statuses,
                "feedwe_key_configured": bool(get_feedwe_api_key()),
                "feedwe_enabled": config.get("feedwe", {}).get("enabled", False),
                "poll_interval_seconds": config.get("feedwe", {}).get(
                    "poll_interval_seconds", 15
                ),
                "collector": database.collector_runtime(
                    max(
                        30,
                        int(
                            config.get("feedwe", {}).get(
                                "poll_interval_seconds", 15
                            )
                        )
                        * 2,
                    )
                ),
                "ai": {
                    **database.ai_status(),
                    "key_configured": bool(get_ai_config()["api_key"]),
                },
            }
        )

    @app.get("/api/articles")
    def api_articles() -> Any:
        limit = request.args.get("limit", 200, type=int)
        articles = database.list_articles(
            source=request.args.get("source", ""),
            kind=request.args.get("kind", ""),
            dimension=request.args.get("dimension", ""),
            limit=limit,
        )
        for article in articles:
            article["url"] = _safe_link(article.get("url", ""))
            article["signup_url"] = _safe_link(article.get("signup_url", ""))
        kind = request.args.get("kind", "")
        if kind == "activity":
            # §6.3 页面排序：已核验高紧迫优先 → 中 → 其他 → 待复核 → 新闻/普通
            articles.sort(
                key=lambda a: (
                    URGENCY_RANK.get(a.get("urgency", "无"), 3),
                    a.get("discovered_at", "") or "",
                )
            )
        return jsonify({"articles": articles})

    @app.get("/api/alerts")
    def api_alerts() -> Any:
        after_id = request.args.get("after_id", 0, type=int)
        alerts = database.alerts_after_id(after_id, limit=100)
        for alert in alerts:
            alert["url"] = _safe_link(alert.get("url", ""))
        return jsonify(
            {"alerts": alerts, "last_id": alerts[-1]["id"] if alerts else after_id}
        )

    @app.post("/api/refresh")
    def api_refresh() -> Any:
        # §9：只允许已认证管理员；CSRF 双令牌；最短刷新间隔
        token = get_admin_token() if admin_token is None else admin_token
        if not token:
            return jsonify({"error": "admin_not_configured"}), 403
        if not _admin_authorized(require_csrf=True):
            return jsonify({"error": "unauthorized"}), 401
        config = _load_config()
        min_interval = int(
            config.get("min_refresh_interval_seconds", 30)
        )
        request_id = database.create_control_request(
            "refresh", min_interval_seconds=max(5, min_interval)
        )
        if request_id is None:
            return jsonify({"error": "refresh_too_frequent"}), 429
        return jsonify({"ok": True, "request_id": request_id, "status": "PENDING"}), 202

    @app.get("/api/refresh/<int:request_id>")
    def api_refresh_status(request_id: int) -> Any:
        if not _admin_authorized():
            return jsonify({"error": "unauthorized"}), 401
        item = database.control_request(request_id)
        if item is None:
            return jsonify({"error": "not_found"}), 404
        return jsonify(item)

    # ---- mobile-api-v1 ----

    def _device() -> dict[str, Any] | None:
        authorization = request.headers.get("Authorization", "")
        if not authorization.startswith("Bearer "):
            return None
        return database.device_for_token(authorization[7:].strip())

    def _api_error(code: str, message: str, status: int) -> Any:
        return (
            jsonify(
                {
                    "error": {
                        "code": code,
                        "message": message,
                        "request_id": f"req_{secrets.token_hex(8)}",
                    }
                }
            ),
            status,
        )

    def _version_error(*, allow_missing: bool = False) -> Any | None:
        value = request.headers.get("X-Radar-API-Version", "").strip()
        if not value and allow_missing:
            return None
        if not value:
            return _api_error(
                "API_VERSION_REQUIRED", "缺少 X-Radar-API-Version", 400
            )
        if value != API_VERSION:
            return _api_error(
                "API_VERSION_UNSUPPORTED", "客户端接口版本不受支持", 400
            )
        return None

    def _send_cached_media(item: dict[str, Any]) -> Any:
        root = MEDIA_DIR.resolve()
        target = (root / item["storage_path"]).resolve()
        if root not in target.parents or not target.is_file():
            return jsonify({"error": "media_missing"}), 404
        response = send_file(target, mimetype=item["mime_type"], conditional=True)
        response.headers["Cache-Control"] = "private, max-age=3600"
        return response

    # ---- platform-api-v1: public A-layer snapshot and delta feed ----

    @app.get("/api/v1/platform/second-class/activities")
    def platform_activities() -> Any:
        rows, cursor = database.platform_activity_snapshot()
        activities = [
            brief_dto(
                row,
                database.media_for_article(int(row["id"])),
                api_version=PLATFORM_API_VERSION,
            )
            for row in rows
        ]
        return jsonify(
            {
                "api_version": PLATFORM_API_VERSION,
                "generated_at": now_iso_utc(),
                "cursor": cursor,
                "count": len(activities),
                "activities": activities,
            }
        )

    @app.get("/api/v1/platform/second-class/changes")
    def platform_changes() -> Any:
        unknown = set(request.args) - {"cursor", "limit"}
        if unknown:
            return _api_error(
                "QUERY_PARAMETER_UNKNOWN",
                f"不支持的查询参数：{', '.join(sorted(unknown))}",
                400,
            )
        try:
            cursor = int(request.args.get("cursor", "0"))
        except (TypeError, ValueError):
            return _api_error("CURSOR_INVALID", "cursor 必须是非负整数", 400)
        if cursor < 0:
            return _api_error("CURSOR_INVALID", "cursor 必须是非负整数", 400)
        try:
            limit = int(request.args.get("limit", "50"))
        except (TypeError, ValueError):
            return _api_error("LIMIT_INVALID", "limit 必须是整数", 400)
        if not 1 <= limit <= 100:
            return _api_error("LIMIT_INVALID", "limit 必须在 1 到 100 之间", 400)

        rows = database.platform_activity_changes(cursor, limit + 1)
        has_more = len(rows) > limit
        rows = rows[:limit]
        changes: list[dict[str, Any]] = []
        for row in rows:
            article = row.pop("article")
            change = {
                "sequence": row["sequence"],
                "operation": "upsert" if article else "remove",
                "id": row["article_id"],
                "revision": row["revision"],
                "changed_at": row["changed_at"],
            }
            if article:
                change["activity"] = brief_dto(
                    article,
                    database.media_for_article(int(article["id"])),
                    api_version=PLATFORM_API_VERSION,
                )
            changes.append(change)
        next_cursor = int(rows[-1]["sequence"]) if rows else cursor
        return jsonify(
            {
                "api_version": PLATFORM_API_VERSION,
                "changes": changes,
                "next_cursor": next_cursor,
                "has_more": has_more,
            }
        )

    @app.get("/api/v1/platform/second-class/media/<int:media_id>")
    def platform_media(media_id: int) -> Any:
        item = database.platform_media_by_id(media_id)
        if item is None:
            return jsonify({"error": "not_found"}), 404
        return _send_cached_media(item)

    @app.post("/api/admin/pairing-codes")
    def create_pairing_code() -> Any:
        if not _admin_authorized(require_csrf=True):
            return jsonify({"error": "unauthorized"}), 401
        code_id, code, expires_at = database.create_pairing_code(ttl_seconds=600)
        return jsonify(
            {
                "api_version": API_VERSION,
                "id": code_id,
                "pairing_code": code,
                "expires_at": expires_at,
            }
        ), 201

    @app.post("/api/admin/devices/<string:public_id>/revoke")
    def revoke_mobile_device(public_id: str) -> Any:
        if not _admin_authorized(require_csrf=True):
            return jsonify({"error": "unauthorized"}), 401
        if not database.revoke_device(public_id):
            return jsonify({"error": "not_found"}), 404
        return jsonify({"api_version": API_VERSION, "revoked": True})

    @app.get("/api/admin/ai/reviews")
    def admin_ai_reviews() -> Any:
        if not _admin_authorized():
            return jsonify({"error": "unauthorized"}), 401
        rows = database.ai_review_report(request.args.get("limit", 500, type=int))
        if request.args.get("format", "").lower() != "csv":
            return jsonify({"reviews": rows})
        output = io.StringIO()
        writer = csv.DictWriter(
            output,
            fieldnames=[
                "article_id",
                "source_name",
                "title",
                "mode",
                "state",
                "rule_article_kind",
                "ai_decision",
                "ai_confidence",
                "accepted",
                "reason",
                "evidence",
                "human_label",
                "human_note",
            ],
        )
        writer.writeheader()
        for item in rows:
            result = item.get("result_json") or {}
            snapshot = item.get("rule_snapshot") or {}
            writer.writerow(
                {
                    "article_id": item["article_id"],
                    "source_name": item["source_name"],
                    "title": item["title"],
                    "mode": item["mode"],
                    "state": item["state"],
                    "rule_article_kind": snapshot.get("article_kind", ""),
                    "ai_decision": result.get("decision", ""),
                    "ai_confidence": result.get("confidence", ""),
                    "accepted": result.get("accepted", ""),
                    "reason": result.get("reason", ""),
                    "evidence": json.dumps(result.get("evidence", []), ensure_ascii=False),
                    "human_label": "",
                    "human_note": "",
                }
            )
        return Response(
            "\ufeff" + output.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": "attachment; filename=ai-shadow-review.csv"},
        )

    @app.post("/api/admin/ai/reviews/<int:article_id>/retry")
    def admin_retry_ai_review(article_id: int) -> Any:
        if not _admin_authorized(require_csrf=True):
            return jsonify({"error": "unauthorized"}), 401
        ai_settings = get_ai_config()
        if not database.retry_ai_review(
            article_id,
            prompt_version=AI_PROMPT_VERSION,
            model=str(ai_settings["model"]),
            mode=str(ai_settings["mode"]),
        ):
            return jsonify({"error": "not_retryable"}), 409
        return jsonify({"ok": True, "article_id": article_id})

    @app.post("/api/v1/pair")
    def mobile_pair() -> Any:
        if error := _version_error():
            return error
        body = request.get_json(silent=True) or {}
        client_device_id = str(body.get("device_id", "")).strip()
        if not client_device_id or len(client_device_id) > 128:
            return _api_error("DEVICE_ID_INVALID", "device_id 无效", 400)
        device = database.consume_pairing_code(
            str(body.get("pairing_code", "")),
            client_device_id=client_device_id,
        )
        if device is None:
            return _api_error(
                "PAIR_CODE_INVALID", "配对码无效、已过期或已使用", 401
            )
        return (
            jsonify(
                {
                    "api_version": API_VERSION,
                    "device_id": device["device_id"],
                    "device_token": device["device_token"],
                }
            ),
            200,
        )

    @app.post("/api/v1/devices/register")
    def mobile_register_device() -> Any:
        if error := _version_error():
            return error
        device = _device()
        if device is None:
            return _api_error("DEVICE_TOKEN_INVALID", "设备令牌无效或已撤销", 401)
        body = request.get_json(silent=True) or {}
        reg_id = str(body.get("reg_id", "")).strip()
        if not reg_id or len(reg_id) > 512:
            return jsonify({"error": "invalid_reg_id"}), 400
        database.register_device(
            int(device["id"]),
            reg_id=reg_id,
            app_version=str(body.get("app_version", "")),
            push_provider=str(body.get("push_provider", "mipush")),
        )
        return jsonify(
            {
                "api_version": API_VERSION,
                "device_id": device["public_id"],
                "registered": True,
            }
        )

    @app.get("/api/v1/briefs")
    def mobile_briefs() -> Any:
        if error := _version_error():
            return error
        device = _device()
        if device is None:
            return _api_error("DEVICE_TOKEN_INVALID", "设备令牌无效或已撤销", 401)
        allowed = {
            "cursor",
            "limit",
            "source",
            "screening_layer",
            "dimension",
            "within_24h",
            "updated_since",
        }
        unknown = set(request.args) - allowed
        if unknown:
            return jsonify({"error": "unknown_query_parameter", "parameters": sorted(unknown)}), 400
        if not cursor_secret:
            return _api_error("CURSOR_NOT_CONFIGURED", "游标服务未配置", 503)
        raw_cursor = request.args.get("cursor", "")
        try:
            after_updated_at, after_id = decode_cursor(raw_cursor, cursor_secret)
        except CursorError:
            return _api_error("CURSOR_INVALID", "续传游标无效", 409)
        layer = request.args.get("screening_layer", "")
        dimension = request.args.get("dimension", "")
        if layer and layer not in SCREENING_LAYERS:
            return jsonify({"error": "invalid_screening_layer"}), 400
        if dimension and dimension not in DIMENSIONS:
            return jsonify({"error": "invalid_dimension"}), 400
        within_raw = request.args.get("within_24h", "false").lower()
        if within_raw not in {"true", "false", "1", "0"}:
            return jsonify({"error": "invalid_within_24h"}), 400
        updated_since = request.args.get("updated_since", "")
        if updated_since:
            try:
                datetime.fromisoformat(updated_since)
            except ValueError:
                return jsonify({"error": "invalid_updated_since"}), 400
        limit_raw = request.args.get("limit", "50")
        try:
            limit = int(limit_raw)
        except (TypeError, ValueError):
            return _api_error("LIMIT_INVALID", "limit 必须是整数", 400)
        if not 1 <= limit <= 100:
            return _api_error("LIMIT_INVALID", "limit 必须在 1 到 100 之间", 400)
        rows = database.mobile_articles(
            after_updated_at=after_updated_at,
            after_id=after_id,
            source=request.args.get("source", ""),
            screening_layer=layer,
            dimension=dimension,
            within_24h=within_raw in {"true", "1"},
            updated_since=updated_since,
            limit=limit + 1,
        )
        has_more = len(rows) > limit
        rows = rows[:limit]
        cursor_last = (
            (rows[-1].get("_cursor_updated_at", ""), int(rows[-1]["id"]))
            if rows
            else ("", 0)
        )
        briefs = []
        for row in rows:
            row.pop("_cursor_updated_at", None)
            briefs.append(brief_dto(row, database.media_for_article(int(row["id"]))))
        next_cursor = raw_cursor or encode_cursor("", 0, cursor_secret)
        if rows:
            next_cursor = encode_cursor(cursor_last[0], cursor_last[1], cursor_secret)
        return jsonify(
            {
                "api_version": API_VERSION,
                "briefs": briefs,
                "next_cursor": next_cursor,
                "has_more": has_more,
            }
        )

    @app.get("/api/v1/briefs/<int:article_id>")
    def mobile_brief_detail(article_id: int) -> Any:
        if error := _version_error():
            return error
        if _device() is None:
            return _api_error("DEVICE_TOKEN_INVALID", "设备令牌无效或已撤销", 401)
        article = database.mobile_article(article_id)
        if article is None:
            return _api_error("BRIEF_NOT_FOUND", "简报不存在", 404)
        return jsonify(brief_dto(article, database.media_for_article(article_id)))

    @app.get("/api/v1/media/<int:media_id>")
    def mobile_media(media_id: int) -> Any:
        # Android 基础版的 Coil/保存图片请求只携带 Bearer；缺版本头暂时兼容。
        if error := _version_error(allow_missing=True):
            return error
        if _device() is None:
            return _api_error("DEVICE_TOKEN_INVALID", "设备令牌无效或已撤销", 401)
        item = database.media_by_id(media_id)
        if item is None:
            return jsonify({"error": "not_found"}), 404
        return _send_cached_media(item)

    def _delivery(alert_id: int, event: str) -> Any:
        if error := _version_error():
            return error
        device = _device()
        if device is None:
            return _api_error("DEVICE_TOKEN_INVALID", "设备令牌无效或已撤销", 401)
        if not database.advance_delivery(alert_id, int(device["id"]), event):
            return jsonify({"error": "not_found"}), 404
        return jsonify({"api_version": API_VERSION, "ok": True})

    @app.post("/api/v1/deliveries/<int:alert_id>/received")
    def delivery_received(alert_id: int) -> Any:
        return _delivery(alert_id, "received")

    @app.post("/api/v1/deliveries/<int:alert_id>/opened")
    def delivery_opened(alert_id: int) -> Any:
        return _delivery(alert_id, "opened")

    return app


def main() -> None:
    """Windows 本地开发运行入口（生产环境使用 Gunicorn）。"""
    import argparse

    from werkzeug.serving import run_simple

    parser = argparse.ArgumentParser(description="雷达 Web 服务（本地开发）")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH))
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    app = create_app(config_path=Path(args.config), db_path=Path(args.db))
    # 仅 127.0.0.1；debug=False（§9）
    run_simple("127.0.0.1", args.port, app, use_reloader=False, threaded=True)


if __name__ == "__main__":
    main()
