package com.memebrowser.app.data.repository

import android.util.Log
import com.memebrowser.app.data.api.MemeApiService
import com.memebrowser.app.data.model.DescriptionFeedbackResponse
import com.memebrowser.app.data.model.HealthResponse
import com.memebrowser.app.data.model.ImageDescription
import com.memebrowser.app.data.model.Meme
import com.memebrowser.app.data.model.MemeSearchResponse
import com.memebrowser.app.data.model.StatisticsResponse
import com.memebrowser.app.data.model.TrendEntry
import com.memebrowser.app.data.model.TrendsRun
import com.memebrowser.app.data.model.UploadResponse
import com.memebrowser.app.di.NetworkModule
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.ResponseBody
import javax.inject.Inject
import javax.inject.Singleton

@Singleton
open class MemeRepository @Inject constructor(
    private val api: MemeApiService,
    private val okHttpClient: OkHttpClient
) {
    // Without the app client's interceptors: they send every request to the selected server, with its token.
    private val healthClient by lazy {
        okHttpClient.newBuilder()
            .apply { interceptors().clear() }
            .cache(null)
            .build()
    }

    companion object {
        private const val TAG = "MemeRepository"
    }

    suspend fun search(
        query: String?,
        facets: String?,
        cursor: String?,
        limit: Int = 20
    ): Result<MemeSearchResponse> = runCatching {
        api.searchMemes(
            query = query?.takeIf { it.isNotBlank() },
            facets = facets?.takeIf { it.isNotBlank() },
            cursor = cursor,
            limit = limit
        )
    }

    suspend fun getMeme(id: String): Result<Meme> = runCatching {
        api.getMeme(id)
    }

    suspend fun markFlagged(id: String): Result<Unit> = runCatching {
        val response = api.markFlagged(id)
        if (!response.isSuccessful) error("HTTP ${response.code()}")
    }

    suspend fun unmarkFlagged(id: String): Result<Unit> = runCatching {
        val response = api.unmarkFlagged(id)
        if (!response.isSuccessful) error("HTTP ${response.code()}")
    }

    /**
     * Succeeds only when the server at [baseUrl] (selected or not) reports that it and its database are up. The path is
     * under `/api`, the only part a prod proxy forwards to the backend.
     */
    suspend fun healthCheck(baseUrl: String): Result<Unit> = runCatching {
        withContext(Dispatchers.IO) {
            // Replaces the whole path, as the base URL rewrite of the API calls keeps only scheme, host and port.
            val url = requireNotNull(baseUrl.toHttpUrl().resolve("/api/diagnostics/health"))
            healthClient.newCall(Request.Builder().url(url).build()).execute().use { response ->
                if (!response.isSuccessful) error("HTTP ${response.code}")
                val health = NetworkModule.json.decodeFromString<HealthResponse>(response.body.string())
                check(health.backend && health.database) { "Server is up, its database is not" }
            }
        }
    }

    suspend fun getFlagged(cursor: String?, limit: Int = 20): Result<MemeSearchResponse> = runCatching {
        api.getFlagged(limit = limit, cursor = cursor)
    }

    suspend fun getSimilarMemes(id: String, source: String = "image"): Result<List<Meme>> = runCatching {
        api.getSimilarMemes(id, source).items ?: emptyList()
    }

    suspend fun getDescriptions(id: String): Result<List<ImageDescription>> = runCatching {
        api.getDescriptions(id)
    }

    suspend fun setDescriptionFeedback(id: String, promptKey: String, action: String): Result<DescriptionFeedbackResponse> = runCatching {
        if (action == "approve") api.approveDescription(id, promptKey) else api.rejectDescription(id, promptKey)
    }

    suspend fun uploadImages(parts: List<MultipartBody.Part>): Result<UploadResponse> = runCatching {
        api.uploadImages(parts)
    }

    suspend fun getTrendsDates(): Result<List<String>> = runCatching {
        api.getTrendsDates()
    }

    suspend fun getLatestTrendsRun(date: String): Result<TrendsRun> = runCatching {
        api.getLatestTrendsRun(date)
    }

    suspend fun getTrendsEntries(runId: String): Result<List<TrendEntry>> = runCatching {
        api.getTrendsEntries(runId)
    }

    suspend fun getRecommendations(query: String?, cursor: String?, limit: Int = 20): Result<MemeSearchResponse> = runCatching {
        api.getRecommendations(query = query, limit = limit, cursor = cursor)
    }

    suspend fun getStatistics(): Result<StatisticsResponse> = runCatching {
        api.getStatistics()
    }

    suspend fun downloadImage(id: String): Result<ResponseBody> {
        Log.d(TAG, "downloadImage: requesting id=$id")
        return runCatching { api.downloadImage(id) }
            .onSuccess { body ->
                Log.d(TAG, "downloadImage: ok id=$id contentType=${body.contentType()} contentLength=${body.contentLength()}")
            }
            .onFailure { e ->
                Log.e(TAG, "downloadImage: failed id=$id", e)
            }
    }

    /**
     * Best-effort report of a successful gallery save, linked to the search that led to it when [searchId] is
     * known (epic meme-popularity, S6). Never throws.
     */
    suspend fun recordSave(id: String, searchId: String? = null): Result<Unit> =
        runCatching {
            val response = api.recordSave(id, searchId)
            if (!response.isSuccessful) error("recordSave: HTTP ${response.code()}")
        }.onFailure { e ->
            Log.e(TAG, "recordSave: failed id=$id", e)
        }
}
