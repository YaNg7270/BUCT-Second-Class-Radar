package com.buct.secondclassradar

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import com.buct.secondclassradar.ui.RadarApp
import kotlinx.coroutines.flow.MutableStateFlow

class MainActivity : ComponentActivity() {
    private val deepLinkBriefId = MutableStateFlow<Long?>(null)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        handleIntent(intent)
        val container = (application as RadarApplication).container
        setContent {
            RadarApp(
                container = container,
                deepLinkBriefId = deepLinkBriefId,
            )
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        handleIntent(intent)
    }

    private fun handleIntent(intent: Intent?) {
        val uri = intent?.data
        if (uri?.scheme == "buctradar" && uri.host == "brief") {
            deepLinkBriefId.value = uri.pathSegments.firstOrNull()?.toLongOrNull()
        }
    }
}
