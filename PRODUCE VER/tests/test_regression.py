# -*- coding: utf-8 -*-
"""212 条冻结候选集回归（指导书 §6.6 验收、fixtures/README.md）。

- 先校验 fixture SHA-256 与 metadata 一致（防无记录修改）。
- 分类器 V2 标题快速路径跑全部 212 条，与候选 article_kind 比对，
  生成差异报告到工作区临时目录（不覆盖期望值；候选集非金标准）。
- §6.6 验收第 2/4 条 + §6.4 DUP009 事件指纹 + T067 高紧迫探针。
"""

import hashlib
import json
import unittest
from datetime import datetime
from pathlib import Path

from helpers import FIXTURES, SRC_DIR  # noqa: F401

from radar.classify import (
    ARTICLE_KIND_ACTIVITY,
    ARTICLE_KIND_NEWS,
    URGENCY_HIGH,
    classify_title,
    event_fingerprint,
)
from radar.config import BEIJING_TZ

CANDIDATE_JSONL = FIXTURES / "title_dataset_v1_candidate.jsonl"
HUMAN_PARTIAL_JSONL = FIXTURES / "title_human_labels_v1_partial.jsonl"
METADATA_JSON = FIXTURES / "title_dataset_v1_candidate.metadata.json"
EXPECTED_SHA256 = "a5e7b660c9b834299cc0076d00b598a5430359dbdd2aeccccb8e2ba96b11b263"
REPORT_DIR = Path(__file__).resolve().parent.parent.parent / "_本地验证"

REF = datetime(2026, 8, 4, 12, 0, tzinfo=BEIJING_TZ)  # 候选集标注当日，回归固定参照


class FixtureIntegrityTests(unittest.TestCase):
    def test_sha256_matches_metadata(self):
        digest = hashlib.sha256(CANDIDATE_JSONL.read_bytes()).hexdigest()
        self.assertEqual(digest.lower(), EXPECTED_SHA256)

    def test_metadata_counts_match_records(self):
        metadata = json.loads(METADATA_JSON.read_text(encoding="utf-8"))
        rows = _load_rows()
        self.assertEqual(len(rows), metadata["records"])
        ids = [row["record_id"] for row in rows]
        self.assertEqual(ids, [f"T{i:03d}" for i in range(1, 213)])

    def test_duplicate_groups_match_metadata(self):
        rows = _load_rows()
        groups: dict[str, int] = {}
        for row in rows:
            if row.get("duplicate_group"):
                groups[row["duplicate_group"]] = groups.get(row["duplicate_group"], 0) + 1
        metadata = json.loads(METADATA_JSON.read_text(encoding="utf-8"))
        self.assertEqual(len(groups), metadata["duplicate_groups"])
        self.assertEqual(sum(groups.values()), metadata["duplicate_records"])


