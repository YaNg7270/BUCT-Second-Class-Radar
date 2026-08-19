# -*- coding: utf-8 -*-
"""Persistent DeepSeek second-class review worker.

The worker is deliberately separate from FeedWe collection.  It reads a
SQLite queue, sends only public article text, validates exact evidence, and
never logs credentials or provider response bodies.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path
from typing import Any

import requests

from . import RADAR_VERSION, RadarError
from .collector import InstanceLock, build_logger
from .config import (
    AI_PROMPT_VERSION,
    DEEPSEEK_CHAT_URL,
    DEFAULT_DB_PATH,
    DEFAULT_LOG_PATH,
    get_ai_config,
)
from .db import Database

logger = logging.getLogger("radar.ai")

PROMPT_VERSION = AI_PROMPT_VERSION
LOCK_FILENAME = "ai-review.lock"
MAX_SEGMENT_CHARS = 400

DECISIONS = {"participatory_activity", "result_news", "ordinary", "uncertain"}
PARTICIPATION_STATUSES = {
    "registration_not_started",
    "registration_open",
    "no_registration_required",
    "closed_or_ended",
    "unknown",
}
YES_NO_UNCERTAIN = {"yes", "no", "uncertain"}
CONFIDENCES = {"high", "medium", "low"}
DIMENSIONS = {"德", "智", "体", "美", "劳"}
EVIDENCE_SUPPORTS = {"participation", "time", "second_class", "result"}
FIELD_KEYS = {
    "activity_time_raw",
    "registration_start_raw",
    "deadline_raw",
    "location",
    "signup_url",
}


class DeepSeekReviewError(RadarError):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


def _text_segments(prefix: str, text: str) -> list[dict[str, str]]:
    output: list[dict[str, str]] = []
    for line in str(text or "").splitlines():
        value = line.strip()
        while value:
            part = value[:MAX_SEGMENT_CHARS]
            value = value[MAX_SEGMENT_CHARS:]
            output.append(
                {"id": f"{prefix}{len(output) + 1:03d}", "text": part}
            )
    return output


def build_segments(
    article: dict[str, Any], max_input_chars: int
) -> list[dict[str, str]]:
    return (
        _text_segments("T", str(article.get("title", "")))
        + _text_segments("S", str(article.get("summary", "")))
        + _text_segments(
            "B", str(article.get("content_text", ""))[:max_input_chars]
        )
    )


def build_messages(article: dict[str, Any], max_input_chars: int) -> list[dict[str, str]]:
    rule_snapshot = {
        key: article.get(key, "")
        for key in (
            "article_kind",
            "second_class_relevance",
            "screening_layer",
            "classification_reason",
            "urgency",
            "dimensions",
            "activity_time",
            "registration_start_raw",
            "deadline",
            "location",
            "signup_url",
        )
    }
    input_payload = {
        "source": article.get("source_name", ""),
        "title": article.get("title", ""),
        "published_at": article.get("published_at", ""),
        "segments": build_segments(article, max_input_chars),
        "deterministic_rule": rule_snapshot,
    }
    system = """你是北京化工大学学生校园活动复核器。判断文章是否描述学生当前或未来可以参加、且符合德智体美劳场景的活动候选；不要求正文明确写第二课堂，但不得声称学校正式认定或给分。结果新闻、回顾、公示、已结束活动和纯宣传不是可参与活动。只能依据输入文字，不得猜测海报内容、日期、地点或报名方式。

必须只输出一个 json 对象，不得输出解释或 Markdown。格式：
{"schema_version":"ai-review-v2","decision":"participatory_activity|result_news|ordinary|uncertain","participation_status":"registration_not_started|registration_open|no_registration_required|closed_or_ended|unknown","second_class_candidate":"yes|no|uncertain","confidence":"high|medium|low","dimensions":["德|智|体|美|劳"],"reason":"简短理由","summary":"不超过160字摘要","evidence":[{"segment_id":"B001","supports":"participation|time|second_class|result"}],"field_candidates":{"activity_time_raw":{"value":"","segment_id":""},"registration_start_raw":{"value":"","segment_id":""},"deadline_raw":{"value":"","segment_id":""},"location":{"value":"","segment_id":""},"signup_url":{"value":"","segment_id":""}}}

