@file:OptIn(androidx.compose.material3.ExperimentalMaterial3Api::class)

package com.buct.secondclassradar.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.ChevronRight
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Science
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.buct.secondclassradar.R
import com.buct.secondclassradar.data.model.Brief
import com.buct.secondclassradar.data.model.BriefFilter
import androidx.compose.ui.res.stringResource

private val layerOptions = listOf(
    null to "全部",
    "A" to "A 立即",
    "B" to "B 确认",
    "C" to "C 结果",
    "D" to "D 普通",
)

private val sourceOptions = listOf(
    null to "全部公众号",
    "北化生物圈" to "北化生物圈",
    "北化化工" to "北化化工",
    "学在材院" to "学在材院",
)

private val dimensionOptions = listOf(
    null to "五育不限",
    "德" to "德",
    "智" to "智",
    "体" to "体",
    "美" to "美",
    "劳" to "劳",
)

@Composable
fun HomeScreen(viewModel: RadarViewModel) {
    val home by viewModel.homeUiState.collectAsStateWithLifecycle()
    val status by viewModel.status.collectAsStateWithLifecycle()
    var showAdvanced by rememberSaveable { mutableStateOf(false) }

    Scaffold(
        containerColor = MaterialTheme.colorScheme.background,
        topBar = {
            HomeNavigationBar(
                status = status,
                onRefresh = viewModel::sync,
                onSettings = viewModel::showSettings,
            )
        },
    ) { padding ->
        Box(
            modifier = Modifier.fillMaxSize().padding(padding),
            contentAlignment = Alignment.TopCenter,
        ) {
            LazyColumn(
                modifier = Modifier.fillMaxHeight().widthIn(max = 720.dp).fillMaxWidth(),
                contentPadding = PaddingValues(bottom = RadarSpacing.xxl),
            ) {
                item(key = "summary", contentType = "summary") { SummarySection(home) }
                if (status.message.isNotBlank()) {
                    item(key = "status", contentType = "status") { StatusMessage(status) }
                }
                item(key = "filters", contentType = "filters") {
                    BriefFilters(
                        filter = home.filter,
                        onLayerSelected = viewModel::setLayer,
                        onAdvanced = { showAdvanced = true },
                    )
                }
                if (home.briefs.isEmpty() && status.isBusy) {
                    items(3, key = { "skeleton-$it" }, contentType = { "skeleton" }) { BriefSkeleton() }
                } else if (home.briefs.isEmpty()) {
                    item(key = "empty", contentType = "empty") { EmptyBriefs(viewModel::clearFilters) }
                }
                items(
                    items = home.briefs,
                    key = Brief::id,
                    contentType = { "brief" },
                ) { brief ->
                    ActivityBriefCard(brief = brief, onClick = { viewModel.openBrief(brief.id) })
                }
                item(key = "disclaimer", contentType = "disclaimer") {
                    Text(
                        stringResource(R.string.disclaimer),
                        modifier = Modifier.padding(horizontal = RadarSpacing.screenHorizontal, vertical = RadarSpacing.lg),
                        color = MaterialTheme.radarColors.labelTertiary,
                        style = MaterialTheme.typography.bodySmall,
                    )
                }
            }
        }
    }

    if (showAdvanced) {
        AdvancedFilterSheet(
            filter = home.filter,
            viewModel = viewModel,
            onDismiss = { showAdvanced = false },
        )
    }
}

