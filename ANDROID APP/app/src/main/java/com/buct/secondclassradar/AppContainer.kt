package com.buct.secondclassradar

import android.content.Context
import com.buct.secondclassradar.data.RadarRepository
import com.buct.secondclassradar.data.api.RadarApi
import com.buct.secondclassradar.data.db.RadarDatabase
import com.buct.secondclassradar.security.SecureTokenStore
import com.google.gson.Gson
import okhttp3.OkHttpClient
import retrofit2.Retrofit
import retrofit2.converter.gson.GsonConverterFactory
import java.util.concurrent.TimeUnit

class AppContainer(context: Context) {
    val context: Context = context.applicationContext
    private val appContext = this.context
    private val gson = Gson()
    private val tokenStore = SecureTokenStore(appContext)
    private val database = RadarDatabase.create(appContext)
    private val httpClient = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .callTimeout(20, TimeUnit.SECONDS)
        .addInterceptor { chain ->
            val request = chain.request().newBuilder().apply {
                tokenStore.getToken()?.let { header("Authorization", "Bearer $it") }
                header("X-Radar-API-Version", RadarRepository.API_VERSION)
            }.build()
            chain.proceed(request)
        }
        .build()
    private val api = Retrofit.Builder()
        .baseUrl(BuildConfig.API_BASE_URL)
        .client(httpClient)
        .addConverterFactory(GsonConverterFactory.create(gson))
        .build()
        .create(RadarApi::class.java)

    val repository = RadarRepository(
        context = appContext,
        api = api,
        dao = database.briefDao(),
        tokenStore = tokenStore,
        gson = gson,
    )
}
