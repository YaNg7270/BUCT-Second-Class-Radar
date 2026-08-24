# -*- coding: utf-8 -*-
"""Public A-layer snapshot, delta, migration and media contract tests."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from helpers import PROJECT_ROOT, make_config

from radar.classify import ClassificationResult
from radar.db import Database
from radar.web import create_app


def article(
    external_id: str,
    *,
    layer: str = "A",
    urgency: str = "中",
    discovered_at: str = "2026-08-05T01:00:00+00:00",
) -> dict:
    return {
        "title": f"活动报名｜{external_id}",
        "url": f"https://mp.weixin.qq.com/s/{external_id}",
        "normalized_url": f"https://mp.weixin.qq.com/s/{external_id}",
        "published_at": "2026-08-05T00:30:00+00:00",
        "discovered_at": discovered_at,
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
            "location": "昌平校区",
            "signup_url": "https://example.edu.cn/signup",
        },
        "classification": ClassificationResult(
            article_kind="活动候选" if layer == "A" else "待复核",
            second_class_relevance="高",
            urgency=urgency,
            dimensions=["智"],
            screening_layer=layer,
        ),
    }


class PlatformApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.env_patch = patch.dict("os.environ", {"FEEDWE_API_KEY": ""})
        self.env_patch.start()
        self.media_patch = patch("radar.web.MEDIA_DIR", self.root / "media")
        self.media_patch.start()
        self.config_path = make_config(self.root)
        self.db_path = self.root / "data" / "radar.db"
        self.db = Database(self.db_path)
        self.assertEqual(self.db.initialize(), list(range(1, 9)))
        self.db.sync_sources(
            [{"name": "北化生物圈", "enabled": True, "provider": "feedwe"}]
        )
        self.source_id = self.db.source_id("北化生物圈")
        self.app = create_app(self.config_path, self.db_path)
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.media_patch.stop()
        self.env_patch.stop()
        self.tmp.cleanup()

    def _save(self, payload: dict) -> int:
        created, _ = self.db.save_article(self.source_id, payload)
        self.assertTrue(created)
        with closing(self.db.connect()) as connection:
            return int(
                connection.execute(
                    "SELECT id FROM articles WHERE external_id = ?",
                    (payload["external_id"],),
                ).fetchone()[0]
            )

    def test_empty_snapshot_is_public_and_has_cursor(self) -> None:
        response = self.client.get("/api/v1/platform/second-class/activities")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["api_version"], "platform-api-v1")
        self.assertEqual(payload["activities"], [])
        self.assertEqual(payload["count"], 0)
        self.assertEqual(payload["cursor"], 0)
        self.assertTrue(payload["generated_at"])

    def test_snapshot_returns_all_and_only_a_in_app_order(self) -> None:
        older_high = self._save(
            article(
                "older-high",
                urgency="高",
                discovered_at="2025-01-01T00:00:00+00:00",
            )
        )
        newer_medium = self._save(
            article(
                "newer-medium",
                urgency="中",
                discovered_at="2026-08-05T03:00:00+00:00",
            )
        )
        self._save(article("not-a", layer="B"))

        payload = self.client.get(
            "/api/v1/platform/second-class/activities"
        ).get_json()
        self.assertEqual(payload["count"], 2)
        self.assertEqual(
            [item["id"] for item in payload["activities"]],
            [older_high, newer_medium],
        )
        activity = payload["activities"][0]
        self.assertEqual(activity["api_version"], "platform-api-v1")
        self.assertEqual(activity["screening_layer"], "A")
        self.assertEqual(
            activity["source"],
            {"id": self.source_id, "name": "北化生物圈"},
        )
        self.assertEqual(activity["registration_start"]["resolution"], "explicit")
        self.assertEqual(activity["location"], "昌平校区")
        self.assertEqual(payload["cursor"], 2)

    def test_snapshot_cursor_catches_later_insert(self) -> None:
        self._save(article("before-snapshot"))
        snapshot = self.client.get(
            "/api/v1/platform/second-class/activities"
        ).get_json()
        later_id = self._save(article("after-snapshot"))
        delta = self.client.get(
            f"/api/v1/platform/second-class/changes?cursor={snapshot['cursor']}"
        ).get_json()
        self.assertEqual(len(delta["changes"]), 1)
        self.assertEqual(delta["changes"][0]["operation"], "upsert")
        self.assertEqual(delta["changes"][0]["id"], later_id)

    def test_snapshot_transaction_does_not_miss_concurrent_insert(self) -> None:
        before_id = self._save(article("before-concurrent-snapshot"))
        snapshot_connection = self.db.connect()
        writer = Database(self.db_path)
        source_id = self.source_id
        inserted: dict[str, int] = {}

        class InsertBeforeArticleQuery:
            def __init__(self, connection):
                self.connection = connection
                self.did_insert = False

            def execute(self, sql, parameters=()):
                if (
                    not self.did_insert
                    and "WHERE a.screening_layer = 'A'" in sql
                ):
                    self.did_insert = True
                    created, _ = writer.save_article(
                        source_id, article("during-concurrent-snapshot")
                    )
                    self_test.assertTrue(created)
                    with closing(writer.connect()) as connection:
                        inserted["id"] = int(
                            connection.execute(
                                "SELECT id FROM articles WHERE external_id = ?",
                                ("during-concurrent-snapshot",),
                            ).fetchone()[0]
                        )
                return self.connection.execute(sql, parameters)

            def commit(self):
                return self.connection.commit()

            def close(self):
                return self.connection.close()

        self_test = self
        wrapped = InsertBeforeArticleQuery(snapshot_connection)
        with patch.object(self.db, "connect", return_value=wrapped):
            rows, cursor = self.db.platform_activity_snapshot()
        self.assertEqual([row["id"] for row in rows], [before_id])
        delta = self.db.platform_activity_changes(cursor)
        self.assertEqual(len(delta), 1)
        self.assertEqual(delta[0]["article_id"], inserted["id"])
        self.assertIsNotNone(delta[0]["article"])

    def test_incremental_upsert_update_enter_remove_and_delete(self) -> None:
        activity_id = self._save(article("lifecycle"))
        first = self.client.get(
            "/api/v1/platform/second-class/changes?cursor=0"
        ).get_json()
        self.assertEqual(first["changes"][0]["operation"], "upsert")
        self.assertEqual(first["changes"][0]["activity"]["revision"], 1)
        cursor = first["next_cursor"]

        self.db.update_article_details(
            "https://mp.weixin.qq.com/s/lifecycle", article("lifecycle"), "verified"
        )
        updated = self.client.get(
            f"/api/v1/platform/second-class/changes?cursor={cursor}"
        ).get_json()
        self.assertEqual(updated["changes"][0]["operation"], "upsert")
        self.assertEqual(updated["changes"][0]["revision"], 2)
        cursor = updated["next_cursor"]

        with closing(self.db.connect()) as connection, connection:
            connection.execute(
                """
                UPDATE articles SET screening_layer = 'B', revision = revision + 1,
                    updated_at = '2026-08-05T04:00:00+00:00' WHERE id = ?
                """,
                (activity_id,),
            )
        removed = self.client.get(
            f"/api/v1/platform/second-class/changes?cursor={cursor}"
        ).get_json()
        self.assertEqual(removed["changes"][0]["operation"], "remove")
        self.assertNotIn("activity", removed["changes"][0])
        cursor = removed["next_cursor"]

        inactive_id = self._save(article("enters-a", layer="B"))
        unchanged = self.client.get(
            f"/api/v1/platform/second-class/changes?cursor={cursor}"
        ).get_json()
        self.assertEqual(unchanged["changes"], [])
        self.assertEqual(unchanged["next_cursor"], cursor)
        with closing(self.db.connect()) as connection, connection:
            connection.execute(
                """
                UPDATE articles SET screening_layer = 'A', revision = revision + 1,
                    updated_at = '2026-08-05T05:00:00+00:00' WHERE id = ?
                """,
                (inactive_id,),
            )
        entered = self.client.get(
            f"/api/v1/platform/second-class/changes?cursor={cursor}"
        ).get_json()
        self.assertEqual(entered["changes"][0]["operation"], "upsert")
        cursor = entered["next_cursor"]

        with closing(self.db.connect()) as connection, connection:
            connection.execute("DELETE FROM articles WHERE id = ?", (inactive_id,))
        deleted = self.client.get(
            f"/api/v1/platform/second-class/changes?cursor={cursor}"
        ).get_json()
        self.assertEqual(deleted["changes"][0]["operation"], "remove")

    def test_incremental_pagination_empty_and_validation(self) -> None:
        for index in range(3):
            self._save(article(f"page-{index}"))
        first = self.client.get(
            "/api/v1/platform/second-class/changes?cursor=0&limit=2"
        ).get_json()
        self.assertEqual(len(first["changes"]), 2)
        self.assertTrue(first["has_more"])
        self.assertEqual(
            [item["sequence"] for item in first["changes"]], [1, 2]
        )
        repeated = self.client.get(
            "/api/v1/platform/second-class/changes?cursor=0&limit=2"
        ).get_json()
        self.assertEqual(repeated, first)
        second = self.client.get(
            f"/api/v1/platform/second-class/changes?cursor={first['next_cursor']}&limit=2"
        ).get_json()
        self.assertEqual(len(second["changes"]), 1)
        self.assertFalse(second["has_more"])
        caught_up = self.client.get(
            f"/api/v1/platform/second-class/changes?cursor={second['next_cursor']}"
        ).get_json()
        self.assertEqual(caught_up["changes"], [])
        self.assertEqual(caught_up["next_cursor"], second["next_cursor"])

        for query in ("cursor=broken", "cursor=-1", "limit=0", "limit=101"):
            response = self.client.get(
                f"/api/v1/platform/second-class/changes?{query}"
            )
            self.assertEqual(response.status_code, 400)
        self.assertEqual(
            self.client.get(
                "/api/v1/platform/second-class/changes?unexpected=1"
            ).status_code,
            400,
        )

    def test_platform_media_is_limited_to_current_a(self) -> None:
        active_id = self._save(article("active-media"))
        inactive_id = self._save(article("inactive-media", layer="B"))
        media_root = self.root / "media"
        active_target = media_root / str(active_id) / "poster.png"
        inactive_target = media_root / str(inactive_id) / "poster.png"
        for target in (active_target, inactive_target):
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"\x89PNG\r\n\x1a\nfixture")
        active_media, _ = self.db.add_media(
            active_id,
            purpose="poster",
            storage_path=f"{active_id}/poster.png",
            mime_type="image/png",
            size_bytes=15,
            width=10,
            height=10,
            sha256="active-fixture",
            qr_status="poster_fallback",
        )
        inactive_media, _ = self.db.add_media(
            inactive_id,
            purpose="poster",
            storage_path=f"{inactive_id}/poster.png",
            mime_type="image/png",
            size_bytes=15,
            width=10,
            height=10,
            sha256="inactive-fixture",
            qr_status="poster_fallback",
        )
        response = self.client.get(
            f"/api/v1/platform/second-class/media/{active_media}"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Content-Type"], "image/png")
        response.close()
        self.assertEqual(
            self.client.get(
                f"/api/v1/platform/second-class/media/{inactive_media}"
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get("/api/v1/platform/second-class/media/999999").status_code,
            404,
        )

    def test_document_contract_parses_and_matches_runtime(self) -> None:
        activity_id = self._save(article("document-contract"))
        contract_path = PROJECT_ROOT / "docs" / "platform-api.openapi.yaml"
        contract = json.loads(contract_path.read_text(encoding="utf-8"))
        expected_paths = {
            "/api/v1/platform/second-class/activities",
            "/api/v1/platform/second-class/changes",
            "/api/v1/platform/second-class/media/{media_id}",
        }
        self.assertEqual(set(contract["paths"]), expected_paths)
        self.assertEqual(contract["info"]["version"], "platform-api-v1")
        snapshot = self.client.get(
            "/api/v1/platform/second-class/activities"
        ).get_json()
        self.assertEqual(snapshot["activities"][0]["id"], activity_id)
        required = set(
            contract["components"]["schemas"]["Activity"]["required"]
        )
        self.assertTrue(required.issubset(snapshot["activities"][0]))
        guide = (PROJECT_ROOT / "docs" / "platform-api-v1.md").read_text(
            encoding="utf-8"
        )
        for path in expected_paths:
            self.assertIn(path.replace("{media_id}", "9001"), guide)


class PlatformMigrationTests(unittest.TestCase):
    def test_schema_8_backfills_only_existing_a(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            migrations = root / "migrations"
            migrations.mkdir()
            for version in range(1, 8):
                source = next((PROJECT_ROOT / "migrations").glob(f"{version:03d}_*.sql"))
                shutil.copyfile(source, migrations / source.name)
            database = Database(
                root / "radar.db",
                migrations_dir=migrations,
                backup_dir=root / "backups",
            )
            self.assertEqual(database.initialize(), list(range(1, 8)))
            database.sync_sources(
                [{"name": "北化生物圈", "enabled": True, "provider": "feedwe"}]
            )
            source_id = database.source_id("北化生物圈")
            database.save_article(source_id, article("existing-a"))
            database.save_article(source_id, article("existing-b", layer="B"))

            migration = PROJECT_ROOT / "migrations" / "008_platform_activity_api.sql"
            shutil.copyfile(migration, migrations / migration.name)
            self.assertEqual(database.initialize(), [8])
            with closing(database.connect()) as connection:
                rows = connection.execute(
                    "SELECT article_id, revision FROM platform_activity_changes ORDER BY sequence"
                ).fetchall()
            self.assertEqual([(int(row[0]), int(row[1])) for row in rows], [(1, 1)])


if __name__ == "__main__":
    unittest.main()