@Composable
private fun HomeNavigationBar(status: UiStatus, onRefresh: () -> Unit, onSettings: () -> Unit) {
    TopAppBar(
        colors = TopAppBarDefaults.topAppBarColors(
            containerColor = MaterialTheme.colorScheme.background.copy(alpha = 0.96f),
            scrolledContainerColor = MaterialTheme.colorScheme.background,
        ),
        title = {
            Column {
                Text("二课雷达", style = MaterialTheme.typography.headlineMedium)
                Text(
                    if (status.isOffline) "离线缓存" else "基础版 · 本机同步",
                    style = MaterialTheme.typography.labelMedium,
                    color = if (status.isOffline) MaterialTheme.radarColors.urgent else MaterialTheme.radarColors.labelSecondary,
                )
            }
        },
        actions = {
            NavigationIconButton(
                onClick = onRefresh,
                enabled = !status.isBusy,
                description = if (status.isBusy) "正在同步" else "立即同步",
            ) {
                if (status.isBusy) {
                    CircularProgressIndicator(
                        modifier = Modifier.size(20.dp),
                        strokeWidth = 2.dp,
                        color = MaterialTheme.radarColors.accent,
                    )
                } else {
                    Icon(Icons.Default.Refresh, contentDescription = null)
                }
            }
            Spacer(Modifier.width(RadarSpacing.xs))
            NavigationIconButton(onClick = onSettings, description = "设置与诊断") {
                Icon(Icons.Default.Settings, contentDescription = null)
            }
            Spacer(Modifier.width(RadarSpacing.sm))
        },
    )
}

@Composable
private fun NavigationIconButton(
    onClick: () -> Unit,
    description: String,
    enabled: Boolean = true,
    content: @Composable () -> Unit,
) {
    Surface(
        color = MaterialTheme.radarColors.surfaceSecondary.copy(alpha = if (enabled) 0.94f else RadarOpacity.disabled),
        shape = CircleShape,
        modifier = Modifier.size(48.dp),
    ) {
        IconButton(
            onClick = onClick,
            enabled = enabled,
            modifier = Modifier.semantics { contentDescription = description },
        ) { content() }
    }
}

@Composable
private fun SummarySection(home: HomeUiState) {
    Column(modifier = Modifier.fillMaxWidth().padding(horizontal = RadarSpacing.screenHorizontal, vertical = RadarSpacing.md)) {
        Text(
            "今日概览",
            style = MaterialTheme.typography.titleMedium,
            color = MaterialTheme.radarColors.labelPrimary,
            modifier = Modifier.padding(start = RadarSpacing.xxs, bottom = RadarSpacing.sm),
        )
        Surface(
            color = MaterialTheme.radarColors.surfaceRaised,
            shape = RoundedCornerShape(RadarRadius.section),
            tonalElevation = RadarElevation.content,
        ) {
            Row(
                modifier = Modifier.fillMaxWidth().padding(vertical = RadarSpacing.md),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                SummaryMetric("当前结果", home.currentCount, MaterialTheme.radarColors.accent, Modifier.weight(1f))
                SummaryDivider()
                SummaryMetric("高紧迫", home.urgentCount, MaterialTheme.radarColors.urgent, Modifier.weight(1f))
                SummaryDivider()
                SummaryMetric("已检查", home.checkedCount, MaterialTheme.radarColors.labelPrimary, Modifier.weight(1f))
            }
        }
    }
}

@Composable
private fun SummaryMetric(label: String, value: Int, color: Color, modifier: Modifier = Modifier) {
    Column(modifier = modifier, horizontalAlignment = Alignment.CenterHorizontally) {
        Text(
            value.toString(),
            style = MaterialTheme.typography.headlineMedium,
            fontWeight = FontWeight.Bold,
            fontFamily = FontFamily.SansSerif,
            color = color,
        )
        Text(label, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.radarColors.labelSecondary)
    }
}

@Composable
private fun SummaryDivider() {
    Box(
        Modifier.width(RadarStroke.hairline).height(40.dp)
            .background(MaterialTheme.radarColors.separator.copy(alpha = RadarOpacity.separator)),
    )
}

@Composable
private fun BriefFilters(
    filter: BriefFilter,
    onLayerSelected: (String?) -> Unit,
    onAdvanced: () -> Unit,
) {
    Column(modifier = Modifier.fillMaxWidth().padding(horizontal = RadarSpacing.screenHorizontal, vertical = RadarSpacing.sm)) {
        Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
            Text("简报", style = MaterialTheme.typography.titleLarge, modifier = Modifier.weight(1f))
            TextButton(onClick = onAdvanced, modifier = Modifier.heightIn(min = 48.dp)) {
                val active = filter.activeAdvancedCount()
                Text(if (active == 0) "筛选" else "筛选 · $active")
            }
        }
        LayerSegmentedControl(selected = filter.layer, onSelected = onLayerSelected)
    }
}

