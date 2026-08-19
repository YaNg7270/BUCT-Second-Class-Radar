# -*- coding: utf-8 -*-
"""分类器 V2 单元测试（指导书 §6.2/§6.3/§6.5/§6.6）。"""

import unittest
from datetime import datetime

from helpers import SRC_DIR  # noqa: F401

from radar.classify import (
    ARTICLE_KIND_ACTIVITY,
    ARTICLE_KIND_NEWS,
    ARTICLE_KIND_NORMAL,
    ARTICLE_KIND_REVIEW,
    RULE_VERSION,
    URGENCY_HIGH,
    URGENCY_MID,
    URGENCY_NONE,
    URGENCY_UNKNOWN,
    classify_title,
    event_fingerprint,
    refine_with_body,
)
from radar.config import BEIJING_TZ

REF = datetime(2026, 8, 4, 12, 0, tzinfo=BEIJING_TZ)


class ClassifyKindTests(unittest.TestCase):
    """§6.6.2 验收第 2 条：成对用例必须通过。"""

    def test_pair_preview_vs_review(self):
        self.assertEqual(classify_title("讲座预告｜材料讲坛").article_kind, ARTICLE_KIND_ACTIVITY)
        self.assertEqual(classify_title("材料讲坛｜讲座回顾：尼龙的发展").article_kind, ARTICLE_KIND_NEWS)

    def test_pair_signup_vs_summary(self):
        self.assertEqual(classify_title("活动报名｜宿舍学长招募").article_kind, ARTICLE_KIND_ACTIVITY)
        self.assertEqual(classify_title("活动总结｜暑期实践圆满结束").article_kind, ARTICLE_KIND_NEWS)

    def test_pair_recruit_vs_recruit_result(self):
        self.assertEqual(classify_title("志愿者招募｜第45届大赛志愿者").article_kind, ARTICLE_KIND_ACTIVITY)
        self.assertEqual(classify_title("志愿者招募名单公布").article_kind, ARTICLE_KIND_NEWS)

    def test_closed_phrase_result_publish(self):
        self.assertEqual(classify_title("报名结果公示").article_kind, ARTICLE_KIND_NEWS)
        self.assertEqual(classify_title("公示｜生命学院宿舍学长名单公示").article_kind, ARTICLE_KIND_NEWS)

    def test_reopen_after_result_publish(self):
        result = classify_title("结果公示后开放报名")
        self.assertEqual(result.article_kind, ARTICLE_KIND_ACTIVITY)
        self.assertTrue(result.needs_body_review)

    def test_countdown_signup(self):
        result = classify_title("倒计时1天，报名即将截止", reference=REF)
        self.assertEqual(result.article_kind, ARTICLE_KIND_ACTIVITY)
        self.assertEqual(result.urgency, URGENCY_HIGH)
        self.assertTrue(result.matched_terms)

    def test_explicit_deadline_soon(self):
        result = classify_title("活动报名｜xx竞赛", reference=REF)
        result = refine_with_body(
            "活动报名｜xx竞赛",
            result,
            "报名截止时间：2026年8月5日",
            {"deadline": "2026年8月5日"},
            reference=REF,
        )
        self.assertEqual(result.article_kind, ARTICLE_KIND_ACTIVITY)
        self.assertEqual(result.urgency, URGENCY_HIGH)

    def test_compound_activity_wins(self):
        result = classify_title("竞赛获奖团队经验分享会预告")
        self.assertEqual(result.article_kind, ARTICLE_KIND_ACTIVITY)
        self.assertTrue(result.needs_body_review)

    def test_ambiguous_lecture(self):
        result = classify_title("材料讲坛")
        self.assertEqual(result.article_kind, ARTICLE_KIND_REVIEW)
        self.assertEqual(result.urgency, URGENCY_UNKNOWN)
        self.assertIn("RULE_AMBIGUOUS_NEEDS_BODY", result.matched_rules)

    def test_ambiguous_completion_words(self):
        for title in ("化学工程学院组织学生参观展览", "我院开展本科生学业导师"):
            self.assertEqual(classify_title(title).article_kind, ARTICLE_KIND_REVIEW)

    def test_no_signal_normal(self):
        self.assertEqual(classify_title("小暑｜小暑到，盛夏始").article_kind, ARTICLE_KIND_NORMAL)
        self.assertEqual(classify_title("山野寻趣·心寄自然").article_kind, ARTICLE_KIND_NORMAL)

    def test_truncated_needs_body(self):
        result = classify_title("能实践育人新范式——北京化工大学化学工…")
        self.assertEqual(result.article_kind, ARTICLE_KIND_REVIEW)
        self.assertIn("RULE_TRUNCATED_NEEDS_BODY", result.matched_rules)

    def test_truncated_with_entrance_stays_activity(self):
        result = classify_title("宿舍学长招募|材料科学与工程学院2026级宿舍")
        self.assertEqual(result.article_kind, ARTICLE_KIND_ACTIVITY)
        self.assertEqual(result.urgency, URGENCY_MID)

    def test_fair_recruit_pairs(self):
        result = classify_title("招募", reference=REF)
        self.assertEqual(result.article_kind, ARTICLE_KIND_ACTIVITY)
        self.assertEqual(result.urgency, URGENCY_MID)


