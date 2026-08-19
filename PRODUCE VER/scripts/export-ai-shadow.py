# -*- coding: utf-8 -*-
"""Export the auditable DeepSeek shadow comparison table as UTF-8 CSV."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from radar.config import DEFAULT_DB_PATH  # noqa: E402
from radar.db import Database  # noqa: E402


FIELDS = (
    "article_id",
    "source_name",
    "title",
    "mode",
    "state",
    "rule_article_kind",
    "rule_layer",
    "ai_decision",
    "ai_participation_status",
    "ai_second_class_candidate",
    "ai_confidence",
    "ai_dimensions",
    "accepted",
    "reason",
    "evidence",
    "last_error_code",
    "human_label",
    "human_note",
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH))
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    database = Database(Path(args.db))
    rows = database.ai_review_report(limit=1000)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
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
                    "rule_layer": snapshot.get("screening_layer", ""),
                    "ai_decision": result.get("decision", ""),
                    "ai_participation_status": result.get("participation_status", ""),
                    "ai_second_class_candidate": result.get("second_class_candidate", ""),
                    "ai_confidence": result.get("confidence", ""),
                    "ai_dimensions": json.dumps(result.get("dimensions", []), ensure_ascii=False),
                    "accepted": result.get("accepted", ""),
                    "reason": result.get("reason", ""),
                    "evidence": json.dumps(result.get("evidence", []), ensure_ascii=False),
                    "last_error_code": item.get("last_error_code", ""),
                    "human_label": "",
                    "human_note": "",
                }
            )
    print(f"AI_SHADOW_EXPORTED rows={len(rows)} path={output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
