package com.memebrowser.app.data.capabilities

import com.memebrowser.app.data.api.MemeApiService
import com.memebrowser.app.data.api.UrlProvider
import com.memebrowser.app.data.auth.AuthRepository
import com.memebrowser.app.data.auth.SessionRecord
import com.memebrowser.app.data.auth.SessionStore
import com.memebrowser.app.data.model.CapabilitiesAuth
import com.memebrowser.app.data.model.CapabilitiesResponse
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.emitAll
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.transformLatest
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import retrofit2.HttpException
import java.util.Objects
import java.util.concurrent.ConcurrentHashMap
import javax.inject.Inject
import javax.inject.Singleton

/** Whether the capabilities of the selected backend, for the current caller, are known (A7b D3). */
sealed interface CapabilitiesStatus {
    object Loading : CapabilitiesStatus

    /** Loaded, or an old backend without the endpoint (404). */
    object Ready : CapabilitiesStatus

    /** A network or other error: nothing is known about this backend. */
    object Failed : CapabilitiesStatus
}

/**
 * Reads the capabilities of the selected backend and keeps the answer in memory for the process, per CALLER: the
 * backend answers for whoever asks (role and role-gated flags), so the cache key is the base URL plus an in-memory
 * fingerprint of the session the request carries (A7b D1). The fingerprint is a hash of the token and its expiry; it is
 * never persisted or logged.
 *
 * Failure tolerant: a 404 (old backend without the endpoint) is remembered as "show every dev entry"; a network or other
 * error shows them now ([status] says [CapabilitiesStatus.Failed]) and is retried on the next selection change or
 * [refresh]. While the answer for a new caller of the same base URL loads (after a sign-in or sign-out), the last answer
 * of that base URL stays visible, so a prod backend never reads as "unknown" for a moment.
 *
 * M-2 (A7b D16): an answer with role `anonymous` to a request that carried a stored session means the server no longer
 * knows that session (revoked or expired); the session is cleared, with no extra request.
 */
