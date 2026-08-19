# -*- coding: utf-8 -*-
"""DeepSeek AI review queue, validation, retry and gate tests (offline)."""

import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import requests

from helpers import FIXTURES, SRC_DIR  # noqa: F401

from radar.ai_review import (
    AIReviewWorker,
    DeepSeekReviewError,
    PROMPT_VERSION,
    build_segments,
    validate_review,
)
from radar.classify import ClassificationResult
from radar.db import Database


def article() -> dict:
    return {
        "title": "志愿者招募｜校园公益服务",
        "url": "https://mp.weixin.qq.com/s/ai-test",
        "published_at": "2026-08-09T01:00:00+00:00",
        "summary": "面向全校学生招募志愿者",
        "content_text": "面向全校学生招募志愿者，报名截止时间为2026年8月12日。",
        "account_name": "北化生物圈",
        "source_verification": "verified",
        "provider": "feedwe",
        "external_id": "ai-test-1",
        "classification": ClassificationResult(
            article_kind="活动候选",
            second_class_relevance="高",
            screening_layer="A",
            urgency="中",
            dimensions=["德", "劳"],
            classification_reason="规则候选",
        ),
    }


def accepted_payload() -> dict:
    return {
        "schema_version": PROMPT_VERSION,
        "decision": "participatory_activity",
        "participation_status": "registration_open",
        "second_class_candidate": "yes",
        "confidence": "high",
        "dimensions": ["德", "劳"],
        "reason": "正文明确面向学生招募公益志愿者。",
        "summary": "校园公益志愿者正在招募。",
        "evidence": [
            {"segment_id": "B001", "supports": "participation"}
        ],
        "field_candidates": {
            "activity_time_raw": {"value": "", "segment_id": ""},
            "registration_start_raw": {"value": "", "segment_id": ""},
            "deadline_raw": {"value": "2026年8月12日", "segment_id": "B001"},
            "location": {"value": "", "segment_id": ""},
            "signup_url": {"value": "", "segment_id": ""},
        },
    }


def negative_payload(decision="result_news") -> dict:
    payload = accepted_payload()
    payload.update(
        {
            "decision": decision,
            "participation_status": "closed_or_ended",
            "second_class_candidate": "no",
            "confidence": "high",
            "dimensions": [],
            "reason": "这是已经结束的结果报道。",
            "summary": "活动结果报道。",
            "evidence": [{"segment_id": "T001", "supports": "result"}],
        }
    )
    return payload


def medium_negative_payload(decision="result_news") -> dict:
    payload = negative_payload(decision)
    payload["confidence"] = "medium"
    return payload


def uncertain_payload() -> dict:
    payload = accepted_payload()
    payload.update(
        {
            "decision": "uncertain",
            "participation_status": "unknown",
            "second_class_candidate": "uncertain",
            "confidence": "low",
            "dimensions": [],
            "reason": "无法确认是否仍可参加。",
            "evidence": [],
        }
    )
    return payload


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload


class FakeSession:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.error:
            raise self.error
        return self.response


def provider_response(payload=None, content=None):
    import json

    text = content if content is not None else json.dumps(payload, ensure_ascii=False)
    return FakeResponse(
        200,
        {
            "model": "deepseek-v4-flash",
            "choices": [{"finish_reason": "stop", "message": {"content": text}}],
            "usage": {"prompt_tokens": 120, "completion_tokens": 80},
        },
    )


class AIReviewTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "radar.db"
        self.db = Database(self.db_path)
        self.db.initialize()
        self.db.sync_sources([{"name": "北化生物圈", "enabled": True}])
        self.source_id = self.db.source_id("北化生物圈")
        self.db.save_article(self.source_id, article())
        self.article_id = self.db.list_articles(limit=1)[0]["id"]

    def tearDown(self):
        self.tmp.cleanup()

    def settings(self, mode="shadow", max_attempts=3):
        return {
            "api_key": "test-only-key",
            "mode": mode,
            "model": "deepseek-v4-flash",
            "timeout_seconds": 20,
            "max_input_chars": 24000,
            "max_attempts": max_attempts,
        }

    def enqueue(self, mode="shadow"):
        return self.db.enqueue_ai_review(
            self.article_id,
            prompt_version=PROMPT_VERSION,
            model="deepseek-v4-flash",
            mode=mode,
        )

    def test_valid_review_uses_server_owned_segment_evidence(self):
        row = self.db.list_articles(limit=1)[0]
        result = validate_review(accepted_payload(), row, max_input_chars=24000)
        self.assertTrue(result["accepted"])
        self.assertEqual(result["evidence"][0]["quote"], row["content_text"])
        forged = accepted_payload()
        forged["evidence"] = [{"segment_id": "B999", "supports": "participation"}]
        with self.assertRaisesRegex(DeepSeekReviewError, "SEGMENT_ID_INVALID"):
            validate_review(forged, row, max_input_chars=24000)

    def test_huayu_xinshan_multiline_fixture_uses_segment_ids(self):
        item = json.loads(
            (FIXTURES / "huayu_xinshan_article.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            [segment["id"] for segment in build_segments(item, 24000)],
            ["T001", "S001", "B001", "B002", "B003", "B004", "B005", "B006"],
        )
        payload = accepted_payload()
        payload["evidence"] = [
            {"segment_id": "B001", "supports": "participation"},
            {"segment_id": "B002", "supports": "participation"},
            {"segment_id": "B004", "supports": "participation"},
            {"segment_id": "B006", "supports": "time"},
        ]
        payload["field_candidates"]["deadline_raw"] = {
            "value": "2026年8月19日",
            "segment_id": "B006",
        }
        result = validate_review(payload, item, max_input_chars=24000)
        self.assertTrue(result["accepted"])
        self.assertEqual(result["field_candidates"]["deadline_raw"], "2026年8月19日")

    def test_invalid_optional_field_is_dropped_without_losing_classification(self):
        row = self.db.list_articles(limit=1)[0]
        payload = accepted_payload()
        payload["field_candidates"]["location"] = {
            "value": "并不存在的地点",
            "segment_id": "B001",
        }
        result = validate_review(payload, row, max_input_chars=24000)
        self.assertTrue(result["accepted"])
        self.assertEqual(result["field_candidates"]["location"], "")

    def test_shadow_saves_result_without_changing_rule_classification(self):
        self.assertTrue(self.enqueue("shadow"))
        self.assertFalse(self.enqueue("shadow"))
        worker = AIReviewWorker(
            db_path=self.db_path,
            session=FakeSession(provider_response(accepted_payload())),
            settings=self.settings("shadow"),
        )
        self.assertTrue(worker.run_once())
        row = self.db.list_articles(limit=1)[0]
        self.assertEqual(row["article_kind"], "活动候选")
        self.assertEqual(row["classification_origin"], "rule")
        report = self.db.ai_review_report()
        self.assertEqual(report[0]["state"], "succeeded")
        self.assertTrue(report[0]["result_json"]["accepted"])
        self.assertEqual(report[0]["rule_snapshot"]["article_kind"], "活动候选")
        self.assertEqual(self.db.ai_status()["tokens_24h"], {"prompt": 120, "completion": 80})

    def test_enforce_gate_updates_revision_and_creates_one_ai_alert(self):
        self.assertTrue(self.enqueue("enforce"))
        pending = self.db.list_articles(limit=1)[0]
        self.assertEqual(pending["article_kind"], "待复核")
        self.assertEqual(pending["classification_origin"], "pending")
        worker = AIReviewWorker(
            db_path=self.db_path,
            session=FakeSession(provider_response(accepted_payload())),
            settings=self.settings("enforce"),
        )
        self.assertTrue(worker.run_once())
        reviewed = self.db.list_articles(limit=1)[0]
        self.assertEqual(reviewed["article_kind"], "活动候选")
        self.assertEqual(reviewed["classification_origin"], "ai")
        self.assertEqual(reviewed["ai_confidence"], "high")
        alerts = self.db.alerts_after_id(0)
        self.assertEqual([item["event_type"] for item in alerts], ["ai_confirmed_activity"])
        self.assertFalse(worker.run_once())
        self.assertEqual(len(self.db.alerts_after_id(0)), 1)

    def test_high_confidence_ai_negative_overrides_soft_rule_candidate(self):
        self.assertTrue(self.enqueue("enforce"))
        worker = AIReviewWorker(
            db_path=self.db_path,
            session=FakeSession(provider_response(negative_payload())),
            settings=self.settings("enforce"),
        )
        self.assertTrue(worker.run_once())
        reviewed = self.db.list_articles(limit=1)[0]
        self.assertEqual(reviewed["article_kind"], "新闻/结果")
        self.assertEqual(reviewed["screening_layer"], "D")
        self.assertFalse(reviewed["review_required"])
        self.assertEqual(reviewed["review_reason"], "")
        self.assertEqual(self.db.alerts_after_id(0), [])

    def test_medium_ai_negative_keeps_current_hard_rule_conflict_visible(self):
        with closing(self.db.connect()) as connection, connection:
            connection.execute(
                """
                UPDATE articles SET deadline_at = '2099-08-12T16:00:00+00:00'
                WHERE id = ?
                """,
                (self.article_id,),
            )
        self.assertTrue(self.enqueue("enforce"))
        worker = AIReviewWorker(
            db_path=self.db_path,
            session=FakeSession(provider_response(medium_negative_payload())),
            settings=self.settings("enforce"),
        )
        self.assertTrue(worker.run_once())
        reviewed = self.db.list_articles(limit=1)[0]
        self.assertEqual(reviewed["article_kind"], "待复核")
        self.assertTrue(reviewed["review_required"])
        self.assertEqual(reviewed["review_reason"], "rule_ai_conflict")
        self.assertEqual(
            [item["event_type"] for item in self.db.alerts_after_id(0)],
            ["ai_review_required"],
        )

    def test_twelve_production_conflicts_are_archived_without_alerts(self):
        rows = [
            json.loads(line)
            for line in (FIXTURES / "ai_rule_conflicts_v1.jsonl")
            .read_text(encoding="utf-8")
            .splitlines()
            if line.strip()
        ]
        article_ids = []
        for item in rows:
            payload = article()
            payload.update(
                {
                    "title": item["title"],
                    "url": f"https://mp.weixin.qq.com/s/conflict-{item['id']}",
                    "external_id": f"conflict-{item['id']}",
                    "content_text": "这是已经结束的活动结果报道。",
                    "classification": ClassificationResult(
                        article_kind=item["rule_kind"],
                        second_class_relevance="高",
                        screening_layer=item["rule_layer"],
                        matched_rules=item["matched_rules"],
                        classification_reason="规则候选",
                    ),
                }
            )
            self.db.save_article(self.source_id, payload)
            saved = self.db.article_by_url(payload["url"])
            article_ids.append(int(saved["id"]))
            self.assertTrue(
                self.db.enqueue_ai_review(
                    int(saved["id"]),
                    prompt_version=PROMPT_VERSION,
                    model="deepseek-v4-flash",
                    mode="enforce",
                )
            )
        worker = AIReviewWorker(
            db_path=self.db_path,
            session=FakeSession(provider_response(negative_payload())),
            settings=self.settings("enforce"),
        )
        for _item in rows:
            self.assertTrue(worker.run_once())
        for article_id in article_ids:
            reviewed = self.db.mobile_article(article_id)
            self.assertEqual(reviewed["article_kind"], "新闻/结果")
            self.assertEqual(reviewed["screening_layer"], "D")
            self.assertFalse(reviewed["review_required"])
        self.assertEqual(self.db.alerts_after_id(0), [])

    def test_reconcile_confident_negative_conflict_is_dry_run_idempotent(self):
        self.assertTrue(self.enqueue("enforce"))
        pending = self.db.mobile_article(self.article_id)
        normalized = validate_review(
            negative_payload(), pending, max_input_chars=24000
        )
        with closing(self.db.connect()) as connection, connection:
            connection.execute(
                """
                UPDATE ai_reviews SET state = 'succeeded', result_json = ?,
                    completed_at = '2026-08-19T01:00:00+00:00'
                WHERE article_id = ?
                """,
                (json.dumps(normalized, ensure_ascii=False), self.article_id),
            )
            connection.execute(
                """
                UPDATE articles SET article_kind = '待复核', review_required = 1,
                    review_reason = 'rule_ai_conflict' WHERE id = ?
                """,
                (self.article_id,),
            )
        self.db.queue_alert(
            self.article_id,
            event_type="ai_review_required",
            channel="internal",
            priority="urgent",
            payload={"review_reason": "rule_ai_conflict"},
        )
        before = self.db.mobile_article(self.article_id)

        dry_run = self.db.reconcile_confident_negative_conflicts()
        self.assertEqual([item["article_id"] for item in dry_run], [self.article_id])
        self.assertEqual(
            self.db.mobile_article(self.article_id)["revision"], before["revision"]
        )

        applied = self.db.reconcile_confident_negative_conflicts(apply=True)
        self.assertEqual([item["article_id"] for item in applied], [self.article_id])
        reviewed = self.db.mobile_article(self.article_id)
        self.assertEqual(reviewed["article_kind"], "新闻/结果")
        self.assertFalse(reviewed["review_required"])
        self.assertEqual(reviewed["revision"], before["revision"] + 1)
        with closing(self.db.connect()) as connection:
            alert = connection.execute(
                "SELECT status FROM alerts WHERE article_id = ?",
                (self.article_id,),
            ).fetchone()
        self.assertEqual(alert["status"], "CANCELLED")
        self.assertEqual(self.db.reconcile_confident_negative_conflicts(apply=True), [])

    def test_rule_and_ai_negative_can_be_silently_archived(self):
        with closing(self.db.connect()) as connection, connection:
            connection.execute(
                """
                UPDATE articles SET article_kind = '普通文章', screening_layer = 'D',
                    second_class_relevance = '低' WHERE id = ?
                """,
                (self.article_id,),
            )
        self.assertTrue(self.enqueue("enforce"))
        worker = AIReviewWorker(
            db_path=self.db_path,
            session=FakeSession(provider_response(negative_payload("ordinary"))),
            settings=self.settings("enforce"),
        )
        self.assertTrue(worker.run_once())
        reviewed = self.db.list_articles(limit=1)[0]
        self.assertEqual(reviewed["article_kind"], "普通文章")
        self.assertFalse(reviewed["review_required"])
        self.assertEqual(reviewed["review_reason"], "")
        self.assertEqual(self.db.alerts_after_id(0), [])

    def test_ai_uncertain_requires_visible_manual_review(self):
        self.assertTrue(self.enqueue("enforce"))
        worker = AIReviewWorker(
            db_path=self.db_path,
            session=FakeSession(provider_response(uncertain_payload())),
            settings=self.settings("enforce"),
        )
        self.assertTrue(worker.run_once())
        reviewed = self.db.list_articles(limit=1)[0]
        self.assertTrue(reviewed["review_required"])
        self.assertEqual(reviewed["review_reason"], "ai_uncertain")

    def test_final_ai_failure_requires_review_and_alert_once(self):
        self.assertTrue(self.enqueue("enforce"))
        worker = AIReviewWorker(
            db_path=self.db_path,
            session=FakeSession(error=requests.Timeout()),
            settings=self.settings("enforce", max_attempts=1),
        )
        self.assertFalse(worker.run_once())
        reviewed = self.db.list_articles(limit=1)[0]
        self.assertTrue(reviewed["review_required"])
        self.assertEqual(reviewed["review_reason"], "ai_failed")
        self.assertEqual(
            [item["event_type"] for item in self.db.alerts_after_id(0)],
            ["ai_review_required"],
        )
        self.assertFalse(worker.run_once())
        self.assertEqual(len(self.db.alerts_after_id(0)), 1)

    def test_empty_json_timeout_and_provider_errors_are_bounded(self):
        cases = [
            (FakeSession(provider_response(content="")), "EMPTY_CONTENT"),
            (FakeSession(error=requests.Timeout()), "TIMEOUT"),
            (FakeSession(FakeResponse(401)), "AUTH_401"),
            (FakeSession(FakeResponse(429)), "RATE_LIMIT_429"),
            (FakeSession(FakeResponse(503)), "UPSTREAM_503"),
        ]
        for index, (session, error_code) in enumerate(cases):
            with self.subTest(error_code=error_code):
                if index:
                    with closing(self.db.connect()) as connection, connection:
                        connection.execute("DELETE FROM ai_reviews")
                self.assertTrue(self.enqueue("shadow"))
                worker = AIReviewWorker(
                    db_path=self.db_path,
                    session=session,
                    settings=self.settings("shadow", max_attempts=1),
                )
                self.assertFalse(worker.run_once())
                report = self.db.ai_review_report()[0]
                self.assertEqual(report["state"], "failed")
                self.assertEqual(report["last_error_code"], error_code)

    def test_stale_running_job_is_reclaimed(self):
        self.assertTrue(self.enqueue("shadow"))
        first = self.db.claim_ai_review()
        self.assertEqual(first["review"]["attempts"], 1)
        reclaimed = self.db.claim_ai_review(stale_after_seconds=-1)
        self.assertEqual(reclaimed["review"]["id"], first["review"]["id"])
        self.assertEqual(reclaimed["review"]["attempts"], 2)


if __name__ == "__main__":
    unittest.main()
