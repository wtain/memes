package com.memebrowser.app.data.sync

import com.memebrowser.app.data.auth.SessionStore
import com.memebrowser.app.data.auth.bearerFor
import kotlinx.coroutines.runBlocking
import okhttp3.Interceptor
import okhttp3.Response
import java.time.Clock

/**
 * The bearer of the SYNCED environment for album-sync requests (A7b plan D6). One instance per upload client, built for
 * one [environmentId]; it never looks at the selected environment (unlike the app-wide `AuthInterceptor`, which must not
 * be reused here). The token is attached only under [bearerFor]'s rule: an unexpired session of [environmentId], over
 * https, to exactly the origin it was signed in on. Any `Authorization` a request already carries is dropped first.
 *
 * On a 401 the token this request carried is cleared with [SessionStore.clearIfToken] (a newer sign-in is kept). Never
 * logs anything; it runs before the upload logging interceptor, which prints no headers.
 */
class SyncAuthInterceptor(
    private val environmentId: String,
    private val sessions: SessionStore,
    private val clock: Clock,
) : Interceptor {

    override fun intercept(chain: Interceptor.Chain): Response {
        val request = chain.request().newBuilder().removeHeader(AUTHORIZATION).build()
        // OkHttp threads are not the main thread; after the first load this returns at once. A storage failure means
        // "no session": the request goes out anonymous and the server's answer decides.
        val record = try {
            runBlocking { sessions.ensureLoaded() }
            sessions.peek(environmentId)
        } catch (_: Exception) {
            null
        }
        val token = bearerFor(request.url, record, clock.instant())
        val sent = if (token != null) request.newBuilder().header(AUTHORIZATION, "Bearer $token").build() else request
        val response = chain.proceed(sent)
        if (response.code == 401 && token != null) {
            try {
                runBlocking { sessions.clearIfToken(environmentId, token) }
            } catch (_: Exception) {
                // The record is forgotten in memory even when the disk write fails; it expires on disk.
            }
        }
        return response
    }

    private companion object {
        const val AUTHORIZATION = "Authorization"
    }
}
