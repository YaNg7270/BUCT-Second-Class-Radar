# -*- coding: utf-8 -*-
"""mobile-api-v1 pairing, auth, incremental sync, media and delivery tests."""

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from helpers import SRC_DIR, make_config  # noqa: F401

from radar.classify import ClassificationResult
from radar.db import Database
from radar.web import create_app

API_HEADERS = {"X-Radar-API-Version": "mobile-api-v1"}


def article(external_id: str = "f1", url: str = "https://mp.weixin.qq.com/s/a") -> dict:
    return {
        "title": "活动报名｜测试讲座",
        "url": url,
        "published_at": "2026-08-05T01:00:00+00:00",
        "summary": "测试摘要",
        "content_text": "报名开始时间：2026年8月6日 09:30",
        "account_name": "北化生物圈",
        "source_verification": "verified",
        "provider": "feedwe",
        "external_id": external_id,
        "fields": {
            "registration_start_raw": "2026年8月6日 09:30",
            "registration_start_at": "2026-08-06T09:30+08:00",
            "registration_start_resolution": "explicit",
            "activity_time": "",
            "activity_time_at": "",
            "activity_time_resolution": "unknown",
            "deadline": "",
            "deadline_at": "",
            "deadline_resolution": "unknown",
            "location": "",
            "signup_url": "",
        },
        "classification": ClassificationResult(
            article_kind="活动候选",
            second_class_relevance="高",
            urgency="中",
            dimensions=["智"],
            screening_layer="A",
        ),
    }


class MobileApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env_patch = patch.dict("os.environ", {"FEEDWE_API_KEY": ""})
        self.env_patch.start()
        self.media_patch = patch("radar.web.MEDIA_DIR", self.root / "media")
        self.media_patch.start()
        self.config_path = make_config(self.root)
        self.db_path = self.root / "data" / "radar.db"
        self.db = Database(self.db_path)
        self.db.initialize()
        self.db.sync_sources(
            [{"name": "北化生物圈", "enabled": True, "provider": "feedwe"}]
        )
        self.source_id = self.db.source_id("北化生物圈")
        self.app = create_app(
            self.config_path, self.db_path, admin_token="admin-test-token"
        )
        self.client = self.app.test_client()
        self.admin_headers = {
            "Authorization": "Bearer admin-test-token",
            "X-CSRF-Token": "admin-test-token",
        }

    def tearDown(self):
        self.media_patch.stop()
        self.env_patch.stop()
        self.tmp.cleanup()

    def _pair(self) -> tuple[dict, dict[str, str]]:
        created = self.client.post(
            "/api/admin/pairing-codes", headers=self.admin_headers
        )
        self.assertEqual(created.status_code, 201)
        code = created.get_json()["pairing_code"]
        paired = self.client.post(
            "/api/v1/pair",
            headers=API_HEADERS,
            json={"pairing_code": code, "device_id": "android-installation-1"},
        )
        self.assertEqual(paired.status_code, 200)
        payload = paired.get_json()
        headers = {
            **API_HEADERS,
            "Authorization": f"Bearer {payload['device_token']}",
        }
        self.assertEqual(
            self.client.post(
                "/api/v1/pair",
                headers=API_HEADERS,
                json={"pairing_code": code, "device_id": "android-installation-1"},
            ).status_code,
            401,
        )
        return payload, headers

    def test_mobile_json_endpoints_require_api_version(self):
        created = self.client.post(
            "/api/admin/pairing-codes", headers=self.admin_headers
        ).get_json()
        response = self.client.post(
            "/api/v1/pair",
            json={"pairing_code": created["pairing_code"], "device_id": "device-1"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"]["code"], "API_VERSION_REQUIRED")

    def test_empty_sync_returns_non_empty_high_water_cursor(self):
        _, headers = self._pair()
        response = self.client.get("/api/v1/briefs?limit=50", headers=headers)
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["briefs"], [])
        self.assertTrue(payload["next_cursor"])
        self.assertFalse(payload["has_more"])

        caught_up = self.client.get(
            f"/api/v1/briefs?cursor={payload['next_cursor']}&limit=50",
            headers=headers,
        ).get_json()
        self.assertEqual(caught_up["briefs"], [])
        self.assertEqual(caught_up["next_cursor"], payload["next_cursor"])
        self.assertFalse(caught_up["has_more"])

    def test_multi_page_cursor_and_android_dto_shape(self):
        _, headers = self._pair()
        for index in range(3):
            self.db.save_article(
                self.source_id,
                article(
                    external_id=f"page-{index}",
                    url=f"https://mp.weixin.qq.com/s/page-{index}",
                ),
            )
        first = self.client.get("/api/v1/briefs?limit=2", headers=headers).get_json()
        self.assertEqual(len(first["briefs"]), 2)
        self.assertTrue(first["has_more"])
        self.assertTrue(first["next_cursor"])
        brief = first["briefs"][0]
        self.assertEqual(brief["source"], {"id": self.source_id, "name": "北化生物圈"})
        self.assertEqual(brief["classification_origin"], "rule")
        self.assertEqual(brief["ai_review_state"], "disabled")
        self.assertEqual(brief["ai_confidence"], "")
        self.assertFalse(brief["review_required"])
        self.assertEqual(brief["review_reason"], "")
        self.assertIsNone(brief["deadline"]["normalized"])

        second = self.client.get(
            f"/api/v1/briefs?cursor={first['next_cursor']}&limit=2",
            headers=headers,
        ).get_json()
        self.assertEqual(len(second["briefs"]), 1)
        self.assertFalse(second["has_more"])
        self.assertNotEqual(second["next_cursor"], first["next_cursor"])

    def test_invalid_cursor_uses_409_contract_error(self):
        _, headers = self._pair()
        response = self.client.get("/api/v1/briefs?cursor=broken", headers=headers)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()["error"]["code"], "CURSOR_INVALID")

    def test_pair_register_reuse_and_revoke(self):
        paired, headers = self._pair()
        with closing(self.db.connect()) as connection:
            row = connection.execute("SELECT * FROM devices").fetchone()
        self.assertNotEqual(row["token_hash"], paired["device_token"])
        self.assertEqual(row["client_device_id"], "android-installation-1")
        response = self.client.post(
            "/api/v1/devices/register",
            headers=headers,
            json={"reg_id": "test-reg-id", "app_version": "1.0"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["device_id"], paired["device_id"])
        revoked = self.client.post(
            f"/api/admin/devices/{paired['device_id']}/revoke",
            headers=self.admin_headers,
        )
        self.assertEqual(revoked.status_code, 200)
        self.assertEqual(self.client.get("/api/v1/briefs", headers=headers).status_code, 401)

    def test_incremental_briefs_filters_and_revision(self):
        _, headers = self._pair()
        self.db.save_article(self.source_id, article())
        first = self.client.get("/api/v1/briefs?screening_layer=A", headers=headers)
        self.assertEqual(first.status_code, 200)
        payload = first.get_json()
        self.assertEqual(len(payload["briefs"]), 1)
        brief = payload["briefs"][0]
        self.assertEqual(brief["registration_start"]["resolution"], "explicit")
        self.assertEqual(brief["registration_start"]["normalized"], "2026-08-06T09:30+08:00")
        cursor = payload["next_cursor"]
        self.assertEqual(
            self.client.get(f"/api/v1/briefs?cursor={cursor}", headers=headers).get_json()["briefs"],
            [],
        )
        self.db.update_article_details(
            "https://mp.weixin.qq.com/s/a", article(), "verified"
        )
        revised = self.client.get(
            f"/api/v1/briefs?cursor={cursor}", headers=headers
        ).get_json()["briefs"]
        self.assertEqual(len(revised), 1)
        self.assertEqual(revised[0]["revision"], 2)
        self.assertEqual(
            self.client.get("/api/v1/briefs?bad=1", headers=headers).status_code,
            400,
        )
        self.assertEqual(
            self.client.get("/api/v1/briefs?cursor=broken", headers=headers).status_code,
            409,
        )

    def test_delivery_receipts_are_idempotent_and_device_scoped(self):
        _, headers = self._pair()
        self.client.post(
            "/api/v1/devices/register", headers=headers, json={"reg_id": "reg-one"}
        )
        self.db.save_article(self.source_id, article())
        self.db.queue_alert(1, channel="internal")
        self.assertEqual(self.db.fanout_internal_alerts(), 1)
        alert = self.db.dispatchable_alerts()[0]
        alert_id = alert["id"]
        for endpoint in ("received", "received", "opened", "opened"):
            response = self.client.post(
                f"/api/v1/deliveries/{alert_id}/{endpoint}", headers=headers
            )
            self.assertEqual(response.status_code, 200)
        with closing(self.db.connect()) as connection:
            row = connection.execute("SELECT * FROM alerts WHERE id = ?", (alert_id,)).fetchone()
        self.assertEqual(row["status"], "OPENED")
        self.assertTrue(row["device_received_at"])
        self.assertTrue(row["opened_at"])

    def test_media_requires_device_auth_and_serves_cached_file(self):
        _, headers = self._pair()
        self.db.save_article(self.source_id, article())
        media_root = self.root / "media"
        target = media_root / "1" / "poster.png"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"\x89PNG\r\n\x1a\nfixture")
        media_id, _ = self.db.add_media(
            1,
            purpose="poster",
            storage_path="1/poster.png",
            mime_type="image/png",
            size_bytes=15,
            width=10,
            height=10,
            sha256="fixture",
            qr_status="poster_fallback",
        )
        brief = self.client.get("/api/v1/briefs/1", headers=headers).get_json()
        self.assertEqual(
            brief["signup_media"],
            [
                {
                    "media_id": media_id,
                    "role": "poster",
                    "display_order": 0,
                    "decoded_url": "",
                }
            ],
        )
        self.assertEqual(
            self.client.get(f"/api/v1/media/{media_id}", headers=API_HEADERS).status_code,
            401,
        )
        response = self.client.get(
            f"/api/v1/media/{media_id}",
            headers={"Authorization": headers["Authorization"]},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Content-Type"], "image/png")
        response.close()


if __name__ == "__main__":
    unittest.main()