@Composable
private fun LayerSegmentedControl(selected: String?, onSelected: (String?) -> Unit) {
    Surface(
        color = MaterialTheme.radarColors.surfaceSecondary,
        shape = RoundedCornerShape(RadarRadius.control + RadarSpacing.xxs),
        modifier = Modifier.fillMaxWidth().selectableGroup(),
    ) {
        Row(Modifier.fillMaxWidth().padding(RadarSpacing.xxs)) {
            layerOptions.forEach { (value, fullLabel) ->
                val isSelected = selected == value
                val shortLabel = value ?: "全部"
                Box(
                    modifier = Modifier.weight(1f).heightIn(min = 44.dp)
                        .clip(RoundedCornerShape(RadarRadius.control))
                        .background(if (isSelected) MaterialTheme.radarColors.accent else Color.Transparent)
                        .selectable(
                            selected = isSelected,
                            onClick = { onSelected(value) },
                            role = Role.RadioButton,
                        )
                        .semantics {
                            this.selected = isSelected
                            stateDescription = if (isSelected) "已选择" else "未选择"
                            contentDescription = fullLabel
                        },
                    contentAlignment = Alignment.Center,
                ) {
                    Text(
                        shortLabel,
                        style = MaterialTheme.typography.labelLarge,
                        color = if (isSelected) Color.White else MaterialTheme.radarColors.labelSecondary,
                    )
                }
            }
        }
    }
}

@Composable
private fun AdvancedFilterSheet(filter: BriefFilter, viewModel: RadarViewModel, onDismiss: () -> Unit) {
    ModalBottomSheet(
        onDismissRequest = onDismiss,
        containerColor = MaterialTheme.colorScheme.surface,
        shape = RoundedCornerShape(topStart = RadarRadius.section, topEnd = RadarRadius.section),
    ) {
        Column(
            modifier = Modifier.fillMaxWidth().widthIn(max = 720.dp).padding(
                start = RadarSpacing.lg,
                end = RadarSpacing.lg,
                bottom = RadarSpacing.xxl,
            ),
        ) {
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
                Text("筛选简报", style = MaterialTheme.typography.titleLarge, modifier = Modifier.weight(1f))
                TextButton(onClick = viewModel::clearFilters) { Text("清除") }
            }
            FilterSection("公众号", sourceOptions, filter.source, viewModel::setSource)
            FilterSection("五育候选", dimensionOptions, filter.dimension, viewModel::setDimension)
            Text("其他条件", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.radarColors.labelSecondary)
            Row(
                modifier = Modifier.horizontalScroll(rememberScrollState()).padding(top = RadarSpacing.xs),
                horizontalArrangement = Arrangement.spacedBy(RadarSpacing.xs),
            ) {
                FilterChip(
                    selected = filter.urgentOnly,
                    onClick = { viewModel.setUrgentOnly(!filter.urgentOnly) },
                    label = { Text("只看高紧迫") },
                )
                FilterChip(
                    selected = filter.reviewOnly,
                    onClick = { viewModel.setReviewOnly(!filter.reviewOnly) },
                    label = { Text("需人工复核") },
                )
                FilterChip(
                    selected = filter.within24h,
                    onClick = { viewModel.setWithin24h(!filter.within24h) },
                    label = { Text("24小时内") },
                )
            }
        }
    }
}

