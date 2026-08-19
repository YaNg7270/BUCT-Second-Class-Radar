@file:OptIn(androidx.compose.material3.ExperimentalMaterial3Api::class)

package com.buct.secondclassradar.ui

import android.content.ContentValues
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.net.Uri
import android.os.Environment
import android.provider.MediaStore
import android.widget.Toast
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Image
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
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.automirrored.filled.OpenInNew
import androidx.compose.material.icons.filled.ChevronRight
import androidx.compose.material.icons.filled.Download
import androidx.compose.material.icons.filled.FilterAlt
import androidx.compose.material.icons.filled.QrCode2
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Science
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import coil.compose.AsyncImage
import coil.request.ImageRequest
import com.buct.secondclassradar.BuildConfig
import com.buct.secondclassradar.R
import com.buct.secondclassradar.data.RadarRepository
import com.buct.secondclassradar.data.model.Brief
import com.buct.secondclassradar.data.model.BriefFilter
import com.buct.secondclassradar.data.model.TimeValue
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream
import java.net.HttpURLConnection
import java.net.URL

@Composable
fun PairingScreen(viewModel: RadarViewModel) {
    val status by viewModel.status.collectAsStateWithLifecycle()
    var code by rememberSaveable { mutableStateOf("") }
    val keyboard = LocalSoftwareKeyboardController.current

    Box(
        modifier = Modifier.fillMaxSize().background(MaterialTheme.colorScheme.background).padding(24.dp),
        contentAlignment = Alignment.Center,
    ) {
        Column(
            modifier = Modifier.fillMaxWidth().widthIn(max = 520.dp).verticalScroll(rememberScrollState()),
            horizontalAlignment = Alignment.Start,
        ) {
            Surface(
                color = MaterialTheme.radarColors.accentContainer,
                shape = RoundedCornerShape(RadarRadius.card),
                modifier = Modifier.size(58.dp),
            ) {
                Icon(
                    Icons.Default.Science,
                    contentDescription = null,
                    tint = MaterialTheme.radarColors.accent,
                    modifier = Modifier.padding(14.dp),
                )
            }
            Spacer(Modifier.height(24.dp))
            Text("把活动留在名额之前", style = MaterialTheme.typography.headlineLarge)
            Spacer(Modifier.height(10.dp))
            Text(
                "输入服务器生成的一次性配对码。基础版不申请通知权限，打开应用即可同步最新简报。",
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                style = MaterialTheme.typography.bodyLarge,
            )
            Spacer(Modifier.height(28.dp))
            OutlinedTextField(
                value = code,
                onValueChange = { code = it },
                label = { Text("一次性配对码") },
                supportingText = { Text("配对成功后，设备令牌由 Android Keystore 保护。") },
                placeholder = {
                    Text(if (BuildConfig.USE_MOCK) RadarRepository.MOCK_PAIRING_CODE else "例如 8H2K-7PQM")
                },
                singleLine = true,
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Done),
                keyboardActions = KeyboardActions(onDone = {
                    keyboard?.hide()
                    viewModel.pair(code)
                }),
                modifier = Modifier.fillMaxWidth(),
            )
            Spacer(Modifier.height(14.dp))
            Button(
                onClick = { viewModel.pair(code) },
                enabled = !status.isBusy && code.isNotBlank(),
                modifier = Modifier.fillMaxWidth().height(52.dp),
            ) {
                if (status.isBusy) {
                    CircularProgressIndicator(
                        modifier = Modifier.size(20.dp),
                        color = MaterialTheme.colorScheme.onPrimary,
                        trackColor = Color.Transparent,
                        strokeWidth = 2.dp,
                    )
                } else {
                    Text("完成配对")
                }
            }
            if (BuildConfig.USE_MOCK) {
                Text(
                    "演示配对码：${RadarRepository.MOCK_PAIRING_CODE}",
                    modifier = Modifier.padding(top = 12.dp),
                    fontFamily = FontFamily.Monospace,
                    color = MaterialTheme.radarColors.accent,
                )
            }
            if (status.message.isNotBlank()) {
                Text(
                    status.message,
                    modifier = Modifier.padding(top = 12.dp),
                    color = if (status.message.contains("完成")) MaterialTheme.radarColors.success else MaterialTheme.colorScheme.error,
                )
            }
        }
    }
}

