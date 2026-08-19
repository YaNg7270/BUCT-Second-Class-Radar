# -*- coding: utf-8 -*-
"""Reapply the current AI enforce policy to stored successful rule conflicts."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from radar.config import DEFAULT_DB_PATH  # noqa: E402
from radar.db import Database  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="重算已成功但被旧策略标记为规则冲突的 AI 结果"
    )
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH))
    parser.add_argument(
        "--apply",
        action="store_true",
        help="执行修改；省略时只列出候选，不写数据库",
    )
    args = parser.parse_args(argv)

    rows = Database(Path(args.db)).reconcile_confident_negative_conflicts(
        apply=args.apply
    )
    mode = "APPLY" if args.apply else "DRY_RUN"
    print(
        f"AI_CONFLICT_RECONCILE mode={mode} candidates={len(rows)} "
        f"queued_alerts={sum(item['queued_alerts'] for item in rows)}"
    )
    for item in rows:
        print(
            f"article_id={item['article_id']} confidence={item['confidence']} "
            f"decision={item['decision']} {item['from_kind']}->{item['to_kind']} "
            f"queued_alerts={item['queued_alerts']} title={item['title']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
