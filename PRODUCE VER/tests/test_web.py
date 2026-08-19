# -*- coding: utf-8 -*-
"""web.py 集成测试：路由、安全头、认证/CSRF/限流、HTML 转义（§9）。"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from helpers import SRC_DIR, make_config  # noqa: F401

from radar.db import Database, now_iso_utc
from radar.classify import ClassificationResult
from radar.web import create_app

BASE_ARTICLE = {
    "title": "活动报名｜测试",
    "url": "https://mp.weixin.qq.com/s/abc",
    "published_at": "2026-08-04T02:00:00+00:00",
    "summary": "",
    "content_text": "活动报名：测试",
    "account_name": "北化生物圈",
    "source_verification": "verified",
    "provider": "feedwe",
    "external_id": "f1",
    "classification": ClassificationResult(article_kind="活动候选", urgency="中"),
}


class WebTests(unittest.TestCase):
    def setUp(self):
        self.env_patch = patch.dict("os.environ", {"FEEDWE_API_KEY": ""})
        self.env_patch.start()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.config_path = make_config(
            self.root, min_refresh_interval_seconds=5
        )
        self.db = Database(self.root / "data" / "radar.db")
        self.db.initialize()
        self.db.sync_sources(
            [{"name": "北化生物圈", "enabled": True, "provider": "feedwe"}]
        )
        self.source_id = self.db.source_id("北化生物圈")
        self.db.write_collector_runtime(
            status="idle", heartbeat_at=now_iso_utc(), version="test"
        )
        self.app = create_app(
            self.config_path,
            self.root / "data" / "radar.db",
            admin_token="test-admin-token",
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.tmp.cleanup()
        self.env_patch.stop()

    def test_index_renders_with_disclaimer(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("二课类别仅为程序候选", response.get_data(as_text=True))

    def test_security_headers(self):
        response = self.client.get("/")
        for header in (
            "Content-Security-Policy",
            "X-Content-Type-Options",
            "X-Frame-Options",
            "Referrer-Policy",
        ):
            self.assertIn(header, response.headers)

    def test_static_served(self):
        for path in ("/static/radar.css", "/static/radar.js"):
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200)
            response.close()

    def test_api_status(self):
        response = self.client.get("/api/status")
        payload = response.get_json()
        self.assertFalse(payload["feedwe_key_configured"])
        self.assertTrue(payload["sources"])
        self.assertIn("ai", payload)
        self.assertFalse(payload["ai"]["key_configured"])

    def test_ai_shadow_report_requires_admin_and_exports_rule_snapshot(self):
        self.db.save_article(self.source_id, dict(BASE_ARTICLE))
        article_id = self.db.list_articles(limit=1)[0]["id"]
        self.db.enqueue_ai_review(
            article_id,
            prompt_version="ai-review-v1",
            model="deepseek-v4-flash",
            mode="shadow",
        )
        self.assertEqual(self.client.get("/api/admin/ai/reviews").status_code, 401)
        headers = {"Authorization": "Bearer test-admin-token"}
        payload = self.client.get("/api/admin/ai/reviews", headers=headers).get_json()
        self.assertEqual(payload["reviews"][0]["rule_snapshot"]["article_kind"], "活动候选")
        csv_response = self.client.get(
            "/api/admin/ai/reviews?format=csv", headers=headers
        )
        self.assertEqual(csv_response.status_code, 200)
        self.assertIn("rule_article_kind", csv_response.get_data(as_text=True))

    def test_admin_retry_creates_current_prompt_version_without_deleting_history(self):
        self.db.save_article(self.source_id, dict(BASE_ARTICLE))
        article_id = self.db.list_articles(limit=1)[0]["id"]
        self.db.enqueue_ai_review(
            article_id,
            prompt_version="ai-review-v1",
            model="deepseek-v4-flash",
            mode="enforce",
        )
        from contextlib import closing

        with closing(self.db.connect()) as connection, connection:
            connection.execute(
                "UPDATE ai_reviews SET state = 'failed', attempts = 3 WHERE article_id = ?",
                (article_id,),
            )
        headers = {
            "Authorization": "Bearer test-admin-token",
            "X-CSRF-Token": "test-admin-token",
        }
        response = self.client.post(
            f"/api/admin/ai/reviews/{article_id}/retry", headers=headers
        )
        self.assertEqual(response.status_code, 200)
        with closing(self.db.connect()) as connection:
            rows = connection.execute(
                "SELECT prompt_version, state, rule_snapshot FROM ai_reviews WHERE article_id = ? ORDER BY id",
                (article_id,),
            ).fetchall()
        self.assertEqual(
            [(row["prompt_version"], row["state"]) for row in rows],
            [("ai-review-v1", "failed"), ("ai-review-v2", "pending")],
        )
        import json

        self.assertEqual(json.loads(rows[1]["rule_snapshot"])["article_kind"], "活动候选")

    def test_api_articles_filters(self):
        self.db.save_article(self.source_id, dict(BASE_ARTICLE))
        payload = self.client.get("/api/articles?kind=activity").get_json()
        self.assertEqual(len(payload["articles"]), 1)
        # 未核验来源不进入活动简报
        unverified = dict(BASE_ARTICLE)
        unverified["source_verification"] = "unverified"
        unverified["external_id"] = "f2"
        unverified["url"] = "https://mp.weixin.qq.com/s/other"
        unverified["content_text"] = "未核验来源的不同正文"
        self.db.save_article(self.source_id, unverified)
        payload = self.client.get("/api/articles?kind=activity").get_json()
        self.assertEqual(len(payload["articles"]), 1)
        self.assertEqual(
            self.client.get("/api/articles?kind=unverified").get_json()["articles"][0][
                "title"
            ],
            "活动报名｜测试",
        )

    def test_api_articles_escapes_link_scheme(self):
        article = dict(BASE_ARTICLE)
        article["signup_url"] = "javascript:alert(1)"
        self.db.save_article(self.source_id, article)
        row = self.client.get("/api/articles").get_json()["articles"][0]
        self.assertEqual(row["signup_url"], "")  # §9 链接只接受 http/https

    def test_healthz_fields(self):
        response = self.client.get("/healthz")
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        for key in (
            "status",
            "database",
            "schema_version",
            "heartbeat_at",
            "heartbeat_stale",
            "feedwe_consecutive_failures",
            "awaiting_parse",
            "parse_failed",
        ):
            self.assertIn(key, payload)

    def test_refresh_requires_token(self):
        # 已配置令牌时：缺失/错误令牌 → 401
        self.assertEqual(self.client.post("/api/refresh").status_code, 401)
        self.assertEqual(
            self.client.post(
                "/api/refresh", headers={"Authorization": "Bearer wrong"}
            ).status_code,
            401,
        )
        # 未配置令牌时：管理接口直接拒绝 403（§9）
        app = create_app(
            self.config_path,
            self.root / "data" / "radar.db",
            admin_token="",
        )
        self.assertEqual(app.test_client().post("/api/refresh").status_code, 403)

    def test_refresh_with_token_and_csrf(self):
        headers = {
            "Authorization": "Bearer test-admin-token",
            "X-CSRF-Token": "test-admin-token",
        }
        response = self.client.post("/api/refresh", headers=headers)
        self.assertEqual(response.status_code, 202)
        request_id = response.get_json()["request_id"]
        status = self.client.get(
            f"/api/refresh/{request_id}",
            headers={"Authorization": "Bearer test-admin-token"},
        )
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.get_json()["status"], "PENDING")

    def test_refresh_min_interval(self):
        headers = {
            "Authorization": "Bearer test-admin-token",
            "X-CSRF-Token": "test-admin-token",
        }
        self.assertEqual(self.client.post("/api/refresh", headers=headers).status_code, 202)
        self.assertEqual(self.client.post("/api/refresh", headers=headers).status_code, 429)

    def test_refresh_is_cross_process_request(self):
        app = create_app(
            self.config_path,
            self.root / "data" / "radar.db",
            admin_token="test-admin-token",
        )
        client = app.test_client()
        headers = {
            "Authorization": "Bearer test-admin-token",
            "X-CSRF-Token": "test-admin-token",
        }
        response = client.post("/api/refresh", headers=headers)
        self.assertEqual(response.status_code, 202)
        request_id = response.get_json()["request_id"]
        claimed = self.db.claim_control_request()
        self.assertEqual(claimed["id"], request_id)
        self.db.finish_control_request(request_id, success=True, result={"inserted": 0})
        status = client.get(
            f"/api/refresh/{request_id}",
            headers={"Authorization": "Bearer test-admin-token"},
        ).get_json()
        self.assertEqual(status["status"], "COMPLETED")

    def test_alerts_after_id(self):
        self.db.save_article(self.source_id, dict(BASE_ARTICLE))
        self.db.queue_alert(1, payload={"api": "mobile-api-v1"})
        payload = self.client.get("/api/alerts?after_id=0").get_json()
        self.assertEqual(len(payload["alerts"]), 1)
        self.assertEqual(self.client.get("/api/alerts?after_id=1").get_json()["alerts"], [])

    def test_healthz_rejects_stale_collector_heartbeat(self):
        self.db.write_collector_runtime(
            status="idle", heartbeat_at="2000-01-01T00:00:00+00:00", version="test"
        )
        response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 503)
        self.assertTrue(response.get_json()["heartbeat_stale"])

    def test_not_found_and_method_not_allowed(self):
        self.assertEqual(self.client.get("/nope").status_code, 404)
        self.assertEqual(self.client.post("/api/articles").status_code, 405)


if __name__ == "__main__":
    unittest.main()