@Composable
fun DetailScreen(viewModel: RadarViewModel, briefId: Long) {
    val brief by viewModel.brief(briefId).collectAsStateWithLifecycle(initialValue = null)
    val context = LocalContext.current
    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("活动简报") },
                navigationIcon = {
                    IconButton(onClick = viewModel::showHome) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "返回") }
                },
                actions = {
                    IconButton(onClick = { viewModel.openBrief(briefId) }) { Icon(Icons.Default.Refresh, "刷新详情") }
                },
            )
        },
    ) { padding ->
        val item = brief
        if (item == null) {
            Column(
                Modifier.fillMaxSize().padding(padding).padding(20.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                repeat(4) { BriefSkeleton() }
            }
            return@Scaffold
        }
        Box(
            modifier = Modifier.fillMaxSize().padding(padding),
            contentAlignment = Alignment.TopCenter,
        ) {
            Column(
                modifier = Modifier.widthIn(max = 720.dp).fillMaxWidth().verticalScroll(rememberScrollState())
                    .padding(horizontal = RadarSpacing.screenHorizontal, vertical = RadarSpacing.md),
            ) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                val badgeForeground = when {
                    item.isUrgent -> MaterialTheme.radarColors.urgent
                    item.screeningLayer == "B" -> MaterialTheme.radarColors.warning
                    item.screeningLayer == "C" -> MaterialTheme.radarColors.success
                    else -> MaterialTheme.radarColors.accent
                }
                val badgeContainer = when {
                    item.isUrgent -> MaterialTheme.radarColors.urgentContainer
                    item.screeningLayer == "B" -> MaterialTheme.radarColors.warningContainer
                    item.screeningLayer == "C" -> MaterialTheme.radarColors.successContainer
                    else -> MaterialTheme.radarColors.accentContainer
                }
                LayerBadge(item.screeningLayer, badgeForeground, badgeContainer)
                Text(
                    item.source.name,
                    modifier = Modifier.padding(start = RadarSpacing.sm),
                    color = MaterialTheme.radarColors.labelSecondary,
                    style = MaterialTheme.typography.labelMedium,
                )
            }
            Text(item.title, style = MaterialTheme.typography.headlineLarge, modifier = Modifier.padding(top = RadarSpacing.md))
            if (item.isProcessing) ProcessingBanner()
            Text(
                item.briefSummary.ifBlank { "正文摘要尚未生成，请先核对原文。" },
                style = MaterialTheme.typography.bodyLarge,
                modifier = Modifier.padding(top = RadarSpacing.md),
            )
            Spacer(Modifier.height(RadarSpacing.xl))
            ActivitySchedule(item)
            if (item.location.isNotBlank()) InfoRow("地点", item.location)
            if (item.dimensions.isNotEmpty()) InfoRow("五育候选", item.dimensions.joinToString("、"))
            if (item.aiReviewLabel.isNotBlank()) {
                InfoRow("AI复核", listOf(item.aiReviewLabel, item.aiConfidence).filter { it.isNotBlank() }.joinToString(" · "))
            }
            if (item.reviewRequired) InfoRow("人工复核", item.reviewReasonLabel)
            if (item.classificationReason.isNotBlank()) InfoRow("判断依据", item.classificationReason)
            HorizontalDivider(Modifier.padding(vertical = 20.dp))
            Text("报名入口", style = MaterialTheme.typography.titleLarge)
            SignupMediaSection(item, viewModel)
            item.signupUrl.takeIf(::isSafeWebUrl)?.let { signupUrl ->
                OutlinedButton(
                    onClick = { openSafeUrl(context, signupUrl) },
                    modifier = Modifier.fillMaxWidth().padding(top = 12.dp),
                ) {
                    Icon(Icons.AutoMirrored.Filled.OpenInNew, null)
                    Text("打开报名链接", modifier = Modifier.padding(start = 8.dp))
                }
            }
            if (item.contentExcerpt.isNotBlank()) {
                HorizontalDivider(Modifier.padding(vertical = RadarSpacing.lg), color = MaterialTheme.radarColors.separator)
                Text("活动内容", style = MaterialTheme.typography.titleLarge)
                Text(item.contentExcerpt, modifier = Modifier.padding(top = 10.dp), style = MaterialTheme.typography.bodyLarge)
            }
            Button(
                onClick = { openSafeUrl(context, item.originalUrl) },
                enabled = isSafeWebUrl(item.originalUrl),
                modifier = Modifier.fillMaxWidth().padding(top = RadarSpacing.xl).heightIn(min = 52.dp),
            ) {
                Text("打开微信公众号原文")
                Icon(Icons.AutoMirrored.Filled.OpenInNew, null, modifier = Modifier.padding(start = 8.dp))
            }
            Text(
                stringResource(R.string.disclaimer),
                modifier = Modifier.padding(vertical = 22.dp),
                color = MaterialTheme.radarColors.labelTertiary,
                style = MaterialTheme.typography.bodySmall,
            )
            }
        }
    }
}

