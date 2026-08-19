package com.buct.secondclassradar

import android.app.Application
import com.buct.secondclassradar.sync.SyncWorker

class RadarApplication : Application() {
    val container: AppContainer by lazy { AppContainer(this) }

    override fun onCreate() {
        super.onCreate()
        SyncWorker.schedule(this)
    }
}