participatory_activity 必须引用至少一个有效segment_id作为supports=participation的证据。只能返回输入中存在的segment_id，不得自行改写证据。无法证明仍可参加时输出uncertain。field_candidates只能复制对应段落中明确出现的内容；不确定时value和segment_id均返回空字符串。"""
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(input_payload, ensure_ascii=False)},
    ]


def validate_review(
    payload: Any,
    article: dict[str, Any],
    *,
    max_input_chars: int,
) -> dict[str, Any]:
    if not isinstance(payload, dict) or payload.get("schema_version") != PROMPT_VERSION:
        raise DeepSeekReviewError("SCHEMA_INVALID")
    decision = payload.get("decision")
    participation_status = payload.get("participation_status")
    second_class = payload.get("second_class_candidate")
    confidence = payload.get("confidence")
    if decision not in DECISIONS:
        raise DeepSeekReviewError("DECISION_INVALID")
    if participation_status not in PARTICIPATION_STATUSES:
        raise DeepSeekReviewError("PARTICIPATION_STATUS_INVALID")
    if second_class not in YES_NO_UNCERTAIN or confidence not in CONFIDENCES:
        raise DeepSeekReviewError("CONFIDENCE_INVALID")
    dimensions = payload.get("dimensions")
    if not isinstance(dimensions, list) or any(item not in DIMENSIONS for item in dimensions):
        raise DeepSeekReviewError("DIMENSIONS_INVALID")
    dimensions = list(dict.fromkeys(dimensions))
    evidence = payload.get("evidence")
    if not isinstance(evidence, list) or len(evidence) > 12:
        raise DeepSeekReviewError("EVIDENCE_INVALID")
    segments = build_segments(article, max_input_chars)
    segment_map = {item["id"]: item["text"] for item in segments}
    normalized_evidence = []
    has_participation_evidence = False
    for item in evidence:
        if not isinstance(item, dict):
            raise DeepSeekReviewError("EVIDENCE_INVALID")
        segment_id = str(item.get("segment_id", "")).strip()
        supports = item.get("supports")
        if not segment_id or supports not in EVIDENCE_SUPPORTS:
            raise DeepSeekReviewError("EVIDENCE_INVALID")
        quote = segment_map.get(segment_id)
        if quote is None:
            raise DeepSeekReviewError("SEGMENT_ID_INVALID")
        has_participation_evidence |= supports == "participation"
        normalized_evidence.append(
            {"segment_id": segment_id, "quote": quote, "supports": supports}
        )
    fields = payload.get("field_candidates")
    if not isinstance(fields, dict) or set(fields) - FIELD_KEYS:
        raise DeepSeekReviewError("FIELDS_INVALID")
    normalized_fields: dict[str, str] = {}
    for key in FIELD_KEYS:
        candidate = fields.get(key) or {}
        if not isinstance(candidate, dict):
            normalized_fields[key] = ""
            continue
        value = str(candidate.get("value", "")).strip()
        segment_id = str(candidate.get("segment_id", "")).strip()
        if len(value) > 500:
            value = ""
        segment_text = segment_map.get(segment_id, "")
        if value and (not segment_id or value not in segment_text):
            value = ""
        if key == "signup_url" and value and not value.lower().startswith(("http://", "https://")):
            value = ""
        normalized_fields[key] = value
    reason = str(payload.get("reason", "")).strip()
    summary = str(payload.get("summary", "")).strip()
    if not reason or len(reason) > 300 or len(summary) > 500:
        raise DeepSeekReviewError("TEXT_INVALID")
    accepted = bool(
        decision == "participatory_activity"
        and second_class == "yes"
        and participation_status
        in {"registration_not_started", "registration_open", "no_registration_required"}
        and confidence in {"high", "medium"}
        and dimensions
        and has_participation_evidence
    )
    confident_negative = bool(
        confidence in {"high", "medium"}
        and (
            decision in {"result_news", "ordinary"}
            or (
                decision == "participatory_activity"
                and (
                    participation_status == "closed_or_ended"
                    or second_class == "no"
                )
            )
        )
    )
    return {
        "schema_version": PROMPT_VERSION,
        "decision": decision,
        "participation_status": participation_status,
        "second_class_candidate": second_class,
        "confidence": confidence,
        "dimensions": dimensions,
        "reason": reason,
        "summary": summary,
        "evidence": normalized_evidence,
        "field_candidates": normalized_fields,
        "accepted": accepted,
        "confident_negative": confident_negative,
    }


class DeepSeekClient:
    def __init__(
        self,
        api_key: str,
        *,
        model: str,
        timeout_seconds: int,
        session: Any | None = None,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.session = session or requests.Session()

    def review(self, messages: list[dict[str, str]]) -> tuple[dict[str, Any], str, int, int]:
        try:
            response = self.session.post(
                DEEPSEEK_CHAT_URL,
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": self.model,
                    "messages": messages,
                    "thinking": {"type": "disabled"},
                    "stream": False,
                    "response_format": {"type": "json_object"},
                    "max_tokens": 1000,
                },
                timeout=self.timeout_seconds,
            )
        except requests.Timeout as exc:
            raise DeepSeekReviewError("TIMEOUT") from exc
        except requests.RequestException as exc:
            raise DeepSeekReviewError("NETWORK_ERROR") from exc
        status = int(response.status_code)
        if status in {401, 403}:
            raise DeepSeekReviewError(f"AUTH_{status}")
        if status == 429:
            raise DeepSeekReviewError("RATE_LIMIT_429")
        if status >= 500:
            raise DeepSeekReviewError(f"UPSTREAM_{status}")
        if status != 200:
            raise DeepSeekReviewError(f"HTTP_{status}")
        try:
            envelope = response.json()
            choice = envelope["choices"][0]
            if choice.get("finish_reason") != "stop":
                raise DeepSeekReviewError("FINISH_INCOMPLETE")
            content = choice["message"].get("content")
            if not isinstance(content, str) or not content.strip():
                raise DeepSeekReviewError("EMPTY_CONTENT")
            payload = json.loads(content)
            usage = envelope.get("usage") or {}
            return (
                payload,
                str(envelope.get("model") or self.model),
                int(usage.get("prompt_tokens") or 0),
                int(usage.get("completion_tokens") or 0),
            )
        except DeepSeekReviewError:
            raise
        except (KeyError, IndexError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise DeepSeekReviewError("RESPONSE_INVALID") from exc


class AIReviewWorker:
    def __init__(
        self,
        *,
        db_path: Path = DEFAULT_DB_PATH,
        session: Any | None = None,
        settings: dict[str, Any] | None = None,
    ) -> None:
        self.database = Database(db_path)
        self.database.initialize()
        self.settings = dict(settings or get_ai_config())
        self.mode = str(self.settings["mode"])
        self.model = str(self.settings["model"])
        self.max_input_chars = int(self.settings["max_input_chars"])
        self.max_attempts = int(self.settings["max_attempts"])
        self.client = DeepSeekClient(
            str(self.settings["api_key"]),
            model=self.model,
            timeout_seconds=int(self.settings["timeout_seconds"]),
            session=session,
        )
        self.auth_retry_at = 0.0

    def run_once(self) -> bool:
        api_key = str(self.settings.get("api_key", ""))
        if self.mode == "off":
            self.database.write_ai_runtime(status="disabled", mode=self.mode, model=self.model)
            return False
        if not api_key:
            self.database.write_ai_runtime(status="waiting_key", mode=self.mode, model=self.model)
            return False
        if time.monotonic() < self.auth_retry_at:
            self.database.write_ai_runtime(status="auth_required", mode=self.mode, model=self.model, error_code="AUTH_REQUIRED")
            return False
        claimed = self.database.claim_ai_review()
        if not claimed:
            self.database.write_ai_runtime(status="idle", mode=self.mode, model=self.model)
            return False
        review = claimed["review"]
        article = claimed["article"]
        self.database.write_ai_runtime(status="running", mode=self.mode, model=self.model)
        try:
            messages = build_messages(article, self.max_input_chars)
            raw, actual_model, prompt_tokens, completion_tokens = self.client.review(messages)
            result = validate_review(raw, article, max_input_chars=self.max_input_chars)
            article_id, accepted, review_required, review_reason, mode = self.database.complete_ai_review(
                int(review["id"]),
                result,
                actual_model=actual_model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            )
            if mode == "enforce" and accepted:
                self.database.queue_alert(
                    article_id,
                    event_type="ai_confirmed_activity",
                    channel="internal",
                    priority="normal",
                    payload={"api_version": "mobile-api-v1", "origin": "ai"},
                )
            elif mode == "enforce" and review_required:
                self.database.queue_alert(
                    article_id,
                    event_type="ai_review_required",
                    channel="internal",
                    priority="urgent",
                    payload={
                        "api_version": "mobile-api-v1",
                        "origin": "ai",
                        "review_reason": review_reason,
                    },
                )
            self.database.write_ai_runtime(
                status="idle", mode=self.mode, model=actual_model, success=True
            )
            logger.info("AI复核完成：article_id=%s accepted=%s", article_id, accepted)
            return True
        except DeepSeekReviewError as exc:
            state = self.database.fail_ai_review(
                int(review["id"]), exc.code, max_attempts=self.max_attempts
            )
            if exc.code.startswith("AUTH_"):
                self.auth_retry_at = time.monotonic() + 600
            if (
                state == "failed"
                and review.get("mode") == "enforce"
                and article.get("id")
            ):
                self.database.queue_alert(
                    int(article["id"]),
                    event_type="ai_review_required",
                    channel="internal",
                    priority="urgent",
                    payload={
                        "api_version": "mobile-api-v1",
                        "origin": "ai",
                        "review_reason": "ai_failed",
                    },
                )
            self.database.write_ai_runtime(
                status="auth_required" if exc.code.startswith("AUTH_") else state,
                mode=self.mode,
                model=self.model,
                error_code=exc.code,
            )
            logger.warning("AI复核失败：article_id=%s code=%s state=%s", article.get("id"), exc.code, state)
            return False

    def run_forever(self) -> None:
        if self.mode == "shadow":
            added = self.database.enqueue_ai_backfill(
                limit=17,
                prompt_version=PROMPT_VERSION,
                model=self.model,
                mode=self.mode,
                all_articles=True,
            )
            if added:
                logger.info("影子评估已加入 %d 篇历史文章", added)
        while True:
            worked = self.run_once()
            if worked:
                delay = 0.2
            elif self.mode == "off" or not self.settings.get("api_key"):
                delay = 60.0
            elif time.monotonic() < self.auth_retry_at:
                delay = min(60.0, max(2.0, self.auth_retry_at - time.monotonic()))
            else:
                delay = 2.0
            time.sleep(delay)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DeepSeek AI二课复核进程")
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH))
    parser.add_argument("--log", default=str(DEFAULT_LOG_PATH))
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args(argv)
    build_logger(Path(args.log))
    lock = InstanceLock(Path(args.db).parent / LOCK_FILENAME)
    if not lock.acquire():
        logger.error("已有AI复核进程在运行")
        return 1
    try:
        worker = AIReviewWorker(db_path=Path(args.db))
        if args.once:
            worker.run_once()
        else:
            worker.run_forever()
    except RadarError as exc:
        logger.error("AI复核进程启动失败：%s", type(exc).__name__)
        return 1
    finally:
        lock.release()
    return 0


if __name__ == "__main__":
    sys.exit(main())
