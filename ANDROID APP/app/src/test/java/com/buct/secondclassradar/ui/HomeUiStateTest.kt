package com.buct.secondclassradar.ui

import com.buct.secondclassradar.data.model.Brief
import com.buct.secondclassradar.data.model.BriefFilter
import com.buct.secondclassradar.data.model.SourceInfo
import com.buct.secondclassradar.data.model.TimeValue
import org.junit.Assert.assertEquals
import org.junit.Test

class HomeUiStateTest {
    @Test
    fun summaryKeepsCheckedTotalWhileCurrentResultFollowsFilter() {
        val urgent = brief(1, "北化生物圈", "A", "高")
        val ordinary = brief(2, "学在材院", "D", "无")

        val state = buildHomeUiState(
            items = listOf(ordinary, urgent),
            filter = BriefFilter(source = "北化生物圈"),
        )

        assertEquals(1, state.currentCount)
        assertEquals(1, state.urgentCount)
        assertEquals(2, state.checkedCount)
        assertEquals(listOf(1L), state.briefs.map(Brief::id))
    }

    private fun brief(id: Long, source: String, layer: String, urgency: String) = Brief(
        id = id,
        revision = 1,
        source = SourceInfo(id, source),
        title = "测试活动$id",
        originalUrl = "https://mp.weixin.qq.com/s/$id",
        publishedAt = "2026-08-05T08:00:00Z",
        discoveredAt = "2026-08-05T08:00:00Z",
        updatedAt = "2026-08-05T08:00:00Z",
        briefSummary = "",
        contentExcerpt = "",
        summaryOrigin = "rule",
        articleKind = "活动候选",
        screeningLayer = layer,
        secondClassRelevance = "高",
        urgency = urgency,
        dimensions = emptyList(),
        classificationReason = "",
        matchedRules = emptyList(),
        activityTime = TimeValue(),
        registrationStart = TimeValue(),
        deadline = TimeValue(),
        location = "",
        signupUrl = "",
        signupMedia = emptyList(),
        qrStatus = "missing",
        processingState = "CLASSIFIED",
        sourceVerification = "verified",
        parseErrorCategory = "",
    )
}
