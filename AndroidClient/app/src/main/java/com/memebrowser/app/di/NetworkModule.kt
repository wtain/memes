package com.memebrowser.app.di

import android.content.Context
import com.jakewharton.retrofit2.converter.kotlinx.serialization.asConverterFactory
import com.memebrowser.app.BuildConfig
import com.memebrowser.app.data.api.MemeApiService
import com.memebrowser.app.data.api.PLACEHOLDER_BASE_URL
import com.memebrowser.app.data.api.UrlProvider
import com.memebrowser.app.data.auth.AuthInterceptor
import com.memebrowser.app.data.auth.SessionStore
import com.memebrowser.app.data.capabilities.CapabilitiesRepository
import com.memebrowser.app.data.telemetry.PageviewReporter
import com.memebrowser.app.data.telemetry.TelemetryApi
import dagger.Module
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.android.qualifiers.ApplicationContext
import dagger.hilt.components.SingletonComponent
import kotlinx.serialization.json.Json
import okhttp3.Cache
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.Interceptor
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.logging.HttpLoggingInterceptor
import retrofit2.Retrofit
import java.io.File
import java.time.Clock
import java.util.concurrent.TimeUnit
import javax.inject.Singleton

@Module
@InstallIn(SingletonComponent::class)
object NetworkModule {

    internal val json = Json {
        ignoreUnknownKeys = true
        coerceInputValues = true
    }

    /** Rewrites every request to the selected base URL, so environment switches take effect immediately. */
    internal fun baseUrlInterceptor(urlProvider: UrlProvider): Interceptor = Interceptor { chain ->
        val original = chain.request()
        val newBase = urlProvider.current().toHttpUrl()
        val newUrl = original.url.newBuilder()
            .scheme(newBase.scheme)
            .host(newBase.host)
            .port(newBase.port)
            .build()
        chain.proceed(original.newBuilder().url(newUrl).build())
    }

    /**
     * Header-level request log in debug builds, off in release; the credential headers are redacted, so no token or
     * cookie ever reaches it.
     */
    internal fun loggingInterceptor(
        debug: Boolean = BuildConfig.DEBUG,
        logger: HttpLoggingInterceptor.Logger = HttpLoggingInterceptor.Logger.DEFAULT,
    ): HttpLoggingInterceptor = HttpLoggingInterceptor(logger).apply {
        level = if (debug) HttpLoggingInterceptor.Level.HEADERS else HttpLoggingInterceptor.Level.NONE
        redactHeader("Authorization")
        redactHeader("Cookie")
        redactHeader("Set-Cookie")
    }

    @Provides
    @Singleton
    fun provideOkHttpClient(
        @ApplicationContext context: Context,
        urlProvider: UrlProvider,
        sessionStore: SessionStore,
        // Lazy: CapabilitiesRepository needs MemeApiService, which needs this client.
        capabilities: dagger.Lazy<CapabilitiesRepository>,
    ): OkHttpClient {
        val cache = Cache(File(context.cacheDir, "okhttp"), 50L * 1024 * 1024)
        // Coil shares this client (MemeBrowserApp.newImageLoader), so image requests follow the same token rule.
        return OkHttpClient.Builder()
            .cache(cache)
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(30, TimeUnit.SECONDS)
            .addInterceptor(baseUrlInterceptor(urlProvider))
            .addInterceptor(
                AuthInterceptor(sessionStore, urlProvider, Clock.systemUTC()) { capabilities.get().invalidate(it) }
            )
            .addInterceptor(loggingInterceptor())
            .build()
    }

    @Provides
    @Singleton
    fun provideRetrofit(okHttpClient: OkHttpClient): Retrofit {
        // Base URL is a placeholder; the interceptor above rewrites it per-request
        return Retrofit.Builder()
            .baseUrl("$PLACEHOLDER_BASE_URL/")
            .client(okHttpClient)
            .addConverterFactory(json.asConverterFactory("application/json".toMediaType()))
            .build()
    }

    @Provides
    @Singleton
    fun provideMemeApiService(retrofit: Retrofit): MemeApiService =
        retrofit.create(MemeApiService::class.java)

    @Provides
    @Singleton
    fun provideTelemetryApi(retrofit: Retrofit): TelemetryApi =
        retrofit.create(TelemetryApi::class.java)

    @Provides
    @Singleton
    fun providePageviewReporter(api: TelemetryApi): PageviewReporter =
        PageviewReporter(api, CoroutineScope(SupervisorJob() + Dispatchers.IO))
}