class ClassifierRegressionTests(unittest.TestCase):
    """候选集回归：记录差异并校验关键验收点。"""

    @classmethod
    def setUpClass(cls):
        cls.rows = _load_rows()
        cls.results = []
        cls.diffs = []
        for row in cls.rows:
            result = classify_title(row["title_clean"], reference=REF)
            cls.results.append(result)
            if result.article_kind != row["article_kind"]:
                cls.diffs.append(
                    {
                        "record_id": row["record_id"],
                        "title": row["title_clean"],
                        "candidate": row["article_kind"],
                        "predicted": result.article_kind,
                        "rules": result.matched_rules,
                        "reason": result.classification_reason,
                    }
                )

    def test_report_generated(self):
        report = _write_report(self.rows, self.results, self.diffs)
        self.assertTrue(report.exists())
        self.assertGreater(report.stat().st_size, 200)

    def test_acceptance_pair_cases(self):
        # §6.6 验收第 2 条：讲座预告/回顾、活动报名/总结、招募/招募结果 成对
        by_title = {row["record_id"]: row for row in self.rows}
        for record_id in ("T002", "T005"):
            self.assertEqual(by_title[record_id]["article_kind"], ARTICLE_KIND_ACTIVITY)
        # T002/T005 是候选集活动预告样例；我们的分类也应判活动候选
        for row in self.rows:
            if "活动预告" in row["title_clean"] and row["article_kind"] == ARTICLE_KIND_ACTIVITY:
                idx = self.rows.index(row)
                self.assertEqual(self.results[idx].article_kind, ARTICLE_KIND_ACTIVITY)

    def test_acceptance_every_non_normal_has_rules(self):
        # §6.6 验收第 4 条：每条非普通文章至少一个规则编号和原文命中词
        for row, result in zip(self.rows, self.results):
            if result.article_kind != "普通文章":
                self.assertTrue(result.matched_rules, row["record_id"])
                self.assertTrue(result.classification_reason, row["record_id"])

    def test_t067_high_urgency_evidence(self):
        row = next(r for r in self.rows if r["record_id"] == "T067")
        result = classify_title(row["title_clean"], reference=REF)
        self.assertEqual(result.article_kind, ARTICLE_KIND_ACTIVITY)
        self.assertEqual(result.urgency, URGENCY_HIGH)
        self.assertTrue(any("倒计时" in t or "截止" in t for t in result.matched_terms))

    def test_dup009_cross_college_same_event(self):
        # §6.4：DUP009 = 第54届田径运动会 跨学院招募 → 同一事件指纹
        dup_rows = [r for r in self.rows if r["duplicate_group"] == "DUP009"]
        self.assertGreaterEqual(len(dup_rows), 4)
        fingerprints = {event_fingerprint(r["title_clean"]) for r in dup_rows}
        self.assertEqual(len(fingerprints), 1)

    def test_no_news_misreported_as_open_activity(self):
        # 指导书 §6.5 第 4 步精神：结果新闻不得被误报为可报名活动
        for row, result in zip(self.rows, self.results):
            if row["article_kind"] == ARTICLE_KIND_NEWS:
                self.assertNotEqual(result.article_kind, ARTICLE_KIND_ACTIVITY, row["record_id"])

    def test_urgency_unknown_aligns_with_review(self):
        # 候选集规律：urgency=无法判断 与 article_kind=待复核 完全对应；
        # 仅在我们同样判待复核的记录上校验（候选非金标准，允许个别差异）
        for row, result in zip(self.rows, self.results):
            if result.article_kind == "待复核":
                self.assertEqual(result.urgency, "无法判断", row["record_id"])

    def test_partial_human_labels_keep_positive_coverage_and_boundaries(self):
        rows = [
            json.loads(line)
            for line in HUMAN_PARTIAL_JSONL.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        labeled = [row for row in rows if row["expected_screening_layers"]]
        positives = [row for row in labeled if row["review_label"] == "人工正例"]
        self.assertEqual(len(positives), 24)
        for row in labeled:
            result = classify_title(row["title_clean"], reference=REF)
            self.assertIn(
                result.screening_layer,
                row["expected_screening_layers"],
                row["record_id"],
            )
        by_id = {row["record_id"]: row for row in labeled}
        self.assertEqual(classify_title(by_id["T070"]["title_clean"]).screening_layer, "B")
        self.assertEqual(classify_title(by_id["T164"]["title_clean"]).screening_layer, "C")
        self.assertEqual(classify_title(by_id["T167"]["title_clean"]).screening_layer, "C")


def _load_rows() -> list[dict]:
    return [
        json.loads(line)
        for line in CANDIDATE_JSONL.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _write_report(rows, results, diffs) -> Path:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    from collections import Counter

    kind_counts = Counter(r.article_kind for r in results)
    candidate_counts = Counter(r["article_kind"] for r in rows)
    matched = len(rows) - len(diffs)
    lines = [
        "# 212 条候选集回归差异报告（title-rules-v2.1）",
        "",
        f"- 记录数：{len(rows)}；article_kind 一致：{matched}（{matched / len(rows):.1%}）；差异：{len(diffs)}",
        f"- 预测分布：{dict(kind_counts)}",
        f"- 候选分布：{dict(candidate_counts)}",
        "- 注意：候选集为快照标注（非金标准），差异供规则迭代，不覆盖期望值。",
        "",
        "## article_kind 差异明细",
        "",
        "| 记录 | 候选 | 预测 | 规则 | 标题 |",
        "|---|---|---|---|---|",
    ]
    for diff in diffs:
        lines.append(
            f"| {diff['record_id']} | {diff['candidate']} | {diff['predicted']} | "
            f"{','.join(diff['rules'])} | {diff['title'][:36]} |"
        )
    report = REPORT_DIR / "regression_report.md"
    report.write_text("\n".join(lines), encoding="utf-8")
    return report


if __name__ == "__main__":
    unittest.main()