@Composable
private fun FilterSection(
    title: String,
    options: List<Pair<String?, String>>,
    selected: String?,
    onSelect: (String?) -> Unit,
) {
    Text(
        title,
        style = MaterialTheme.typography.labelMedium,
        color = MaterialTheme.radarColors.labelSecondary,
        modifier = Modifier.padding(top = RadarSpacing.md),
    )
    Row(
        modifier = Modifier.horizontalScroll(rememberScrollState()).padding(top = RadarSpacing.xs, bottom = RadarSpacing.sm),
        horizontalArrangement = Arrangement.spacedBy(RadarSpacing.xs),
    ) {
        options.forEach { (value, label) ->
            FilterChip(selected = selected == value, onClick = { onSelect(value) }, label = { Text(label) })
        }
    }
}

@Composable
internal fun StatusMessage(status: UiStatus) {
    val container = if (status.isOffline) MaterialTheme.colorScheme.errorContainer else MaterialTheme.radarColors.surfaceSecondary
    val content = if (status.isOffline) MaterialTheme.colorScheme.onErrorContainer else MaterialTheme.radarColors.labelSecondary
    Surface(
        color = container,
        contentColor = content,
        shape = RoundedCornerShape(RadarRadius.control),
        modifier = Modifier.fillMaxWidth().padding(horizontal = RadarSpacing.screenHorizontal, vertical = RadarSpacing.xxs),
    ) {
        Text(status.message, modifier = Modifier.padding(horizontal = RadarSpacing.md, vertical = RadarSpacing.sm))
    }
}

@Composable
internal fun BriefSkeleton() {
    Surface(
        modifier = Modifier.fillMaxWidth().padding(horizontal = RadarSpacing.screenHorizontal, vertical = RadarSpacing.xs),
        shape = RoundedCornerShape(RadarRadius.card),
        color = MaterialTheme.radarColors.surfaceRaised,
    ) {
        Column(Modifier.padding(RadarSpacing.md), verticalArrangement = Arrangement.spacedBy(RadarSpacing.sm)) {
            Box(Modifier.width(112.dp).height(14.dp).background(MaterialTheme.radarColors.surfaceSecondary, CircleShape))
            Box(Modifier.fillMaxWidth(0.86f).height(22.dp).background(MaterialTheme.radarColors.surfaceSecondary, CircleShape))
            Box(Modifier.fillMaxWidth().height(14.dp).background(MaterialTheme.radarColors.surfaceSecondary, CircleShape))
        }
    }
}

