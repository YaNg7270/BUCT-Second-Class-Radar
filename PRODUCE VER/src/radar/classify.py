# -*- coding: utf-8 -*-
"""分类器 V2（指导书 §6.6）。

四个独立输出：article_kind / second_class_relevance / urgency / dimensions，
另附审计字段：matched_rules / matched_terms / classification_reason /
classification_confidence / rule_version。

决策顺序（§6.6 优先级伪代码）：
1. 标题存在有效新参与入口或明确未来预告 → 活动候选
2. 标题存在强结果信号 → 新闻/结果
3. 正文存在有效参与入口、明确未来时间或尚未到期的截止时间 → 活动候选
4. 正文存在强结果信号 → 新闻/结果
5. 标题或正文只存在歧义词 → 待复核
6. 其余 → 普通文章

原则：标题信号优先，正文只做补充/升级；封闭短语（报名结果/招募名单等）
不触发参与入口；候选结果仅供简报展示，不代表学校正式认定。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from .config import BEIJING_TZ, URGENCY_DEADLINE_WINDOW_HOURS

RULE_VERSION = "title-body-rules-v2.3"

SCREENING_A = "A"
SCREENING_B = "B"
SCREENING_C = "C"
SCREENING_D = "D"

ARTICLE_KIND_ACTIVITY = "活动候选"
ARTICLE_KIND_NEWS = "新闻/结果"
ARTICLE_KIND_NORMAL = "普通文章"
ARTICLE_KIND_REVIEW = "待复核"

RELEVANCE_HIGH = "高"
RELEVANCE_MID = "中"
RELEVANCE_LOW = "低"
RELEVANCE_UNKNOWN = "无法判断"

URGENCY_HIGH = "高"
URGENCY_MID = "中"
URGENCY_NONE = "无"
URGENCY_UNKNOWN = "无法判断"

CONFIDENCE_HIGH = "高"
CONFIDENCE_MID = "中"
CONFIDENCE_LOW = "低"

# ---- 强参与入口（§6.2 修正后名单）----
STRONG_ACTIVITY_TERMS = (
    "报名通道开启", "报名开始啦", "报名开始", "报名通道",
    "活动报名", "志愿报名", "报名通知", "报名开启", "开放报名",
    "志愿者招募", "参赛招募", "讲师招募", "活动招募", "志愿招募", "宿舍学长招募",
    "作品征集", "毕业致谢征集", "征集",
    "申报", "遴选", "换届遴选", "评比",
    "投票开启", "等你投票",
    "邀您参与", "邀请函", "诚邀", "邀您", "邀你",
    "参赛", "预约", "认领", "认领启动",
    "等你来", "等你来战", "来战", "来袭",
    "大赛", "挑战赛", "竞答", "竞赛", "校赛",
    "双选会", "招聘会", "专场招聘",
    "实训营",
    "招募", "报名",
)

# 明确未来预告（无参与动词但有预告语义 → 活动候选，紧迫性至多"无"）
FUTURE_PREVIEW_TERMS = ("活动预告", "讲座预告", "分享会预告", "预告")

# ---- 强结果信号（§6.2）----
STRONG_RESULT_TERMS = (
    "活动总结", "讲座回顾", "盛典回顾", "结果公示", "名单公示", "公示",
    "成功举办", "成功开展", "顺利举行", "圆满结束", "圆满落幕", "圆满收官",
    "喜报", "获奖", "获评", "入选", "荣获佳绩", "表彰",
    "回顾", "总结", "刊发", "发表",
    "名单公布", "结果公布",
    "组织学生集中观看", "组织师生前往", "组织学生赴",
)

# ---- 歧义词（不能单独决定，§6.2）----
AMBIGUOUS_TERMS = (
    "开展", "召开", "举办", "组织", "举行", "承办",
    "通知", "志愿", "实践", "讲座", "讲坛", "分享会", "宣讲",
    "活动", "计划", "项目", "培训", "大讲堂", "团体辅导", "心理健康季",
    "来啦", "启幕", "启动", "上线", "主题学习", "团课", "团日",
    "主题教育", "参观", "观看", "学习", "教育日", "特辑",
)

# ---- 正文结构化活动信号 ----
# 这些标签只用于正文完善，不参与标题快速路径。经确定性解码的标准二维码
# 还必须有报名/参与语境，避免把公众号关注码误当成活动报名码。
BODY_ACTIVITY_LABELS = (
    "活动时间", "活动地点", "活动信息", "活动简介", "活动形式",
    "活动对象", "活动奖励", "活动认证", "参与方式", "报名方式",
    "报名通道", "报名问卷",
)
BODY_QR_CONTEXT_TERMS = (
    "扫描二维码", "识别二维码", "扫码报名", "二维码报名", "报名二维码",
    "扫码参与", "扫码预约", "扫码填写", "活动二维码",
)
BODY_QR_CONTEXT_PATTERN = re.compile(
    r"(?:扫描|识别)(?:上方|下方|文中|页面内)?(?:的)?二维码"
    r"(?:即可)?(?:进行)?(?:报名|参与|答题|填写|预约)"
    r"|扫码(?:报名|参与|答题|填写|预约|进群|进入)"
)
BODY_SECOND_CLASS_PATTERN = re.compile(
    r"第二课堂.{0,16}(?:认证|认定|学时|时长)|(?:劳育|志愿)时长"
)

# ---- 封闭短语：其中的参与词不触发入口（§6.6 有效参与入口定义）----
CLOSED_PHRASES = (
    "报名结果", "报名名单", "招募结果", "招募名单",
    "已截止", "报名已结束",
    "选拔结果", "评选结果", "投票结果",
)
# 文本中出现"已截止/已结束"时，全部参与词视为失效（如"报名已截止"）
CLOSED_MARKERS = ("已截止", "已结束")

# ---- 高紧迫证据（§6.3，只认明确时限/名额证据）----
HIGH_URGENCY_TERMS = (
    "今日截止", "明日截止", "截止今日", "截止明日",
    "倒计时", "名额有限", "仅限", "先到先得", "报满即止",
)
URGENCY_QUOTA_PATTERN = re.compile(r"仅限\s*\d+\s*[人个名]?|名额\s*\d+")
COUNTDOWN_PATTERN = re.compile(r"倒计时\s*\d+\s*天")

# ---- 相关性（§6.6）----
RELEVANCE_HIGH_BOOST_TERMS = (
    "志愿", "培训", "双选会", "招聘会", "就业", "音乐节", "讲座",
    "竞赛", "大赛", "挑战赛", "竞答", "实践", "招募", "报名",
    "征集", "参赛", "实验室", "科创", "科技创新",
)
RELEVANCE_MID_BOOST_TERMS = (
    "教育日", "劳动节", "团课", "心理", "文化", "艺术", "毕业季",
    "国家安全", "主题", "特辑", "手作", "计划", "宣讲", "福利",
    "自然", "书", "音乐", "晚会", "展览", "参观", "农耕",
)

# ---- 五育维度（沿用 Demo 映射并按候选集词频扩展）----
DIMENSION_KEYWORDS = {
    "德": ("团日", "党团", "思政", "德育", "青年大学习", "主题教育", "公益", "党建",
           "换届", "遴选", "团课", "国家安全", "入党", "党员", "志愿之星"),
    "智": ("学术", "智育", "讲座", "竞赛", "科创", "创新", "创业", "论文", "大赛",
           "学科", "知识问答", "科技", "挑战赛", "竞答", "金相", "化工设计", "笔记"),
    "体": ("体育", "运动", "健康", "心理", "跑步", "篮球", "足球", "田径",
           "运动会", "拔河", "团体辅导", "心灵", "减压"),
    "美": ("美育", "艺术", "文化", "音乐", "书画", "观展", "摄影", "音乐节",
           "歌王", "唱将", "歌曲", "晚会", "钩织", "手作", "拼豆", "拍立得",
           "花卉", "画笔", "书法", "非遗", "话剧"),
    "劳": ("劳动", "志愿", "实践", "服务", "社会实践", "宿舍卫生", "农耕",
           "劳育", "勤工", "清洁", "募集"),
}

# ---- 事件级去重指纹（§6.4）----
COLLEGE_TOKENS = (
    "生命学院", "生命科学与技术学院", "化学工程学院", "材料科学与工程学院",
    "材料学院", "化工学院", "经济管理学院", "信息科学与技术学院",
)
_TRUNCATED_PATTERN = re.compile(r"…|\.\.\.|\.\.$")


def _is_truncated(title: str) -> bool:
    """标题截断判定（OCR 局部不清的近似信号）。"""
    return bool(_TRUNCATED_PATTERN.search(title or ""))


def _matched_terms(text: str, terms: tuple[str, ...]) -> list[str]:
    return [term for term in terms if term in text]


def _has_valid_entrance(text: str) -> tuple[bool, list[str]]:
    """有效参与入口：命中强参与词，且不处于封闭语境。

    封闭判定三层：
    ① 文本含"已截止/已结束"闭合标记（如"报名已截止"）；
    ② 参与词出现在封闭短语窗口内（如"报名结果"中的"报名"）；
    ③ 参与词后 6 字内出现 结果/公示/名单/公布（如"征集设计结果公示"中的
       "征集"为已完成动作，不构成新入口）。
    """
    if any(marker in text for marker in CLOSED_MARKERS):
        return False, []
    matched: list[str] = []
    for term in STRONG_ACTIVITY_TERMS:
        for match in re.finditer(re.escape(term), text):
            start, end = match.span()
            suppressed = False
            # ④ 承办/举办 组织语义后接 大赛/竞赛 → 办赛新闻而非学生入口（T207）
            if term in ("大赛", "竞赛", "挑战赛", "竞答", "校赛") and re.search(
                r"承办.{0,24}$", text[:start]
            ):
                suppressed = True
            for phrase in CLOSED_PHRASES:
                phrase_start = text.find(phrase)
                while phrase_start != -1:
                    if phrase_start < end and start < phrase_start + len(phrase):
                        suppressed = True
                        break
                    phrase_start = text.find(phrase, phrase_start + 1)
                if suppressed:
                    break
            if not suppressed:
                suffix = text[end : end + 6]
                if any(marker in suffix for marker in ("结果", "公示", "名单", "公布")):
                    suppressed = True
            if not suppressed:
                matched.append(term)
                break
    return bool(matched), matched


def _title_urgency_evidence(title: str) -> list[str]:
    """标题中的明确时限/名额证据（§6.3 高紧迫判定 + 活动候选激活）。"""
    evidence = _matched_terms(title, HIGH_URGENCY_TERMS)
    if COUNTDOWN_PATTERN.search(title):
        evidence.append("倒计时N天")
    if URGENCY_QUOTA_PATTERN.search(title):
        evidence.append("明确名额")
    return evidence


def _has_future_preview(title: str) -> tuple[bool, list[str]]:
    matched = [term for term in FUTURE_PREVIEW_TERMS if term in title]
    return bool(matched), matched


def _body_activity_evidence(
    body: str, *, has_verified_qr: bool
) -> tuple[bool, list[str], list[str], list[str]]:
    """返回正文结构、已核验二维码和直接二课认定证据。"""
    labels = _matched_terms(body, BODY_ACTIVITY_LABELS)
    qr_terms: list[str] = []
    if has_verified_qr:
        qr_terms = _matched_terms(body, BODY_QR_CONTEXT_TERMS)
        qr_terms.extend(
            match.group(0) for match in BODY_QR_CONTEXT_PATTERN.finditer(body)
        )
        qr_terms = list(dict.fromkeys(qr_terms))
    second_class_terms = [
        match.group(0) for match in BODY_SECOND_CLASS_PATTERN.finditer(body)
    ]
    return (
        bool(labels or qr_terms or second_class_terms),
        labels,
        qr_terms,
        second_class_terms,
    )


def _parse_explicit_future(
    value: str, reference: datetime | None = None
) -> bool:
    """仅带明确年份的日期可作未来判定；无年份日期不作为事实（§6.6）。"""
    if not value or not re.search(r"20\d{2}", value):
        return False
    reference = reference or datetime.now(BEIJING_TZ)
    match = re.search(r"(20\d{2})[年./-](\d{1,2})[月./-](\d{1,2})", value)
    if not match:
        return False
    try:
        candidate = datetime(
            int(match.group(1)), int(match.group(2)), int(match.group(3)),
            tzinfo=BEIJING_TZ,
        )
    except ValueError:
        return False
    return candidate.date() >= reference.date()


def _deadline_soon(value: str, reference: datetime | None = None) -> bool:
    """明确截止时间不足 48 小时 → 高紧迫（§6.3）。"""
    if not value or not re.search(r"20\d{2}", value):
        return False
    reference = reference or datetime.now(BEIJING_TZ)
    match = re.search(r"(20\d{2})[年./-](\d{1,2})[月./-](\d{1,2})", value)
    if not match:
        return False
    try:
        deadline = datetime(
            int(match.group(1)), int(match.group(2)), int(match.group(3)),
            tzinfo=BEIJING_TZ,
        )
    except ValueError:
        return False
    remaining = (deadline - reference).total_seconds()
    return 0 <= remaining <= URGENCY_DEADLINE_WINDOW_HOURS * 3600


def _urgency(
    article_kind: str,
    title: str,
    body: str,
    fields: dict[str, str],
    reference: datetime | None,
) -> tuple[str, list[str]]:
    if article_kind == ARTICLE_KIND_REVIEW:
        return URGENCY_UNKNOWN, []
    if article_kind != ARTICLE_KIND_ACTIVITY:
        # 紧迫性只对有参与入口的活动候选有意义（§6.3）
        return URGENCY_NONE, []
    high_terms = _title_urgency_evidence(title) + _matched_terms(
        body, HIGH_URGENCY_TERMS
    )
    if COUNTDOWN_PATTERN.search(title + "\n" + body):
        high_terms.append("倒计时N天")
    if URGENCY_QUOTA_PATTERN.search(title + "\n" + body):
        high_terms.append("明确名额")
    if _deadline_soon(fields.get("deadline", ""), reference):
        high_terms.append("截止时间不足48小时")
    if high_terms:
        return URGENCY_HIGH, high_terms
    # §6.3：有参与入口但无临近截止证据 → 至多中；仅预告 → 无
    entrance_terms_title: list[str] = []
    entrance_ok_title, entrance_terms_title = _has_valid_entrance(title)
    entrance_ok_body, entrance_terms_body = _has_valid_entrance(body)
    if entrance_ok_title:
        return URGENCY_MID, entrance_terms_title[:3]
    if entrance_ok_body:
        return URGENCY_MID, entrance_terms_body[:3]
    return URGENCY_NONE, []


def _relevance(
    article_kind: str, title: str, source_verified: bool
) -> tuple[str, str]:
    if article_kind == ARTICLE_KIND_REVIEW:
        return RELEVANCE_UNKNOWN, "待复核记录，相关性无法判断"
    if article_kind == ARTICLE_KIND_NEWS:
        return RELEVANCE_LOW, "结果/新闻类，无学生参与入口"
    if article_kind == ARTICLE_KIND_ACTIVITY:
        entrance_ok, entrance_terms = _has_valid_entrance(title)
        boost = [
            t for t in RELEVANCE_HIGH_BOOST_TERMS if t in title
        ]
        if entrance_ok or boost:
            reason = "含明确参与入口或训练场景词"
            if not source_verified:
                reason = "含参与入口，但来源未核验（§6.6 相关性不替代来源核验）"
            return RELEVANCE_HIGH, reason
        return RELEVANCE_MID, "可能为学生活动，但缺参与入口/受众证据"
    # 普通文章
    boost = [t for t in RELEVANCE_MID_BOOST_TERMS if t in title]
    if boost:
        return RELEVANCE_MID, "主题宣传/泛教育类文章，相关性中等"
    return RELEVANCE_LOW, "普通文章，无二课相关信号"


def _dimensions(text: str) -> list[str]:
    return [
        dimension
        for dimension, keywords in DIMENSION_KEYWORDS.items()
        if any(keyword in text for keyword in keywords)
    ]


@dataclass
class ClassificationResult:
    article_kind: str = ARTICLE_KIND_NORMAL
    second_class_relevance: str = RELEVANCE_LOW
    urgency: str = URGENCY_NONE
    dimensions: list[str] = field(default_factory=list)
    matched_rules: list[str] = field(default_factory=list)
    matched_terms: list[str] = field(default_factory=list)
    classification_reason: str = ""
    classification_confidence: str = CONFIDENCE_HIGH
    needs_body_review: bool = False
    screening_layer: str = SCREENING_D
    rule_version: str = RULE_VERSION

    def to_audit(self) -> dict[str, Any]:
        return {
            "article_kind": self.article_kind,
            "second_class_relevance": self.second_class_relevance,
            "urgency": self.urgency,
            "dimensions": self.dimensions,
            "matched_rules": self.matched_rules,
            "matched_terms": self.matched_terms,
            "classification_reason": self.classification_reason,
            "classification_confidence": self.classification_confidence,
            "screening_layer": self.screening_layer,
            "rule_version": self.rule_version,
        }


def assign_screening_layer(
    result: ClassificationResult, *, source_verified: bool = True
) -> str:
    """A/B/C/D候选层级；只影响排序与提醒优先级，不作正式二课认定。"""
    if not source_verified:
        result.screening_layer = SCREENING_D
    elif result.article_kind == ARTICLE_KIND_ACTIVITY:
        result.screening_layer = (
            SCREENING_B if result.needs_body_review else SCREENING_A
        )
    elif result.article_kind == ARTICLE_KIND_REVIEW:
        result.screening_layer = SCREENING_B
    elif result.article_kind == ARTICLE_KIND_NEWS:
        result.screening_layer = SCREENING_C
    else:
        result.screening_layer = SCREENING_D
    return result.screening_layer


def classify_title(
    title: str,
    *,
    source_verified: bool = True,
    reference: datetime | None = None,
) -> ClassificationResult:
    """标题快速路径分类（§6.6 两阶段设计的第一阶段）。"""
    title = title or ""
    truncated = _is_truncated(title)

    entrance_ok, entrance_terms = _has_valid_entrance(title)
    preview_ok, preview_terms = _has_future_preview(title)
    result_terms = _matched_terms(title, STRONG_RESULT_TERMS)
    ambiguous_terms = _matched_terms(title, AMBIGUOUS_TERMS)
    urgent_terms = _title_urgency_evidence(title)

    # 1. 标题有效参与入口 / 明确未来预告 → 活动候选
    if entrance_ok:
        result = _build(
            ARTICLE_KIND_ACTIVITY,
            ["RULE_ACTIVITY_SIGNUP"] + [f"RULE_ACTIVITY_{t}" for t in entrance_terms[:1]],
            entrance_terms,
            f"标题含参与入口：{'、'.join(entrance_terms[:3])}",
            truncated,
        )
    elif preview_ok:
        result = _build(
            ARTICLE_KIND_ACTIVITY,
            ["RULE_ACTIVITY_PREVIEW"] + [f"RULE_PREVIEW_{t}" for t in preview_terms[:1]],
            preview_terms,
            f"标题含未来预告：{'、'.join(preview_terms[:3])}",
            truncated,
        )
    # 2. 标题强结果信号 → 新闻/结果
    elif result_terms:
        result = _build(
            ARTICLE_KIND_NEWS,
            ["RULE_RESULT_COMPLETED"] + [f"RULE_RESULT_{t}" for t in result_terms[:1]],
            result_terms,
            f"标题含强结果信号：{'、'.join(result_terms[:3])}",
            truncated,
        )
    # 2.5 标题含明确时限/名额证据 → 活动候选（§6.3 高紧迫即活动语义）
    elif urgent_terms:
        result = _build(
            ARTICLE_KIND_ACTIVITY,
            ["RULE_ACTIVITY_URGENT"] + [f"RULE_URGENT_{t}" for t in urgent_terms[:1]],
            urgent_terms,
            f"标题含明确时限/名额证据：{'、'.join(urgent_terms[:3])}",
            truncated,
        )
    # 3. 截断且无强信号 → 待复核（§6.5 边界标题转回归）
    elif truncated:
        result = _build(
            ARTICLE_KIND_REVIEW,
            ["RULE_TRUNCATED_NEEDS_BODY"],
            [],
            "标题截断且无强信号，转入正文复核",
            True,
        )
    # 4. 只含歧义词 → 待复核（§6.6 伪代码）
    elif ambiguous_terms:
        result = _build(
            ARTICLE_KIND_REVIEW,
            ["RULE_AMBIGUOUS_NEEDS_BODY"],
            ambiguous_terms,
            f"仅含歧义词：{'、'.join(ambiguous_terms[:3])}，需正文判断",
            False,
        )
    else:
        result = _build(
            ARTICLE_KIND_NORMAL,
            ["RULE_NO_SIGNAL"],
            [],
            "标题无参与/结果信号",
            False,
        )

    # §6.2 复合标题：入口优先判活动候选，但存在结果信号时要求正文复核
    compound_result_terms = [
        term for term in result_terms if term not in {"发表", "刊发"}
    ]
    if preview_ok:
        compound_result_terms = [
            term
            for term in compound_result_terms
            if term
            in {
                "活动总结",
                "讲座回顾",
                "盛典回顾",
                "结果公示",
                "名单公示",
                "公示",
                "成功举办",
                "成功开展",
                "顺利举行",
                "圆满结束",
                "圆满落幕",
                "圆满收官",
                "回顾",
                "总结",
                "名单公布",
                "结果公布",
            }
        ]
    if result.article_kind == ARTICLE_KIND_ACTIVITY and compound_result_terms:
        result.needs_body_review = True

    result.urgency, _ = _urgency(
        result.article_kind, title, "", {}, reference
    )
    result.second_class_relevance, _ = _relevance(
        result.article_kind, title, source_verified
    )
    result.dimensions = _dimensions(title)
    assign_screening_layer(result, source_verified=source_verified)
    if (
        source_verified
        and result.article_kind == ARTICLE_KIND_ACTIVITY
        and preview_ok
        and not compound_result_terms
    ):
        # 明确预告进入A层保证及时提醒；needs_body_review仍保留用于字段补全。
        result.screening_layer = SCREENING_A
    return result


def refine_with_body(
    title: str,
    title_result: ClassificationResult,
    content_text: str,
    fields: dict[str, str],
    *,
    source_verified: bool = True,
    reference: datetime | None = None,
    has_verified_qr: bool = False,
) -> ClassificationResult:
    """正文完善（§6.6 两阶段设计的第二阶段）。

    标题信号优先：正文只做补充/升级，不推翻标题已判定的活动候选。
    """
    title = title or ""
    body = content_text or ""
    result = title_result
    body_result_terms = _matched_terms(body, STRONG_RESULT_TERMS)
    structure_ok, structure_labels, qr_terms, second_class_terms = _body_activity_evidence(
        body, has_verified_qr=has_verified_qr
    )

    def _upgrade(
        kind: str,
        rules: list[str],
        terms: list[str],
        reason: str,
        *,
        confidence: str = CONFIDENCE_HIGH,
        needs_body_review: bool = False,
    ) -> None:
        nonlocal result
        result = ClassificationResult(
            article_kind=kind,
            second_class_relevance=RELEVANCE_LOW,
            dimensions=result.dimensions or _dimensions(body),
            matched_rules=rules,
            matched_terms=terms,
            classification_reason=reason,
            classification_confidence=confidence,
            needs_body_review=needs_body_review,
        )
        # 升级后重新计算相关性，保持四输出一致
        relevance, _ = _relevance(kind, title, source_verified)
        result.second_class_relevance = relevance

    if result.article_kind == ARTICLE_KIND_REVIEW:
        entrance_ok, entrance_terms = _has_valid_entrance(body)
        if entrance_ok:
            _upgrade(
                ARTICLE_KIND_ACTIVITY,
                ["RULE_BODY_SIGNUP"] + [f"RULE_ACTIVITY_{t}" for t in entrance_terms[:1]],
                entrance_terms,
                f"正文含参与入口：{'、'.join(entrance_terms[:3])}",
            )
        elif _parse_explicit_future(fields.get("activity_time", ""), reference) or _parse_explicit_future(
            fields.get("deadline", ""), reference
        ):
            _upgrade(
                ARTICLE_KIND_ACTIVITY,
                ["RULE_BODY_FUTURE"],
                [],
                "正文含明确未来时间或未到期截止时间",
            )
        elif structure_ok and not body_result_terms:
            rules = ["RULE_BODY_ACTIVITY_INFO"]
            if qr_terms:
                rules.append("RULE_BODY_QR")
            if second_class_terms:
                rules.append("RULE_BODY_SECOND_CLASS")
            terms = structure_labels + qr_terms + second_class_terms
            _upgrade(
                ARTICLE_KIND_ACTIVITY,
                rules,
                terms,
                f"正文含活动结构证据：{'、'.join(terms[:3])}",
                confidence=CONFIDENCE_MID,
                needs_body_review=True,
            )
            if second_class_terms and source_verified:
                result.second_class_relevance = RELEVANCE_HIGH
        elif body_result_terms:
            _upgrade(
                ARTICLE_KIND_NEWS,
                ["RULE_BODY_RESULT"],
                body_result_terms,
                "正文含强结果信号",
            )

    if result.article_kind in (ARTICLE_KIND_NEWS, ARTICLE_KIND_NORMAL):
        entrance_ok, entrance_terms = _has_valid_entrance(body)
        if entrance_ok:
            _upgrade(
                ARTICLE_KIND_ACTIVITY,
                ["RULE_BODY_SIGNUP"] + [f"RULE_ACTIVITY_{t}" for t in entrance_terms[:1]],
                entrance_terms,
                f"正文含新参与入口：{'、'.join(entrance_terms[:3])}",
            )
        elif _parse_explicit_future(fields.get("activity_time", ""), reference) or _parse_explicit_future(
            fields.get("deadline", ""), reference
        ):
            _upgrade(
                ARTICLE_KIND_ACTIVITY,
                ["RULE_BODY_FUTURE"],
                [],
                "正文含明确未来时间或未到期截止时间",
            )
        elif (
            result.article_kind == ARTICLE_KIND_NORMAL
            and structure_ok
            and not body_result_terms
        ):
            rules = ["RULE_BODY_ACTIVITY_INFO"]
            if qr_terms:
                rules.append("RULE_BODY_QR")
            if second_class_terms:
                rules.append("RULE_BODY_SECOND_CLASS")
            terms = structure_labels + qr_terms + second_class_terms
            _upgrade(
                ARTICLE_KIND_ACTIVITY,
                rules,
                terms,
                f"正文含活动结构证据：{'、'.join(terms[:3])}",
                confidence=CONFIDENCE_MID,
                needs_body_review=True,
            )
            if second_class_terms and source_verified:
                result.second_class_relevance = RELEVANCE_HIGH

    if result.article_kind == ARTICLE_KIND_ACTIVITY and not result.matched_rules:
        # 标题入口优先已判活动候选；正文出现结果词不降级（§6.2 入口优先）。
        result.classification_reason = f"{result.classification_reason}（标题入口优先，正文结果信号不降级）"

    if (
        result.article_kind == ARTICLE_KIND_ACTIVITY
        and second_class_terms
        and source_verified
    ):
        result.second_class_relevance = RELEVANCE_HIGH

    result.urgency, _ = _urgency(
        result.article_kind, title, body, fields, reference
    )
    assign_screening_layer(result, source_verified=source_verified)
    return result


# 确定性入口词：命中即无需正文即可快速提醒（§6.6 快速路径）
DEFINITE_ENTRANCE_TERMS = (
    "报名", "招募", "征集", "申报", "遴选", "预约", "认领", "参赛",
    "预告", "通道", "邀您", "邀你", "投票", "等你", "来战", "来袭", "邀请函",
    "评比", "开放报名",
    "实训营",
)


def _build(
    kind: str,
    rules: list[str],
    terms: list[str],
    reason: str,
    truncated: bool,
) -> ClassificationResult:
    confidence = CONFIDENCE_LOW if truncated else CONFIDENCE_HIGH
    needs_body = truncated or kind == ARTICLE_KIND_REVIEW
    if kind == ARTICLE_KIND_ACTIVITY:
        # 仅凭 竞赛/大赛/双选会 等泛参与词判定的候选仍需正文确认
        if not any(
            marker in term
            for term in terms
            for marker in DEFINITE_ENTRANCE_TERMS
        ):
            needs_body = True
    return ClassificationResult(
        article_kind=kind,
        matched_rules=rules,
        matched_terms=terms,
        classification_reason=reason,
        classification_confidence=confidence,
        needs_body_review=needs_body,
    )


def event_fingerprint(title: str, fields: dict[str, str] | None = None) -> str:
    """事件级去重指纹（§6.4）：规范化活动名 + 校园竞赛词 + 时间/地点。

    仅用于聚合展示与"疑似同一事件"队列，绝不用作强唯一键。
    """
    text = title or ""
    for token in COLLEGE_TOKENS:
        text = text.replace(token, "")
    text = re.sub(r"第[0-9一二三四五六七八九十百千]+届", "", text)
    text = re.sub(r"20\d{2}[年./-]?\d{0,2}[月./-]?\d{0,2}", "", text)
    text = re.sub(r"[｜|·•—_\-：:（）()\s]+", "", text)
    # 去掉跨学院同事件的通用前缀/后缀（预告/回顾、报名/招募、竞赛/大赛等）
    for token in (
        "校运会招募", "参赛招募", "活动报名", "活动招募", "志愿者招募",
        "志愿招募", "招募", "报名", "征集", "参赛", "志愿者", "预告",
        "回顾", "活动", "通知", "大赛", "竞赛", "挑战赛", "竞答", "校赛",
    ):
        text = text.replace(token, "")
    fingerprint = text.strip().casefold()
    if fields:
        time_part = re.sub(r"\s+", "", fields.get("activity_time", ""))[:16]
        location_part = re.sub(r"\s+", "", fields.get("location", ""))[:16]
        fingerprint = f"{fingerprint}|{time_part}|{location_part}"
    return fingerprint
