package com.buct.secondclassradar.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.activity.compose.BackHandler
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.buct.secondclassradar.AppContainer
import kotlinx.coroutines.flow.StateFlow

@Composable
fun RadarApp(
    container: AppContainer,
    deepLinkBriefId: StateFlow<Long?>,
) {
    RadarTheme {
        val radarViewModel: RadarViewModel = viewModel(factory = RadarViewModel.Factory(container))
        val screen by radarViewModel.screen.collectAsStateWithLifecycle()
        val briefId by deepLinkBriefId.collectAsStateWithLifecycle()

        LaunchedEffect(briefId) {
            briefId?.let(radarViewModel::openBrief)
        }

        BackHandler(enabled = screen is Screen.Detail || screen == Screen.Settings) {
            radarViewModel.showHome()
        }

        when (val current = screen) {
            Screen.Pairing -> PairingScreen(radarViewModel)
            Screen.Home -> HomeScreen(radarViewModel)
            is Screen.Detail -> DetailScreen(radarViewModel, current.id)
            Screen.Settings -> SettingsScreen(radarViewModel)
        }
    }
}
