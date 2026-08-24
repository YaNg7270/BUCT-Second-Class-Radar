#!/usr/bin/env python3
"""Authenticated loopback smoke check; never prints credentials or pairing codes."""

from __future__ import annotations

import os
import sys
import time

import requests


BASE_URL = "http://127.0.0.1:8765"


def require(response: requests.Response, expected: int) -> dict:
    if response.status_code != expected:
        raise RuntimeError(f"{response.request.method} {response.url}: HTTP {response.status_code}")
    return response.json()


def main() -> int:
    admin_token = os.environ.get("RADAR_ADMIN_TOKEN", "").strip()
    if not admin_token:
        raise RuntimeError("RADAR_ADMIN_TOKEN is not configured")
    admin_headers = {
        "Authorization": f"Bearer {admin_token}",
        "X-CSRF-Token": admin_token,
    }

    health = require(requests.get(f"{BASE_URL}/healthz", timeout=5), 200)
    if not health.get("database_writable") or health.get("schema_version") != 8:
        raise RuntimeError("database health check failed")

    snapshot = require(
        requests.get(
            f"{BASE_URL}/api/v1/platform/second-class/activities", timeout=5
        ),
        200,
    )
    if snapshot.get("api_version") != "platform-api-v1":
        raise RuntimeError("platform snapshot API version mismatch")
    activities = snapshot.get("activities")
    if not isinstance(activities, list) or snapshot.get("count") != len(activities):
        raise RuntimeError("platform snapshot count mismatch")
    if any(item.get("screening_layer") != "A" for item in activities):
        raise RuntimeError("platform snapshot returned a non-A activity")
    changes = require(
        requests.get(
            f"{BASE_URL}/api/v1/platform/second-class/changes",
            params={"cursor": 0, "limit": 1},
            timeout=5,
        ),
        200,
    )
    if changes.get("api_version") != "platform-api-v1":
        raise RuntimeError("platform delta API version mismatch")
    if not isinstance(changes.get("changes"), list) or not isinstance(
        changes.get("next_cursor"), int
    ):
        raise RuntimeError("platform delta contract mismatch")

    refresh = requests.post(f"{BASE_URL}/api/refresh", headers=admin_headers, timeout=5)
    if refresh.status_code == 429:
        raise RuntimeError("refresh rate limit prevented smoke check")
    request_id = require(refresh, 202)["request_id"]
    refresh_state = "PENDING"
    for _ in range(20):
        time.sleep(1)
        status = require(
            requests.get(
                f"{BASE_URL}/api/refresh/{request_id}",
                headers={"Authorization": f"Bearer {admin_token}"},
                timeout=5,
            ),
            200,
        )
        refresh_state = status["status"]
        if refresh_state in {"COMPLETED", "FAILED"}:
            break
    if refresh_state != "COMPLETED":
        raise RuntimeError(f"cross-process refresh ended as {refresh_state}")

    pairing = require(
        requests.post(
            f"{BASE_URL}/api/admin/pairing-codes",
            headers=admin_headers,
            timeout=5,
        ),
        201,
    )
    paired = require(
        requests.post(
            f"{BASE_URL}/api/v1/pair",
            headers={"X-Radar-API-Version": "mobile-api-v1"},
            json={
                "pairing_code": pairing["pairing_code"],
                "device_id": "deployment-smoke",
            },
            timeout=5,
        ),
        200,
    )
    device_headers = {
        "Authorization": f"Bearer {paired['device_token']}",
        "X-Radar-API-Version": "mobile-api-v1",
    }
    require(
        requests.post(
            f"{BASE_URL}/api/v1/devices/register",
            headers=device_headers,
            json={"reg_id": "deployment-smoke-reg-id", "app_version": "smoke"},
            timeout=5,
        ),
        200,
    )
    briefs = require(
        requests.get(f"{BASE_URL}/api/v1/briefs", headers=device_headers, timeout=5),
        200,
    )
    cursor = ""
    page_count = 0
    while True:
        page_count += 1
        if page_count > 100:
            raise RuntimeError("Android pagination exceeded 100 pages")
        if briefs.get("api_version") != "mobile-api-v1":
            raise RuntimeError("mobile API version mismatch")
        page_items = briefs.get("briefs")
        if not isinstance(page_items, list):
            raise RuntimeError("Android briefs contract mismatch")
        for brief in page_items:
            if not isinstance(brief.get("review_required"), bool):
                raise RuntimeError("review_required contract mismatch")
            if brief.get("review_reason", "") not in {
                "",
                "rule_ai_conflict",
                "ai_uncertain",
                "ai_failed",
            }:
                raise RuntimeError("review_reason contract mismatch")
        next_cursor = briefs.get("next_cursor")
        has_more = briefs.get("has_more")
        if not next_cursor or not isinstance(has_more, bool):
            raise RuntimeError("Android cursor contract mismatch")
        if not has_more:
            cursor = next_cursor
            break
        if next_cursor == cursor:
            raise RuntimeError("Android cursor did not advance")
        cursor = next_cursor
        briefs = require(
            requests.get(
                f"{BASE_URL}/api/v1/briefs",
                headers=device_headers,
                params={"cursor": cursor, "limit": 50},
                timeout=5,
            ),
            200,
        )
    caught_up = require(
        requests.get(
            f"{BASE_URL}/api/v1/briefs",
            headers=device_headers,
            params={"cursor": cursor, "limit": 50},
            timeout=5,
        ),
        200,
    )
    if not caught_up.get("briefs") and caught_up.get("next_cursor") != cursor:
        raise RuntimeError("Android high-water cursor did not remain stable")
    require(
        requests.post(
            f"{BASE_URL}/api/admin/devices/{paired['device_id']}/revoke",
            headers=admin_headers,
            timeout=5,
        ),
        200,
    )
    if requests.get(f"{BASE_URL}/api/v1/briefs", headers=device_headers, timeout=5).status_code != 401:
        raise RuntimeError("revoked device token remained valid")

    print(
        "LOOPBACK_SMOKE_OK platform=OK refresh=COMPLETED pair=OK "
        "cursor=OK register=OK revoke=OK"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