@Composable
private fun ProcessingBanner() {
    Surface(
        modifier = Modifier.fillMaxWidth().padding(top = 14.dp),
        color = MaterialTheme.colorScheme.surfaceVariant,
        shape = MaterialTheme.shapes.small,
    ) {
        Row(Modifier.padding(12.dp), verticalAlignment = Alignment.CenterVertically) {
            CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
            Text("正文正在完善，活动字段可能继续更新。", modifier = Modifier.padding(start = 10.dp))
        }
    }
}

@Composable
private fun ActivitySchedule(brief: Brief) {
    Surface(
        modifier = Modifier.fillMaxWidth(),
        color = MaterialTheme.colorScheme.surfaceVariant,
        shape = MaterialTheme.shapes.medium,
    ) {
        Column(Modifier.padding(16.dp)) {
            Text("时间信息", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.Bold)
            TimelineNode("活动时间", brief.activityTime.displayText, MaterialTheme.radarColors.accent, false)
            TimelineNode(
                "报名开始",
                brief.registrationStart.displayText,
                if (brief.registrationStart.raw.isBlank()) MaterialTheme.radarColors.labelTertiary else MaterialTheme.radarColors.accent,
                false,
            )
            TimelineNode(
                "报名截止",
                brief.deadline.displayText,
                if (brief.deadline.raw.isBlank()) MaterialTheme.radarColors.labelTertiary else MaterialTheme.radarColors.urgent,
                true,
            )
        }
    }
}

@Composable
private fun TimelineNode(label: String, value: String, color: Color, last: Boolean) {
    Row(Modifier.padding(top = 12.dp)) {
        Column(horizontalAlignment = Alignment.CenterHorizontally) {
            Box(Modifier.size(10.dp).background(color, CircleShape))
            if (!last) Box(Modifier.width(2.dp).height(36.dp).background(MaterialTheme.colorScheme.outline))
        }
        Column(Modifier.padding(start = 12.dp, bottom = if (last) 0.dp else 8.dp)) {
            Text(label, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.radarColors.labelSecondary)
            Text(value, fontWeight = FontWeight.SemiBold)
        }
    }
}

@Composable
private fun InfoRow(label: String, value: String) {
    Row(Modifier.fillMaxWidth().padding(top = 16.dp)) {
        Text(label, modifier = Modifier.width(88.dp), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.radarColors.labelSecondary)
        Text(value, modifier = Modifier.weight(1f))
    }
}

