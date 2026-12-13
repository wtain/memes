package com.memebrowser.app.data.auth

import com.memebrowser.app.data.api.UrlProvider
import kotlinx.coroutines.runBlocking
import okhttp3.HttpUrl
import okhttp3.Interceptor
import okhttp3.Request
import okhttp3.Response
import java.io.IOException
import java.time.Clock
import java.time.Instant

/**
 * The token to send with a request to [requestUrl], or null: only for an existing, unexpired [record], over https, and
 * only when `scheme://host:port` of [requestUrl] is exactly the origin the session was signed in on.
 */
fun bearerFor(requestUrl: HttpUrl, record: SessionRecord?, now: Instant): String? {
    if (record == null) return null
    if (!now.isBefore(record.expiresAt)) return null
    if (requestUrl.scheme != "https") return null
    if (AuthRepository.originOf(requestUrl) != record.origin) return null
    return record.token
}

/**
 * Request tag of the sign-in calls (nonce, exchange): the environment and `scheme://host:port` they were meant for,
 * captured together when the call was built. [AuthInterceptor] refuses the call when the final URL differs.
 */
data class ExpectedOrigin(val environmentId: String, val origin: String)

/** The sign-in call would have gone to another origin or environment, or over http; nothing was sent. */
class OriginChangedException : IOException("sign-in request destination changed; not sent")

/**
 * Adds `Authorization: Bearer <token>` of the selected environment's session to requests that go to that session's own
 * https origin ([bearerFor]). Runs after the base-URL rewrite (so it sees the real destination) and before the logging
 * interceptor (which redacts the header). A request that already has an Authorization header (logout) keeps it only
 * under the same https + origin rule, else it is removed ([checkPreset]).
 *
 * On a 401: the token this request carried is cleared ([SessionStore.clearIfToken], so a newer sign-in is kept), and,
 * when the 401 came from the selected base URL, [onUnauthorized] is called with that base URL (the capabilities reload,
 * so a prod backend whose capabilities failed to load can still offer sign-in). A 401 from the capabilities call itself
 * is excluded, so it cannot loop. Never logs anything.
 *
 * A request tagged with [ExpectedOrigin] (the sign-in calls) is refused with [OriginChangedException] before it is sent
 * when its final URL is not https, its origin is not the expected one, or another environment is now selected.
 */
class AuthInterceptor(
    private val sessions: SessionStore,
    private val urlProvider: UrlProvider,
    private val clock: Clock,
    private val onUnauthorized: (baseUrl: String) -> Unit,
) : Interceptor {

    override fun intercept(chain: Interceptor.Chain): Response {
        val request = chain.request()
        val environmentId = urlProvider.environmentId.value
        request.tag(ExpectedOrigin::class.java)?.let { expected ->
            if (request.url.scheme != "https" ||
                AuthRepository.originOf(request.url) != expected.origin ||
                environmentId != expected.environmentId
            ) {
                throw OriginChangedException()
            }
        }
        val preset = request.header(AUTHORIZATION)
        if (preset != null) return chain.proceed(checkPreset(request, preset))
        val token = environmentId?.let { bearerFor(request.url, sessions.peek(it), clock.instant()) }
        val sent = if (token != null) request.newBuilder().header(AUTHORIZATION, "Bearer $token").build() else request
        val response = chain.proceed(sent)
        if (response.code == 401) {
            if (token != null && environmentId != null) {
                // OkHttp threads are not the main thread; the store's write is a short local DataStore edit.
                runBlocking { sessions.clearIfToken(environmentId, token) }
            }
            val baseUrl = urlProvider.current()
            if (request.url.encodedPath != CAPABILITIES_PATH &&
                AuthRepository.originOf(request.url) == AuthRepository.originOf(baseUrl)
            ) {
                onUnauthorized(baseUrl)
            }
        }
        return response
    }

    /**
     * A preset `Authorization` (the explicit logout call) obeys the same rule as an attached one: it is kept only when it is
     * the bearer of a stored, unexpired session and [bearerFor] allows that session's token for the request's final URL
     * (https, the session's own origin). Anything else is removed, so a base-URL edit or an environment switch between
     * building and sending the call cannot carry the token to another host or over http. Its 401 is left to the caller.
     */
    private fun checkPreset(request: Request, preset: String): Request {
        val token = preset.removePrefix(BEARER_PREFIX).takeIf { preset.startsWith(BEARER_PREFIX) }
        val now = clock.instant()
        val allowed = token != null && sessions.snapshot.value.values.any {
            it.token == token && bearerFor(request.url, it, now) == token
        }
        return if (allowed) request else request.newBuilder().removeHeader(AUTHORIZATION).build()
    }

    private companion object {
        const val BEARER_PREFIX = "Bearer "
        const val AUTHORIZATION = "Authorization"
        const val CAPABILITIES_PATH = "/api/diagnostics/capabilities"
    }
}
