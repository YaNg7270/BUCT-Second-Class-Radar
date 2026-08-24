# -*- coding: utf-8 -*-
"""mobile-api-v1 DTO and opaque cursor helpers."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
from datetime import datetime
from typing import Any

from .config import DISCLAIMER

API_VERSION = "mobile-api-v1"
PLATFORM_API_VERSION = "platform-api-v1"
SCREENING_LAYERS = {"A", "B", "C", "D"}
DIMENSIONS = {"德", "智", "体", "美", "劳"}


class CursorError(ValueError):
    pass


def encode_cursor(updated_at: str, article_id: int, secret: str) -> str:
    if not secret:
        raise CursorError("cursor_secret_missing")
    raw = json.dumps([updated_at, int(article_id)], separators=(",", ":")).encode()
    payload = base64.urlsafe_b64encode(raw).decode().rstrip("=")
    signature = hmac.new(
        secret.encode("utf-8"), payload.encode("ascii"), hashlib.sha256
    ).digest()
    encoded_signature = base64.urlsafe_b64encode(signature).decode().rstrip("=")
    return f"{payload}.{encoded_signature}"


def decode_cursor(value: str, secret: str) -> tuple[str, int]:
    if not value:
        return "", 0
    try:
        if not secret:
            raise ValueError
        payload, encoded_signature = value.split(".", 1)
        expected_signature = hmac.new(
            secret.encode("utf-8"), payload.encode("ascii"), hashlib.sha256
        ).digest()
        padded_signature = encoded_signature + "=" * (-len(encoded_signature) % 4)
        actual_signature = base64.urlsafe_b64decode(padded_signature)
        if not hmac.compare_digest(actual_signature, expected_signature):
            raise ValueError
        padded = payload + "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
        if not isinstance(data, list) or len(data) != 2:
            raise ValueError
        updated_at, article_id = str(data[0]), int(data[1])
        if updated_at:
            datetime.fromisoformat(updated_at)
        elif article_id != 0:
            raise ValueError
        if article_id < 0:
            raise ValueError
        return updated_at, article_id
    except (
        ValueError,
        TypeError,
        json.JSONDecodeError,
        UnicodeDecodeError,
        binascii.Error,
    ) as exc:
        raise CursorError("invalid_cursor") from exc


def time_dto(raw: str, normalized: str, resolution: str) -> dict[str, Any]:
    resolution = (
        resolution
        if resolution in {"explicit", "partial", "inferred", "unknown"}
        else "unknown"
    )
    return {
        "raw": raw or "",
        "normalized": normalized or None,
        "resolution": resolution,
    }


def brief_dto(
    article: dict[str, Any],
    media: list[dict[str, Any]],
    *,
    api_version: str = API_VERSION,
) -> dict[str, Any]:
    signup_media = []
    for display_order, item in enumerate(media):
        signup_media.append(
            {
                "media_id": item["id"],
                "role": item["purpose"],
                "display_order": display_order,
                "decoded_url": _safe_http(item.get("decoded_url", "")),
            }
        )
    summary_origin = article.get("summary_origin", "deterministic")
    return {
        "api_version": api_version,
        "id": article["id"],
        "revision": article.get("revision", 1),
        "source": {
            "id": int(article.get("source_id", 0)),
            "name": article.get("source_name", ""),
        },
        "title": article.get("title", ""),
        "original_url": _safe_http(article.get("url", "")),
        "published_at": article.get("published_at", ""),
        "discovered_at": article.get("discovered_at", ""),
        "updated_at": article.get("updated_at", ""),
        "brief_summary": article.get("summary", ""),
        "content_excerpt": _excerpt(article.get("content_text", "")),
        "summary_origin": "ai" if summary_origin == "ai" else "rule",
        "classification_origin": article.get("classification_origin", "rule"),
        "ai_review_state": article.get("ai_state", "disabled"),
        "ai_confidence": article.get("ai_confidence", ""),
        "review_required": bool(article.get("review_required", False)),
        "review_reason": article.get("review_reason", ""),
        "article_kind": article.get("article_kind", ""),
        "screening_layer": article.get("screening_layer", "D"),
        "second_class_relevance": article.get("second_class_relevance", ""),
        "urgency": article.get("urgency", ""),
        "dimensions": article.get("dimensions", []),
        "classification_reason": article.get("classification_reason", ""),
        "matched_rules": article.get("matched_rules", []),
        "activity_time": time_dto(
            article.get("activity_time", ""),
            article.get("activity_time_at", ""),
            article.get("activity_time_resolution", "unknown"),
        ),
        "registration_start": time_dto(
            article.get("registration_start_raw", ""),
            article.get("registration_start_at", ""),
            article.get("registration_start_resolution", "unknown"),
        ),
        "deadline": time_dto(
            article.get("deadline", ""),
            article.get("deadline_at", ""),
            article.get("deadline_resolution", "unknown"),
        ),
        "location": article.get("location", ""),
        "signup_url": _safe_http(article.get("signup_url", "")),
        "signup_media": signup_media,
        "qr_status": article.get("qr_status", "missing"),
        "processing_state": article.get("processing_state", "DISCOVERED"),
        "source_verification": article.get("source_verification", "unverified"),
        "parse_error_category": article.get("parse_error_category", ""),
        "disclaimer": DISCLAIMER,
    }


def _safe_http(value: str) -> str:
    value = (value or "").strip()
    return value if value.lower().startswith(("http://", "https://")) else ""


def _excerpt(value: str, limit: int = 600) -> str:
    compact = " ".join((value or "").split())
    return compact if len(compact) <= limit else compact[: limit - 1].rstrip() + "…"