@Composable
private fun SignupMediaSection(brief: Brief, viewModel: RadarViewModel) {
    val context = LocalContext.current
    when (brief.qrStatus) {
        "decoded" -> {
            val qr = brief.signupMedia.firstOrNull()
            MediaImage(qr?.mediaId, viewModel, true)
            Text("已识别标准二维码，请放大核对后再操作。", color = MaterialTheme.radarColors.accent, modifier = Modifier.padding(top = 8.dp))
            qr?.decodedUrl?.takeIf(::isSafeWebUrl)?.let { decodedUrl ->
                OutlinedButton(
                    onClick = { openSafeUrl(context, decodedUrl) },
                    modifier = Modifier.fillMaxWidth().padding(top = 10.dp),
                ) {
                    Icon(Icons.AutoMirrored.Filled.OpenInNew, null)
                    Text("打开二维码已验证链接", modifier = Modifier.padding(start = 8.dp))
                }
            }
        }
        "poster_fallback" -> {
            Text("未自动确认二维码，请自行核对以下原海报。", color = MaterialTheme.radarColors.urgent, modifier = Modifier.padding(vertical = 10.dp))
            brief.signupMedia.take(3).forEach { MediaImage(it.mediaId, viewModel, false) }
        }
        else -> {
            Surface(
                modifier = Modifier.fillMaxWidth().padding(top = 10.dp),
                color = MaterialTheme.colorScheme.surfaceVariant,
                shape = MaterialTheme.shapes.small,
            ) {
                Row(Modifier.padding(14.dp), verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Default.QrCode2, contentDescription = null, tint = MaterialTheme.radarColors.labelTertiary)
                    Text(
                        "原文未提供可识别报名图片。",
                        color = MaterialTheme.radarColors.labelSecondary,
                        modifier = Modifier.padding(start = 10.dp),
                    )
                }
            }
        }
    }
}

@Composable
private fun MediaImage(mediaId: Long?, viewModel: RadarViewModel, qr: Boolean) {
    if (mediaId == null) return
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var expanded by rememberSaveable(mediaId) { mutableStateOf(false) }
    var saving by rememberSaveable(mediaId) { mutableStateOf(false) }
    val mockResource = if (qr) R.drawable.mock_qr else R.drawable.mock_poster
    val modifier = Modifier.fillMaxWidth().padding(top = 10.dp).clip(MaterialTheme.shapes.medium)
        .clickable { expanded = true }
        .background(Color.White).semantics { contentDescription = if (qr) "报名二维码" else "报名海报" }
    if (BuildConfig.USE_MOCK) {
        Image(
            painter = painterResource(mockResource),
            contentDescription = if (qr) "报名二维码" else "报名海报",
            contentScale = ContentScale.Fit,
            modifier = modifier.height(if (qr) 280.dp else 340.dp),
        )
    } else {
        val request = remember(mediaId, viewModel.token()) {
            ImageRequest.Builder(context).data(viewModel.mediaUrl(mediaId)).apply {
                viewModel.token()?.let { addHeader("Authorization", "Bearer $it") }
            }.size(1080).crossfade(false).build()
        }
        AsyncImage(
            model = request,
            contentDescription = if (qr) "报名二维码" else "报名海报",
            contentScale = ContentScale.Fit,
            modifier = modifier.height(if (qr) 280.dp else 340.dp),
        )
    }
    Text(
        "点击图片放大",
        color = MaterialTheme.radarColors.labelTertiary,
        style = MaterialTheme.typography.bodySmall,
        modifier = Modifier.padding(top = 6.dp),
    )
    OutlinedButton(
        onClick = {
            saving = true
            scope.launch {
                val saved = saveMedia(
                    context = context,
                    mediaUrl = viewModel.mediaUrl(mediaId),
                    token = viewModel.token(),
                    mockResource = mockResource.takeIf { BuildConfig.USE_MOCK },
                    isQr = qr,
                )
                saving = false
                Toast.makeText(context, if (saved) "已保存到图片" else "保存失败，请检查网络或存储空间", Toast.LENGTH_SHORT).show()
            }
        },
        enabled = !saving,
        modifier = Modifier.fillMaxWidth().padding(top = 8.dp),
    ) {
        Icon(Icons.Default.Download, null)
        Text(if (saving) "正在保存" else "保存${if (qr) "二维码" else "海报"}", modifier = Modifier.padding(start = 8.dp))
    }
    if (expanded) {
        Dialog(onDismissRequest = { expanded = false }, properties = DialogProperties(usePlatformDefaultWidth = false)) {
            Surface(
                modifier = Modifier.fillMaxSize().clickable { expanded = false },
                color = Color(0xFF080C10).copy(alpha = 0.96f),
            ) {
                Box(Modifier.fillMaxSize().padding(16.dp), contentAlignment = Alignment.Center) {
                    if (BuildConfig.USE_MOCK) {
                        Image(
                            painter = painterResource(mockResource),
                            contentDescription = if (qr) "放大的报名二维码" else "放大的报名海报",
                            contentScale = ContentScale.Fit,
                            modifier = Modifier.fillMaxWidth().padding(20.dp),
                        )
                    } else {
                        val request = remember(mediaId, viewModel.token()) {
                            ImageRequest.Builder(context).data(viewModel.mediaUrl(mediaId)).apply {
                                viewModel.token()?.let { addHeader("Authorization", "Bearer $it") }
                            }.size(1600).build()
                        }
                        AsyncImage(
                            model = request,
                            contentDescription = if (qr) "放大的报名二维码" else "放大的报名海报",
                            contentScale = ContentScale.Fit,
                            modifier = Modifier.fillMaxWidth().padding(20.dp),
                        )
                    }
                }
            }
        }
    }
}

