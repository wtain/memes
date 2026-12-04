package com.memebrowser.app.data.capabilities

import com.memebrowser.app.data.api.MemeApiService
import com.memebrowser.app.data.api.UrlProvider
import com.memebrowser.app.data.model.CapabilitiesAuth
import com.memebrowser.app.data.model.CapabilitiesResponse
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.transformLatest
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import retrofit2.HttpException
import java.util.concurrent.ConcurrentHashMap
import javax.inject.Inject
import javax.inject.Singleton

/**
 * Reads the capabilities of the selected backend once per base URL and keeps the answer in memory
 * for the session. Failure tolerant: a 404 (old backend without the endpoint) is remembered as
 * "show everything"; a network or other error shows everything now and is retried on the next load.
 */
@Singleton
class CapabilitiesRepository @Inject constructor(
    private val api: MemeApiService,
    private val urlProvider: UrlProvider
) {
    private val cache = ConcurrentHashMap<String, FeatureVisibility>()

    /** The raw answers behind [cache] (absent for a remembered 404). */
    private val responses = ConcurrentHashMap<String, CapabilitiesResponse>()

    /** One request at a time, so [visibility] and [capabilities] collected together share a single load. */
    private val loadLock = Mutex()

    /** Bumped by [invalidate] to re-run the load for the current base URL. */
    private val reloads = MutableStateFlow(0)

    /** Monotonic time of the last [invalidate] that reloaded, per base URL (throttles a burst of 401s). */
    private val lastReload = ConcurrentHashMap<String, Long>()

    /** Monotonic clock in nanoseconds; replaced by tests. */
    internal var nanoTime: () -> Long = System::nanoTime

    /** The selected base URL, re-emitted (same value) after each [invalidate] that reloads it. */
    private val selectedUrl: Flow<String> = combine(urlProvider.baseUrl, reloads) { url, _ -> url }

    /**
     * A 401 from [url] (the auth interceptor calls this): drops the cached answer and loads it again if [url] is still
     * selected, so a prod backend whose earlier load failed (read as "no capabilities", hence no sign-in) can show
     * sign-in. Nothing to do when the cached answer already says prod. At most one reload per URL every
     * [RELOAD_MIN_INTERVAL_NANOS], so a screen of failing image requests does not hammer the endpoint.
     */
    fun invalidate(url: String) {
        if (responses[url]?.stage == PROD) return
        val now = nanoTime()
        var reload = false
        // Atomic per URL, so concurrent 401s on OkHttp threads let exactly one reload through.
        lastReload.compute(url) { _, last ->
            if (last != null && now - last < RELOAD_MIN_INTERVAL_NANOS) last else now.also { reload = true }
        }
        if (!reload) return
        // Collectors briefly see null / show-all again until the reload answers: accepted, the backend is not known
        // to be prod here, so that is what they showed a moment ago anyway (or a dev answer that may now be stale).
        cache.remove(url)
        responses.remove(url)
        if (urlProvider.current() == url) reloads.update { it + 1 }
    }

    /** Emits [FeatureVisibility.ALL] (or the cached answer) at once, then the loaded one, per backend switch. */
    @OptIn(ExperimentalCoroutinesApi::class)
    val visibility: Flow<FeatureVisibility> = selectedUrl.transformLatest { url ->
        val cached = cache[url]
        if (cached != null) {
            emit(cached)
        } else {
            emit(FeatureVisibility.ALL)
            val loaded = load(url)
            if (loaded !== FeatureVisibility.ALL) emit(loaded)
        }
    }

    /**
     * The raw cached answer for the selected base URL: null until loaded, on failure, and for an old backend without
     * the endpoint (404). Shares the cache and the load with [visibility].
     */
    @OptIn(ExperimentalCoroutinesApi::class)
    val capabilities: Flow<CapabilitiesResponse?> = selectedUrl.transformLatest { url ->
        if (cache[url] != null) {
            emit(responses[url])
        } else {
            emit(null)
            load(url)
            emit(responses[url])
        }
    }.distinctUntilChanged()

    /** The `auth` block of [capabilities] (same flow, no second request); null when unknown or an older backend. */
    val auth: Flow<CapabilitiesAuth?> = capabilities.map { it?.auth }.distinctUntilChanged()

    private suspend fun load(url: String): FeatureVisibility = loadLock.withLock { loadLocked(url) }

    private suspend fun loadLocked(url: String): FeatureVisibility {
        cache[url]?.let { return it }
        val response: CapabilitiesResponse = try {
            api.getCapabilities()
        } catch (e: CancellationException) {
            throw e
        } catch (e: HttpException) {
            if (e.code() == 404 && urlProvider.current() == url) cache[url] = FeatureVisibility.ALL
            return FeatureVisibility.ALL
        } catch (e: Exception) {
            return FeatureVisibility.ALL
        }
        val result = FeatureVisibility(response)
        // The request went to whichever backend was current when it ran; only keep it if that is still [url].
        if (urlProvider.current() == url) {
            responses[url] = response
            cache[url] = result
        }
        return result
    }

    private companion object {
        const val PROD = "prod"
        const val RELOAD_MIN_INTERVAL_NANOS = 10_000_000_000L
    }
}
