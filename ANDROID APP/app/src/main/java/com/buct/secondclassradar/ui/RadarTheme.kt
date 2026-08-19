package com.buct.secondclassradar.ui

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Shapes
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

private val LightColors = lightColorScheme(
    primary = LightRadarColors.accent,
    onPrimary = Color.White,
    primaryContainer = LightRadarColors.accentContainer,
    onPrimaryContainer = Color(0xFF0A3451),
    secondary = LightRadarColors.success,
    onSecondary = Color.White,
    secondaryContainer = LightRadarColors.successContainer,
    onSecondaryContainer = Color(0xFF123E2D),
    tertiary = LightRadarColors.urgent,
    onTertiary = Color.White,
    tertiaryContainer = LightRadarColors.urgentContainer,
    onTertiaryContainer = Color(0xFF5C160F),
    background = Color(0xFFF6F7F9),
    onBackground = LightRadarColors.labelPrimary,
    surface = LightRadarColors.surfaceRaised,
    onSurface = LightRadarColors.labelPrimary,
    surfaceVariant = LightRadarColors.surfaceSecondary,
    onSurfaceVariant = LightRadarColors.labelSecondary,
    outline = LightRadarColors.labelTertiary,
    outlineVariant = LightRadarColors.separator,
    error = LightRadarColors.urgent,
    errorContainer = LightRadarColors.urgentContainer,
    onErrorContainer = Color(0xFF5C160F),
)

private val DarkColors = darkColorScheme(
    primary = DarkRadarColors.accent,
    onPrimary = Color(0xFF06203A),
    primaryContainer = DarkRadarColors.accentContainer,
    onPrimaryContainer = Color(0xFFDCEEFF),
    secondary = DarkRadarColors.success,
    onSecondary = Color(0xFF123E2D),
    secondaryContainer = DarkRadarColors.successContainer,
    onSecondaryContainer = Color(0xFFDDF3E8),
    tertiary = DarkRadarColors.urgent,
    onTertiary = Color(0xFF5B211A),
    tertiaryContainer = DarkRadarColors.urgentContainer,
    onTertiaryContainer = Color(0xFFFFE4DE),
    background = Color(0xFF0E151B),
    onBackground = DarkRadarColors.labelPrimary,
    surface = DarkRadarColors.surfaceRaised,
    onSurface = DarkRadarColors.labelPrimary,
    surfaceVariant = DarkRadarColors.surfaceSecondary,
    onSurfaceVariant = DarkRadarColors.labelSecondary,
    outline = DarkRadarColors.labelTertiary,
    outlineVariant = DarkRadarColors.separator,
    error = DarkRadarColors.urgent,
    errorContainer = DarkRadarColors.urgentContainer,
    onErrorContainer = Color(0xFFFFE4DE),
)

private val RadarShapes = Shapes(
    small = RoundedCornerShape(RadarRadius.control),
    medium = RoundedCornerShape(RadarRadius.card),
    large = RoundedCornerShape(RadarRadius.section),
)

private val RadarTypography = Typography().copy(
    headlineLarge = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.Bold,
        fontSize = 32.sp,
        lineHeight = 38.sp,
        letterSpacing = (-0.4).sp,
    ),
    headlineMedium = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.Bold,
        fontSize = 26.sp,
        lineHeight = 32.sp,
        letterSpacing = (-0.2).sp,
    ),
    titleLarge = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.SemiBold,
        fontSize = 20.sp,
        lineHeight = 27.sp,
    ),
    titleMedium = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.SemiBold,
        fontSize = 17.sp,
        lineHeight = 23.sp,
    ),
    bodyLarge = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.Normal,
        fontSize = 16.sp,
        lineHeight = 24.sp,
    ),
    bodyMedium = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.Normal,
        fontSize = 14.sp,
        lineHeight = 21.sp,
    ),
    bodySmall = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.Normal,
        fontSize = 12.sp,
        lineHeight = 18.sp,
    ),
    labelLarge = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.SemiBold,
        fontSize = 14.sp,
        lineHeight = 20.sp,
    ),
    labelMedium = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.SemiBold,
        fontSize = 12.sp,
        lineHeight = 17.sp,
    ),
    labelSmall = TextStyle(
        fontFamily = FontFamily.SansSerif,
        fontWeight = FontWeight.Medium,
        fontSize = 11.sp,
        lineHeight = 15.sp,
    ),
)

@Composable
fun RadarTheme(content: @Composable () -> Unit) {
    val darkTheme = isSystemInDarkTheme()
    CompositionLocalProvider(
        LocalRadarSemanticColors provides if (darkTheme) DarkRadarColors else LightRadarColors,
    ) {
        MaterialTheme(
            colorScheme = if (darkTheme) DarkColors else LightColors,
            typography = RadarTypography,
            shapes = RadarShapes,
            content = content,
        )
    }
}
