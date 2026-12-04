package com.memebrowser.app.data.auth

import com.memebrowser.app.data.api.UrlProvider
import kotlinx.coroutines.runBlocking
import okhttp3.HttpUrl
import okhttp3.Interceptor
import okhttp3.Response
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
 * Adds `Authorization: Bearer <token>` of the selected environment's session to requests that go to that session's own
 * https origin ([bearerFor]). Runs after the base-URL rewrite (so it sees the real destination) and before the logging
 * interceptor (which redacts the header). A request that already has an Authorization header (logout) is left alone.
 *
 * On a 401: the token this request carried is cleared ([SessionStore.clearIfToken], so a newer sign-in is kept), and,
 * when the 401 came from the selected base URL, [onUnauthorized] is called with that base URL (the capabilities reload,
 * so a prod backend whose capabilities failed to load can still offer sign-in). A 401 from the capabilities call itself
 * is excluded, so it cannot loop. Never logs anything.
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
        val token = if (request.header(AUTHORIZATION) == null && environmentId != null) {
            bearerFor(request.url, sessions.peek(environmentId), clock.instant())
        } else {
            null
        }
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

    private companion object {
        const val AUTHORIZATION = "Authorization"
        const val CAPABILITIES_PATH = "/api/diagnostics/capabilities"
    }
}