@Composable
private fun EmptyBriefs(clearFilters: () -> Unit) {
    Column(
        modifier = Modifier.fillMaxWidth().padding(horizontal = RadarSpacing.xxl, vertical = 48.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Surface(color = MaterialTheme.radarColors.accentContainer, shape = CircleShape) {
            Icon(
                Icons.Default.Science,
                contentDescription = null,
                modifier = Modifier.padding(RadarSpacing.sm).size(28.dp),
                tint = MaterialTheme.radarColors.accent,
            )
        }
        Text("没有符合条件的简报", modifier = Modifier.padding(top = RadarSpacing.md), style = MaterialTheme.typography.titleMedium)
        Text(
            "清除筛选后再看，或点击右上角立即同步。",
            color = MaterialTheme.radarColors.labelSecondary,
            modifier = Modifier.padding(top = RadarSpacing.xs),
        )
        TextButton(onClick = clearFilters, modifier = Modifier.padding(top = RadarSpacing.xs).heightIn(min = 48.dp)) {
            Text("清除筛选")
        }
    }
}

@Composable
private fun ActivityBriefCard(brief: Brief, onClick: () -> Unit) {
    val label = when (brief.screeningLayer) {
        "A" -> "A 立即"
        "B" -> "B 确认"
        "C" -> "C 结果"
        else -> "D 普通"
    }
    val foreground = when {
        brief.isUrgent -> MaterialTheme.radarColors.urgent
        brief.screeningLayer == "A" -> MaterialTheme.radarColors.accent
        brief.screeningLayer == "B" -> MaterialTheme.radarColors.warning
        brief.screeningLayer == "C" -> MaterialTheme.radarColors.success
        else -> MaterialTheme.radarColors.labelSecondary
    }
    val container = when {
        brief.isUrgent -> MaterialTheme.radarColors.urgentContainer
        brief.screeningLayer == "A" -> MaterialTheme.radarColors.accentContainer
        brief.screeningLayer == "B" -> MaterialTheme.radarColors.warningContainer
        brief.screeningLayer == "C" -> MaterialTheme.radarColors.successContainer
        else -> MaterialTheme.radarColors.surfaceSecondary
    }
    val accessibilitySummary = remember(brief.id, brief.title, brief.source.name, label) {
        "$label，${brief.source.name}，${brief.title}"
    }
    Surface(
        modifier = Modifier.fillMaxWidth().padding(horizontal = RadarSpacing.screenHorizontal, vertical = 6.dp)
            .semantics(mergeDescendants = true) {
                role = Role.Button
                contentDescription = accessibilitySummary
            },
        onClick = onClick,
        shape = RoundedCornerShape(RadarRadius.card),
        color = MaterialTheme.radarColors.surfaceRaised,
        tonalElevation = RadarElevation.content,
        shadowElevation = RadarElevation.content,
    ) {
        Column(Modifier.padding(RadarSpacing.md)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                LayerBadge(label = label, foreground = foreground, container = container)
                Text(
                    brief.source.name,
                    modifier = Modifier.padding(start = RadarSpacing.sm).weight(1f),
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.radarColors.labelSecondary,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                BriefStateLabel(brief)
            }
            Text(
                brief.title,
                style = MaterialTheme.typography.titleLarge,
                modifier = Modifier.padding(top = RadarSpacing.sm),
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
            Text(
                brief.briefSummary.ifBlank { "字段尚未补全，点击查看当前结果。" },
                modifier = Modifier.padding(top = RadarSpacing.xs),
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
                color = MaterialTheme.radarColors.labelSecondary,
                style = MaterialTheme.typography.bodyMedium,
            )
            Row(
                modifier = Modifier.fillMaxWidth().padding(top = RadarSpacing.sm),
                verticalAlignment = Alignment.Bottom,
            ) {
                Column(Modifier.weight(1f)) {
                    MetaLine("报名", brief.registrationStart.displayText, MaterialTheme.radarColors.labelSecondary)
                    MetaLine(
                        "截止",
                        brief.deadline.displayText,
                        if (brief.deadline.raw.isBlank()) MaterialTheme.radarColors.labelTertiary else foreground,
                    )
                }
                Icon(
                    Icons.Default.ChevronRight,
                    contentDescription = null,
                    tint = MaterialTheme.radarColors.labelTertiary,
                    modifier = Modifier.size(22.dp),
                )
            }
        }
    }
}

@Composable
private fun BriefStateLabel(brief: Brief) {
    val (label, color) = when {
        brief.reviewRequired -> "需人工复核" to MaterialTheme.radarColors.urgent
        brief.isProcessing -> "完善中" to MaterialTheme.radarColors.accent
        brief.aiReviewLabel.isNotBlank() -> brief.aiReviewLabel to MaterialTheme.radarColors.accent
        else -> return
    }
    Text(label, color = color, style = MaterialTheme.typography.labelSmall, maxLines = 1)
}

@Composable
private fun MetaLine(label: String, value: String, color: Color) {
    Row(Modifier.padding(vertical = 1.dp), verticalAlignment = Alignment.CenterVertically) {
        Text(label, modifier = Modifier.width(40.dp), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.radarColors.labelTertiary)
        Text(value, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodySmall, color = color)
    }
}

@Composable
internal fun LayerBadge(label: String, foreground: Color, container: Color) {
    Surface(color = container, shape = RoundedCornerShape(RadarRadius.capsule)) {
        Text(
            label,
            modifier = Modifier.padding(horizontal = RadarSpacing.sm, vertical = 5.dp),
            color = foreground,
            style = MaterialTheme.typography.labelMedium,
        )
    }
}

private fun BriefFilter.activeAdvancedCount(): Int = listOfNotNull(
    source,
    dimension,
    urgentOnly.takeIf { it },
    reviewOnly.takeIf { it },
    within24h.takeIf { it },
).size