class ClassifyUrgencyTests(unittest.TestCase):
    def test_high_only_with_evidence(self):
        for title in ("今日截止！xx报名", "名额有限，先到先得", "仅限20人", "倒计时3天"):
            result = classify_title(title, reference=REF)
            self.assertEqual(result.article_kind, ARTICLE_KIND_ACTIVITY)
            self.assertEqual(result.urgency, URGENCY_HIGH, title)

    def test_entrance_no_deadline_medium(self):
        self.assertEqual(classify_title("活动报名｜xx", reference=REF).urgency, URGENCY_MID)

    def test_preview_only_none(self):
        result = classify_title("活动预告｜生命学院暑期社会实践经验分享会")
        self.assertEqual(result.article_kind, ARTICLE_KIND_ACTIVITY)
        self.assertEqual(result.urgency, URGENCY_NONE)

    def test_urgent_words_alone_never_high(self):
        # §6.3：通知/大赛/竞赛/来啦/等你来 单独出现不得判高
        for title in ("大赛通知", "竞赛通知", "活动等你来"):
            self.assertEqual(classify_title(title, reference=REF).urgency, URGENCY_MID, title)
        self.assertEqual(
            classify_title("活动来啦", reference=REF).urgency, URGENCY_UNKNOWN
        )

    def test_non_activity_never_high(self):
        result = classify_title("今日截止提醒——结果公示")
        self.assertEqual(result.article_kind, ARTICLE_KIND_NEWS)
        self.assertEqual(result.urgency, URGENCY_NONE)


class ClassifyRelevanceTests(unittest.TestCase):
    def test_boundary_not_high_relevance(self):
        # §6.5：山野寻趣·心寄自然 / 凝心筑心，共赴暖阳 不得判高相关
        self.assertNotEqual(classify_title("山野寻趣·心寄自然").second_class_relevance, "高")
        self.assertNotEqual(classify_title("凝心筑心，共赴暖阳").second_class_relevance, "高")

    def test_entrance_high_relevance(self):
        self.assertEqual(classify_title("志愿者招募").second_class_relevance, "高")

    def test_result_low_relevance(self):
        self.assertEqual(classify_title("讲座回顾｜圆满结束").second_class_relevance, "低")

    def test_review_unknown_relevance(self):
        self.assertEqual(classify_title("材料讲坛").second_class_relevance, "无法判断")