@Singleton
class CapabilitiesRepository @Inject constructor(
    private val api: MemeApiService,
    private val urlProvider: UrlProvider,
    private val sessions: SessionStore,
) {
    /** Who asks: the base URL and the fingerprint of the session sent with the request (null: none is sent). */
    private data class Key(val url: String, val fingerprint: Int?)

    /** A loaded answer; [response] is null for an old backend without the endpoint (404). */
    private class Entry(val response: CapabilitiesResponse?, val visibility: FeatureVisibility)

    private val cache = ConcurrentHashMap<Key, Entry>()

    /** The newest entry per base URL, whoever asked: shown while the answer for another caller loads. */
    private val latest = ConcurrentHashMap<String, Entry>()

    /** Monotonic time of the last failed load per key: collectors within [FAILURE_SHARE_NANOS] share that failure. */
    private val failures = ConcurrentHashMap<Key, Long>()

    /** One request at a time, so [visibility], [capabilities] and [status] collected together share a single load. */
    private val loadLock = Mutex()

    /** Bumped by [invalidate] and [refresh] to re-run the load for the current selection. */
    private val reloads = MutableStateFlow(0)

    /** Monotonic time of the last [invalidate] that reloaded, per base URL (throttles a burst of 401s). */
    private val lastReload = ConcurrentHashMap<String, Long>()

    /** Monotonic clock in nanoseconds; replaced by tests. */
    internal var nanoTime: () -> Long = System::nanoTime

    /**
     * The selected caller, re-emitted (same value) after each reload. The stored sessions are loaded first, so the first
     * load of a cold start is already made for the signed-in caller (not once anonymously, then again).
     */
    private val selectedKey: Flow<Key> = flow {
        loadSessionsQuietly()
        emitAll(
            combine(urlProvider.baseUrl, urlProvider.environmentId, sessions.snapshot, reloads) { url, id, snapshot, generation ->
                keyOf(url, id?.let { snapshot[it] }) to generation
            }
                .distinctUntilChanged()
                .map { it.first }
        )
    }

    /**
     * A 401 from [url] (the auth interceptor calls this): drops the cached answers and loads again if [url] is still
     * selected, so a prod backend whose earlier load failed (read as "no capabilities", hence no sign-in) can show
     * sign-in. Nothing to do when the last answer already says prod. At most one reload per URL every
     * [RELOAD_MIN_INTERVAL_NANOS], so a screen of failing image requests does not hammer the endpoint.
     */
    fun invalidate(url: String) {
        if (latest[url]?.response?.stage == PROD) return
        val now = nanoTime()
        var reload = false
        // Atomic per URL, so concurrent 401s on OkHttp threads let exactly one reload through.
        lastReload.compute(url) { _, last ->
            if (last != null && now - last < RELOAD_MIN_INTERVAL_NANOS) last else now.also { reload = true }
        }
        if (!reload) return
        // Collectors briefly see null / show-all again until the reload answers: accepted, the backend is not known
        // to be prod here, so that is what they showed a moment ago anyway (or a dev answer that may now be stale).
        latest.remove(url)
        forget(url)
        if (urlProvider.current() == url) reloads.update { it + 1 }
    }

    /**
     * Loads the answer for [url] again, whatever it said before (no prod shortcut, no throttle): after a sign-in, a
     * sign-out, a role refusal, or "Try again" on the unreachable screen. The last answer stays visible meanwhile.
     */
    fun refresh(url: String) {
        forget(url)
        if (urlProvider.current() == url) reloads.update { it + 1 }
    }

    private fun forget(url: String) {
        cache.keys.removeAll { it.url == url }
        failures.keys.removeAll { it.url == url }
    }

    /**
     * Emits the cached answer, or the last one of this base URL (else [FeatureVisibility.ALL]) at once and then the loaded
     * one, per selection change. A failed load shows [FeatureVisibility.ALL] (see [status]).
     */
    @OptIn(ExperimentalCoroutinesApi::class)
    val visibility: Flow<FeatureVisibility> = selectedKey.transformLatest { key ->
        val cached = cache[key]
        if (cached != null) {
            emit(cached.visibility)
        } else {
            val shown = latest[key.url]?.visibility ?: FeatureVisibility.ALL
            emit(shown)
            val loaded = load(key)?.visibility ?: FeatureVisibility.ALL
            if (loaded !== shown) emit(loaded)
        }
    }

    /**
     * The raw answer for the selected caller: null until anything is known for this base URL, on failure, and for an old
     * backend without the endpoint (404). Shares the cache and the load with [visibility].
     */
    @OptIn(ExperimentalCoroutinesApi::class)
    val capabilities: Flow<CapabilitiesResponse?> = selectedKey.transformLatest { key ->
        val cached = cache[key]
        if (cached != null) {
            emit(cached.response)
        } else {
            emit(latest[key.url]?.response)
            emit(load(key)?.response)
        }
    }.distinctUntilChanged()

    /** [CapabilitiesStatus] of the selected caller; shares the cache and the load with [visibility]. */
    @OptIn(ExperimentalCoroutinesApi::class)
    val status: Flow<CapabilitiesStatus> = selectedKey.transformLatest { key ->
        if (cache[key] != null) {
            emit(CapabilitiesStatus.Ready)
        } else {
            emit(CapabilitiesStatus.Loading)
            emit(if (load(key) != null) CapabilitiesStatus.Ready else CapabilitiesStatus.Failed)
        }
    }.distinctUntilChanged()

    /** The `auth` block of [capabilities] (same flow, no second request); null when unknown or an older backend. */
    val auth: Flow<CapabilitiesAuth?> = capabilities.map { it?.auth }.distinctUntilChanged()

    /** The entry for [key], or null when the load failed. */
    private suspend fun load(key: Key): Entry? = loadLock.withLock { loadLocked(key) }

    private suspend fun loadLocked(key: Key): Entry? {
        cache[key]?.let { return it }
        failures[key]?.let { if (nanoTime() - it < FAILURE_SHARE_NANOS) return null }
        loadSessionsQuietly()
        val response: CapabilitiesResponse = try {
            api.getCapabilities()
        } catch (e: CancellationException) {
            throw e
        } catch (e: HttpException) {
            if (e.code() != 404) return failed(key)
            return Entry(null, FeatureVisibility.ALL).also { keep(key, it) }
        } catch (e: Exception) {
            return failed(key)
        }
        val entry = Entry(response, FeatureVisibility(response))
        // The request went to whichever backend and session were current when it ran; only keep it if they still are.
        if (keep(key, entry)) clearUnknownSession(key, entry)
        return entry
    }

    private fun failed(key: Key): Entry? {
        failures[key] = nanoTime()
        return null
    }

    private fun keep(key: Key, entry: Entry): Boolean {
        if (currentKey() != key) return false
        cache[key] = entry
        latest[key.url] = entry
        failures.remove(key)
        return true
    }

    /** M-2: the request carried the stored session of [key] and the server answered as for an anonymous caller. */
    private suspend fun clearUnknownSession(key: Key, entry: Entry) {
        if (key.fingerprint == null || entry.response?.role != ANONYMOUS) return
        val environmentId = urlProvider.environmentId.value ?: return
        val record = sessions.snapshot.value[environmentId] ?: return
        if (fingerprintOf(key.url, record) != key.fingerprint) return
        // The same answer holds for the caller without a session: no second request once the record is gone.
        cache[Key(key.url, null)] = entry
        try {
            sessions.clearIfToken(environmentId, record.token)
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // Disk failure: the record is already forgotten in memory (SessionStore.remove).
        }
    }

    private suspend fun loadSessionsQuietly() {
        try {
            sessions.ensureLoaded()
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // Unreadable store: no session is known, the caller is anonymous.
        }
    }

    private fun currentKey(): Key {
        val id = urlProvider.environmentId.value
        return keyOf(urlProvider.current(), id?.let { sessions.snapshot.value[it] })
    }

    private fun keyOf(url: String, record: SessionRecord?): Key = Key(url, record?.let { fingerprintOf(url, it) })

    private companion object {
        const val PROD = "prod"
        const val ANONYMOUS = "anonymous"
        const val RELOAD_MIN_INTERVAL_NANOS = 10_000_000_000L
        const val FAILURE_SHARE_NANOS = 2_000_000_000L

        /**
         * Non-secret identity of [record] when the auth interceptor sends it to [url] (same https origin), else null.
         * In memory only: never persisted, never logged.
         */
        fun fingerprintOf(url: String, record: SessionRecord): Int? {
            if (!url.startsWith("https://", ignoreCase = true)) return null
            if (AuthRepository.originOf(url) != record.origin) return null
            return Objects.hash(record.token, record.expiresAt)
        }
    }
}
