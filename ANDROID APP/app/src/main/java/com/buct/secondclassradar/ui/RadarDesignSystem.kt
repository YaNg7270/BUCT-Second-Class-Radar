package com.buct.secondclassradar.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.ReadOnlyComposable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp

@Immutable
data class RadarSemanticColors(
    val accent: Color,
    val accentContainer: Color,
    val labelPrimary: Color,
    val labelSecondary: Color,
    val labelTertiary: Color,
    val separator: Color,
    val surfaceSecondary: Color,
    val surfaceRaised: Color,
    val urgent: Color,
    val urgentContainer: Color,
    val warning: Color,
    val warningContainer: Color,
    val success: Color,
    val successContainer: Color,
)

internal val LightRadarColors = RadarSemanticColors(
    accent = Color(0xFF1769AA),
    accentContainer = Color(0xFFDCEEFF),
    labelPrimary = Color(0xFF17212B),
    labelSecondary = Color(0xFF52606D),
    labelTertiary = Color(0xFF75818C),
    separator = Color(0xFFD9E0E6),
    surfaceSecondary = Color(0xFFF0F3F6),
    surfaceRaised = Color(0xFFFFFFFF),
    urgent = Color(0xFFB83222),
    urgentContainer = Color(0xFFFFE4DE),
    warning = Color(0xFF855C00),
    warningContainer = Color(0xFFFFEFC4),
    success = Color(0xFF2C6F52),
    successContainer = Color(0xFFDDF3E8),
)

internal val DarkRadarColors = RadarSemanticColors(
    accent = Color(0xFF94C8F2),
    accentContainer = Color(0xFF173B55),
    labelPrimary = Color(0xFFF2F5F7),
    labelSecondary = Color(0xFFBCC6CE),
    labelTertiary = Color(0xFF909CA6),
    separator = Color(0xFF34424D),
    surfaceSecondary = Color(0xFF18232C),
    surfaceRaised = Color(0xFF202D37),
    urgent = Color(0xFFFFB4A8),
    urgentContainer = Color(0xFF5B211A),
    warning = Color(0xFFF0C66E),
    warningContainer = Color(0xFF493A16),
    success = Color(0xFF8ED3B1),
    successContainer = Color(0xFF193D2E),
)

internal val LocalRadarSemanticColors = staticCompositionLocalOf { LightRadarColors }

val androidx.compose.material3.MaterialTheme.radarColors: RadarSemanticColors
    @Composable
    @ReadOnlyComposable
    get() = LocalRadarSemanticColors.current

object RadarSpacing {
    val xxs = 4.dp
    val xs = 8.dp
    val sm = 12.dp
    val md = 16.dp
    val lg = 20.dp
    val xl = 24.dp
    val xxl = 32.dp
    val screenHorizontal = 16.dp
}

object RadarRadius {
    val control = 12.dp
    val card = 20.dp
    val section = 24.dp
    val capsule = 50.dp
}

object RadarElevation {
    val content = 0.dp
    val navigation = 1.dp
    val floating = 3.dp
}

object RadarStroke {
    val hairline = 1.dp
}

object RadarMotion {
    const val quickMillis = 160
    const val standardMillis = 240
}

object RadarOpacity {
    const val disabled = 0.42f
    const val secondary = 0.72f
    const val separator = 0.72f
}