@Composable
fun SettingsScreen(viewModel: RadarViewModel) {
    val status by viewModel.status.collectAsStateWithLifecycle()
    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("设置与诊断") },
                navigationIcon = {
                    IconButton(onClick = viewModel::showHome) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "返回") }
                },
            )
        },
    ) { padding ->
        Box(Modifier.fillMaxSize().padding(padding), contentAlignment = Alignment.TopCenter) {
            Column(
                Modifier.widthIn(max = 720.dp).fillMaxWidth().verticalScroll(rememberScrollState())
                    .padding(RadarSpacing.screenHorizontal),
            ) {
            Text("基础版同步", style = MaterialTheme.typography.titleLarge)
            Surface(
                modifier = Modifier.fillMaxWidth().padding(top = 12.dp),
                color = MaterialTheme.radarColors.surfaceSecondary,
                shape = RoundedCornerShape(RadarRadius.card),
            ) {
                Column(Modifier.padding(16.dp)) {
                    Text("无需推送资质", fontWeight = FontWeight.Bold)
                    Text(
                        "应用打开时立即同步，也可手动刷新。WorkManager 会尝试约每15分钟补漏，但 Android 可能延后后台任务。",
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.padding(top = 6.dp),
                    )
                }
            }
            HorizontalDivider(Modifier.padding(vertical = RadarSpacing.lg), color = MaterialTheme.radarColors.separator)
            Text("设备状态", style = MaterialTheme.typography.titleLarge)
            DiagnosticRow("接口版本", RadarRepository.API_VERSION)
            DiagnosticRow("构建版本", BuildConfig.VERSION_NAME)
            DiagnosticRow("运行模式", if (BuildConfig.USE_MOCK) "离线演示" else "服务器接口")
            DiagnosticRow("通知权限", "不申请")
            DiagnosticRow("后台补漏", "约15分钟，非准时")
            if (status.message.isNotBlank()) StatusMessage(status)
            OutlinedButton(
                onClick = viewModel::sync,
                enabled = !status.isBusy,
                modifier = Modifier.fillMaxWidth().padding(top = 20.dp),
            ) {
                Icon(Icons.Default.Refresh, null)
                Text(if (status.isBusy) "正在同步" else "立即同步", modifier = Modifier.padding(start = 8.dp))
            }
            OutlinedButton(onClick = viewModel::clearPairing, modifier = Modifier.fillMaxWidth().padding(top = 10.dp)) {
                Text("解除本机配对")
            }
            Text(
                "发现速度取决于 FeedWe、服务器采集和 Android 后台调度。基础版不提供锁屏即时通知。",
                color = MaterialTheme.radarColors.labelTertiary,
                style = MaterialTheme.typography.bodySmall,
                modifier = Modifier.padding(top = 18.dp),
            )
            }
        }
    }
}

