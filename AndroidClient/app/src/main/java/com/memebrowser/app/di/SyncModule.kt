package com.memebrowser.app.di

import android.content.Context
import com.jakewharton.retrofit2.converter.kotlinx.serialization.asConverterFactory
import com.memebrowser.app.BuildConfig
import com.memebrowser.app.data.api.MemeApiService
import com.memebrowser.app.data.auth.SessionStore
import com.memebrowser.app.data.sync.SyncAuthInterceptor
import com.memebrowser.app.data.repository.AlbumFileSource
import com.memebrowser.app.data.repository.BatchUploader
import com.memebrowser.app.data.repository.RetrofitBatchUploader
import com.memebrowser.app.data.store.EnvironmentStore
import com.memebrowser.app.data.sync.ContentResolverAlbumFileSource
import com.memebrowser.app.data.sync.DispatchingAlbumFileSource
import com.memebrowser.app.data.sync.AndroidNetworkGate
import com.memebrowser.app.data.sync.MediaStoreAlbumFileSource
import com.memebrowser.app.data.sync.NetworkGate
import com.memebrowser.app.data.sync.SyncServiceStarter
import com.memebrowser.app.data.sync.SyncScope
import com.memebrowser.app.data.sync.SyncSettingsSource
import com.memebrowser.app.data.sync.TrackerSyncSettings
import com.memebrowser.app.service.AndroidServiceStarter
import dagger.Binds
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.android.qualifiers.ApplicationContext
import dagger.hilt.components.SingletonComponent
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.first
import kotlinx.serialization.json.Json
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Interceptor
import okhttp3.OkHttpClient
import okhttp3.logging.HttpLoggingInterceptor
import retrofit2.Retrofit
import java.time.Clock
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit
import javax.inject.Singleton

@Module
@InstallIn(SingletonComponent::class)
abstract class SyncBindingsModule {
    @Binds
    abstract fun bindSyncSettings(impl: TrackerSyncSettings): SyncSettingsSource
}

@Module
@InstallIn(SingletonComponent::class)
object SyncModule {

    @Provides
    @Singleton
    @SyncScope
    fun provideSyncScope(): CoroutineScope = CoroutineScope(SupervisorJob() + Dispatchers.Default)

    /** The default network's validated / unmetered capabilities (A6). */
    @Provides
    @Singleton
    fun provideNetworkGate(gate: AndroidNetworkGate): NetworkGate = gate

    /** Starts the foreground `SyncService` for every started run (A6). */
    @Provides
    @Singleton
    fun provideSyncServiceStarter(starter: AndroidServiceStarter): SyncServiceStarter = starter

    @Provides
    @Singleton
    fun provideAlbumFileSource(@ApplicationContext context: Context): AlbumFileSource =
        DispatchingAlbumFileSource(
            saf = ContentResolverAlbumFileSource(context.contentResolver),
            media = MediaStoreAlbumFileSource(context.contentResolver),
        )

    /**
     * Upload log: request line and status in debug builds, nothing in release. BASIC prints no headers; the credential
     * headers are redacted anyway in case the level is ever raised.
     */
    internal fun uploadLoggingInterceptor(
        debug: Boolean = BuildConfig.DEBUG,
        logger: HttpLoggingInterceptor.Logger = HttpLoggingInterceptor.Logger.DEFAULT,
    ): HttpLoggingInterceptor =
        HttpLoggingInterceptor(logger).apply {
            level = if (debug) HttpLoggingInterceptor.Level.BASIC else HttpLoggingInterceptor.Level.NONE
            redactHeader("Authorization")
            redactHeader("Cookie")
            redactHeader("Set-Cookie")
        }

    /**
     * Timeouts of the upload client (see [provideBatchUploader]) and no redirects (like AuthModule's auth client, P11):
     * a redirect would re-send the multipart body or the bearer elsewhere; a 3xx is a request-level answer instead
     * (prod upload: UNEXPECTED, nothing rejected; capabilities GET: Unavailable).
     */
    internal fun uploadBaseClient(): OkHttpClient.Builder = OkHttpClient.Builder()
        .connectTimeout(10, TimeUnit.SECONDS)
        .writeTimeout(2, TimeUnit.MINUTES)
        .readTimeout(5, TimeUnit.MINUTES)
        .callTimeout(0, TimeUnit.MILLISECONDS)
        .followRedirects(false)
        .followSslRedirects(false)

    private val uploadJson =Json { ignoreUnknownKeys = true; coerceInputValues = true }

    /**
     * The upload client of ONE synced environment (A7b plan D6): [base] (timeouts, connection pool) plus that
     * environment's [SyncAuthInterceptor], then the logging interceptor, so the log line is of the request as sent and
     * still shows no header (BASIC) and no file name.
     */
    internal fun uploadClient(
        base: OkHttpClient,
        environmentId: String,
        sessions: SessionStore,
        clock: Clock,
        logging: Interceptor = uploadLoggingInterceptor(),
    ): OkHttpClient = base.newBuilder()
        .addInterceptor(SyncAuthInterceptor(environmentId, sessions, clock))
        .addInterceptor(logging)
        .build()

    /** The Retrofit service of [baseUrl] (already normalised with a trailing slash) over [client]. */
    internal fun uploadService(baseUrl: String, client: OkHttpClient): MemeApiService =
        Retrofit.Builder()
            .baseUrl(baseUrl)
            .client(client)
            .addConverterFactory(uploadJson.asConverterFactory("application/json".toMediaType()))
            .build()
            .create(MemeApiService::class.java)

    /**
     * Uploads use their own client and one Retrofit per environment, not the app-wide client: that one rewrites every
     * request to the CURRENTLY selected environment (wrong for a sync of another environment), sends the selected
     * environment's bearer, and has a 30 s read timeout, too short while the server checks up to 50 files of 20 MB.
     * Here: 10 s connect, 2 min per write, 5 min to wait for the answer, no overall call limit (a batch can legitimately
     * take minutes). The cache key is the environment id AND its base URL, so a base-URL edit builds a new client and
     * each environment's client carries only its own session (plan D6).
     */
    @Provides
    @Singleton
    fun provideBatchUploader(source: AlbumFileSource, store: EnvironmentStore, sessions: SessionStore): BatchUploader {
        val base = uploadBaseClient().build()
        val logging = uploadLoggingInterceptor()
        val clock = Clock.systemUTC()
        val apis = ConcurrentHashMap<Pair<String, String>, MemeApiService>()
        return RetrofitBatchUploader(source) { environmentId ->
            val baseUrl = store.environments.first().find { it.id == environmentId }?.baseUrl
                ?: return@RetrofitBatchUploader null
            val normalized = baseUrl.trim().trimEnd('/') + "/"
            normalized.toHttpUrl() // throws IllegalArgumentException for an invalid URL (becomes Unexpected)
            apis.getOrPut(environmentId to normalized) {
                uploadService(normalized, uploadClient(base, environmentId, sessions, clock, logging))
            }
        }
    }
}