class ClassifyAuditTests(unittest.TestCase):
    def test_non_normal_has_rules_and_terms(self):
        # §6.6 验收第 4 条：每条非普通文章至少一个规则编号和原文命中词
        for title in ("活动报名｜xx", "讲座回顾", "材料讲坛", "截断标题…"):
            result = classify_title(title)
            self.assertTrue(result.matched_rules, title)
            self.assertTrue(result.classification_reason, title)
            self.assertEqual(result.rule_version, RULE_VERSION)

    def test_dimensions_multilabel(self):
        result = classify_title("篮球赛 + 音乐节 + 志愿服务")
        self.assertIn("体", result.dimensions)
        self.assertIn("美", result.dimensions)
        self.assertIn("劳", result.dimensions)

    def test_dimensions_lecture(self):
        self.assertIn("智", classify_title("学术讲座").dimensions)


class RefineWithBodyTests(unittest.TestCase):
    def test_review_upgraded_by_body_entrance(self):
        title_result = classify_title("材料讲坛")
        result = refine_with_body(
            "材料讲坛",
            title_result,
            "活动报名：请扫描二维码填写问卷",
            {"deadline": ""},
            reference=REF,
        )
        self.assertEqual(result.article_kind, ARTICLE_KIND_ACTIVITY)
        self.assertIn("RULE_BODY_SIGNUP", result.matched_rules)

    def test_news_upgraded_by_future_time(self):
        title_result = classify_title("讲座回顾")
        result = refine_with_body(
            "讲座回顾",
            title_result,
            "报名截止时间：2026年9月1日",
            {"deadline": "2026年9月1日"},
            reference=REF,
        )
        self.assertEqual(result.article_kind, ARTICLE_KIND_ACTIVITY)

    def test_activity_not_downgraded_by_body_result(self):
        title_result = classify_title("活动报名｜xx")
        result = refine_with_body(
            "活动报名｜xx",
            title_result,
            "活动圆满结束，感谢参与",
            {"deadline": ""},
            reference=REF,
        )
        self.assertEqual(result.article_kind, ARTICLE_KIND_ACTIVITY)

    def test_yearless_activity_time_label_is_weak_activity_evidence(self):
        title_result = classify_title("材料讲坛")
        result = refine_with_body(
            "材料讲坛",
            title_result,
            "活动时间：8月20日",  # 无年份 → 不作未来判定
            {"activity_time": "8月20日"},
            reference=REF,
        )
        self.assertEqual(result.article_kind, ARTICLE_KIND_ACTIVITY)
        self.assertEqual(result.screening_layer, "B")
        self.assertIn("RULE_BODY_ACTIVITY_INFO", result.matched_rules)

    def test_activity_location_and_info_labels_are_body_evidence(self):
        for body in ("活动地点：昌平校区A201", "活动信息：请关注后续安排"):
            with self.subTest(body=body):
                result = refine_with_body(
                    "学院近期安排",
                    classify_title("学院近期安排"),
                    body,
                    {},
                    reference=REF,
                )
                self.assertEqual(result.article_kind, ARTICLE_KIND_ACTIVITY)
                self.assertEqual(result.screening_layer, "B")

    def test_verified_qr_needs_participation_context(self):
        title = "学院近期安排"
        with_context = refine_with_body(
            title,
            classify_title(title),
            "请扫描二维码查看活动安排",
            {},
            reference=REF,
            has_verified_qr=True,
        )
        self.assertEqual(with_context.article_kind, ARTICLE_KIND_ACTIVITY)
        self.assertIn("RULE_BODY_QR", with_context.matched_rules)

        without_context = refine_with_body(
            title,
            classify_title(title),
            "欢迎关注学院公众号",
            {},
            reference=REF,
            has_verified_qr=True,
        )
        self.assertEqual(without_context.article_kind, ARTICLE_KIND_NORMAL)

    def test_chem_college_qr_position_variants_are_recognized(self):
        title = "学院近期安排"
        for body in (
            "请扫描上方二维码即可参与答题",
            "扫描下方二维码即可参与答题",
        ):
            with self.subTest(body=body):
                result = refine_with_body(
                    title,
                    classify_title(title),
                    body,
                    {},
                    reference=REF,
                    has_verified_qr=True,
                )
                self.assertEqual(result.article_kind, ARTICLE_KIND_ACTIVITY)
                self.assertEqual(result.screening_layer, "B")
                self.assertIn("RULE_BODY_QR", result.matched_rules)

    def test_chem_college_second_class_certification_is_direct_evidence(self):
        result = refine_with_body(
            "学院近期安排",
            classify_title("学院近期安排"),
            "活动奖励：第二课堂智育讲座认证一次",
            {},
            reference=REF,
        )
        self.assertEqual(result.article_kind, ARTICLE_KIND_ACTIVITY)
        self.assertEqual(result.screening_layer, "B")
        self.assertEqual(result.second_class_relevance, "高")
        self.assertIn("智", result.dimensions)
        self.assertIn("RULE_BODY_SECOND_CLASS", result.matched_rules)

    def test_chem_college_labor_hours_are_direct_evidence(self):
        result = refine_with_body(
            "学院近期安排",
            classify_title("学院近期安排"),
            "所有参与同学经认定完赛后可获得2小时劳育时长",
            {},
            reference=REF,
        )
        self.assertEqual(result.article_kind, ARTICLE_KIND_ACTIVITY)
        self.assertEqual(result.second_class_relevance, "高")
        self.assertIn("劳", result.dimensions)
        self.assertIn("RULE_BODY_SECOND_CLASS", result.matched_rules)

    def test_result_news_not_upgraded_by_structure_or_qr(self):
        result = refine_with_body(
            "讲座回顾",
            classify_title("讲座回顾"),
            "活动时间：2025年5月1日；活动地点：报告厅；扫描二维码查看回顾",
            {"activity_time": "2025年5月1日", "location": "报告厅"},
            reference=REF,
            has_verified_qr=True,
        )
        self.assertEqual(result.article_kind, ARTICLE_KIND_NEWS)

    def test_result_news_not_upgraded_by_old_second_class_certification(self):
        result = refine_with_body(
            "活动回顾｜讲座圆满结束",
            classify_title("活动回顾｜讲座圆满结束"),
            "本次活动已结束，参与者获得第二课堂智育讲座认证一次",
            {},
            reference=REF,
        )
        self.assertEqual(result.article_kind, ARTICLE_KIND_NEWS)

    def test_body_upgrade_consistency(self):
        # 真实数据场景：人物专访标题无信号 → 正文含"申报"升级为活动候选
        title_result = classify_title("江洋洋！从北化实验室走出的“大国工匠”")
        self.assertEqual(title_result.article_kind, ARTICLE_KIND_NORMAL)
        result = refine_with_body(
            "江洋洋！从北化实验室走出的“大国工匠”",
            title_result,
            "项目申报：请于8月10日前完成提交",
            {"deadline": ""},
            reference=REF,
        )
        self.assertEqual(result.article_kind, ARTICLE_KIND_ACTIVITY)
        self.assertIn("RULE_BODY_SIGNUP", result.matched_rules)
        self.assertTrue(result.matched_terms)  # 升级后记录正文命中词
        self.assertEqual(result.urgency, URGENCY_MID)  # 正文入口 → 紧迫性中


class EventFingerprintTests(unittest.TestCase):
    def test_cross_college_track_meet_same_event(self):
        # §6.4：同一田径运动会，不同学院标题 → 同一指纹
        t1 = "北京化工大学第54届田径运动会化学工程学院参赛招募"
        t2 = "北京化工大学第五十四届田径运动会材料科学与工程学院参赛招募"
        t3 = "北京化工大学第54届田径运动会生命学院参赛招募"
        self.assertEqual(event_fingerprint(t1), event_fingerprint(t2))
        self.assertEqual(event_fingerprint(t2), event_fingerprint(t3))

    def test_different_events_differ(self):
        self.assertNotEqual(
            event_fingerprint("萌芽杯科技创新大赛"),
            event_fingerprint("化工原理竞赛"),
        )


if __name__ == "__main__":
    unittest.main()