@Composable
private fun DiagnosticRow(label: String, value: String) {
    Row(Modifier.fillMaxWidth().padding(top = 12.dp)) {
        Text(
            label,
            modifier = Modifier.width(100.dp),
            color = MaterialTheme.radarColors.labelSecondary,
            style = MaterialTheme.typography.labelMedium,
        )
        Text(value, modifier = Modifier.weight(1f), fontFamily = FontFamily.Monospace)
    }
}

private fun openSafeUrl(context: android.content.Context, value: String) {
    val uri = runCatching { Uri.parse(value) }.getOrNull() ?: return
    if (!isSafeWebUrl(value)) return
    runCatching { context.startActivity(Intent(Intent.ACTION_VIEW, uri)) }
}

private fun isSafeWebUrl(value: String): Boolean {
    val uri = runCatching { Uri.parse(value) }.getOrNull() ?: return false
    return uri.scheme in setOf("http", "https") && !uri.host.isNullOrBlank()
}

private suspend fun saveMedia(
    context: android.content.Context,
    mediaUrl: String,
    token: String?,
    mockResource: Int?,
    isQr: Boolean,
): Boolean = withContext(Dispatchers.IO) {
    runCatching {
        val bytes = if (mockResource != null) {
            val drawable = requireNotNull(context.getDrawable(mockResource))
            val width = drawable.intrinsicWidth.coerceAtLeast(720)
            val height = drawable.intrinsicHeight.coerceAtLeast(720)
            val bitmap = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
            drawable.setBounds(0, 0, width, height)
            drawable.draw(Canvas(bitmap))
            bitmap.toPngBytes()
        } else {
            require(isSafeWebUrl(mediaUrl))
            val connection = URL(mediaUrl).openConnection() as HttpURLConnection
            connection.connectTimeout = 15_000
            connection.readTimeout = 15_000
            token?.let { connection.setRequestProperty("Authorization", "Bearer $it") }
            val rawBytes = try {
                require(connection.responseCode in 200..299)
                connection.inputStream.use { it.readLimited(MAX_MEDIA_BYTES) }
            } finally {
                connection.disconnect()
            }
            decodeBoundedBitmap(rawBytes, MAX_BITMAP_SIDE).toPngBytes()
        }
        val displayName = "buct-radar-${if (isQr) "qr" else "poster"}-${System.currentTimeMillis()}.png"
        val values = ContentValues().apply {
            put(MediaStore.Images.Media.DISPLAY_NAME, displayName)
            put(MediaStore.Images.Media.MIME_TYPE, "image/png")
            put(MediaStore.Images.Media.RELATIVE_PATH, "${Environment.DIRECTORY_PICTURES}/北化二课雷达")
        }
        val uri = requireNotNull(context.contentResolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values))
        context.contentResolver.openOutputStream(uri).use { output -> requireNotNull(output).write(bytes) }
        true
    }.getOrDefault(false)
}

private fun java.io.InputStream.readLimited(maxBytes: Int): ByteArray {
    val output = ByteArrayOutputStream()
    val buffer = ByteArray(DEFAULT_BUFFER_SIZE)
    var total = 0
    while (true) {
        val read = read(buffer)
        if (read < 0) break
        total += read
        require(total <= maxBytes) { "媒体文件过大" }
        output.write(buffer, 0, read)
    }
    return output.toByteArray()
}

private fun decodeBoundedBitmap(bytes: ByteArray, maxSide: Int): Bitmap {
    val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
    require(bounds.outWidth > 0 && bounds.outHeight > 0) { "媒体不是有效图片" }
    var sampleSize = 1
    while (bounds.outWidth / sampleSize > maxSide || bounds.outHeight / sampleSize > maxSide) {
        sampleSize *= 2
    }
    val options = BitmapFactory.Options().apply { inSampleSize = sampleSize }
    return requireNotNull(BitmapFactory.decodeByteArray(bytes, 0, bytes.size, options))
}

private fun Bitmap.toPngBytes(): ByteArray = ByteArrayOutputStream().use { output ->
    try {
        require(compress(Bitmap.CompressFormat.PNG, 100, output))
        output.toByteArray()
    } finally {
        recycle()
    }
}

private const val MAX_MEDIA_BYTES = 10 * 1024 * 1024
private const val MAX_BITMAP_SIDE = 2048
