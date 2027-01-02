package com.memebrowser.app.data.auth

import com.memebrowser.app.data.api.UrlProvider
import com.memebrowser.app.data.capabilities.CapabilitiesRepository
import com.memebrowser.app.data.model.AuthTokenRequest
import com.memebrowser.app.data.model.CapabilitiesAuth
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.flatMapLatest
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.flow.map
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.ResponseBody
import java.io.IOException
import java.time.Instant
import java.time.OffsetDateTime
import javax.inject.Inject
import javax.inject.Singleton

sealed interface AuthState {
    /** The selected backend is not a prod stage (or its capabilities are not known): no sign-in needed. */
    object NotRequired : AuthState
    object SignedOut : AuthState
    data class SignedIn(val displayName: String, val role: String) : AuthState
}

/** The sign-in [state] and the capabilities `auth` block (null when unknown) it was derived from. */
data class AuthSnapshot(val state: AuthState, val auth: CapabilitiesAuth?)

sealed interface SignInResult {
    object Ok : SignInResult
    /** HTTP 401 with the code `not_invited`: a verified Google account that is not invited, or is disabled. */
    object NotInvited : SignInResult
    /** Any other HTTP 401: the ID token was refused, or the app or the server is misconfigured. */
    object Refused : SignInResult
    /** HTTP 429. */
    object RateLimited : SignInResult
    /**
     * Any other failure (network, other status, unreadable answer, a storage failure while saving, or the request went
     * to another origin or the user switched environments meanwhile: nothing saved).
     */
    object Unavailable : SignInResult
    /** The selected base URL is not https: refused before any request. */
    object InsecureServer : SignInResult
}

/** Thrown by [AuthRepository.nonce] when the selected base URL is not https; nothing was sent. */
class InsecureServerException : IOException("sign-in needs an https server address")

/**
 * Sign-in state and actions for the SELECTED environment ([UrlProvider.environmentId] / [UrlProvider.baseUrl]).
 * Never logs a token, ID token, nonce or email.
 */
@Singleton
class AuthRepository @Inject constructor(
    private val api: AuthApi,
    private val sessions: SessionStore,
    private val urlProvider: UrlProvider,
    private val capabilities: CapabilitiesRepository,
) {
    private data class Selection(
        val environmentId: String?,
        val origin: String?,
        val prod: Boolean,
        val auth: CapabilitiesAuth?,
        /** The caller's role in the capabilities answer (fresh, D17); null when unknown. */
        val role: String?,
    )

    /**
     * The sign-in state of the SELECTED environment together with the capabilities `auth` block it was derived from, in
     * ONE emission (M5): a consumer never combines two flows of the same answer, so it can never see a new state next to
     * a stale block. A stored record counts only while its origin is the selected base URL's origin: after a base-URL
     * edit the old session reads as [AuthState.SignedOut] (a fresh sign-in overwrites it). The role of
     * [AuthState.SignedIn] is the capabilities answer's when it names a signed-in role, else the one stored at sign-in.
     */
    @OptIn(ExperimentalCoroutinesApi::class)
    val snapshot: Flow<AuthSnapshot> =
        combine(
            urlProvider.environmentId,
            urlProvider.baseUrl,
            capabilities.capabilities,
        ) { id, baseUrl, caps -> Selection(id, originOf(baseUrl), caps?.stage == PROD, caps?.auth, caps?.role) }
            .distinctUntilChanged()
            .flatMapLatest { (id, origin, prod, auth, role) ->
                when {
                    !prod -> flowOf(AuthSnapshot(AuthState.NotRequired, auth))
                    id == null -> flowOf(AuthSnapshot(AuthState.SignedOut, auth))
                    else -> sessions.session(id).map { record ->
                        if (record == null || record.origin != origin) AuthSnapshot(AuthState.SignedOut, auth)
                        else AuthSnapshot(
                            AuthState.SignedIn(record.displayName, role?.takeIf { it in SIGNED_IN_ROLES } ?: record.role),
                            auth,
                        )
                    }
                }
            }
            .distinctUntilChanged()

    val state: Flow<AuthState> = snapshot.map { it.state }.distinctUntilChanged()

    /**
     * A fresh sign-in nonce from the selected backend. Throws [InsecureServerException] for a non-https base URL (nothing
     * sent), any other exception on failure (the caller shows "unavailable").
     */
    suspend fun nonce(): String {
        val expected = expectedOrigin() ?: throw InsecureServerException()
        return api.nonce(expected).nonce
    }

    /**
     * Exchanges a Google ID token for a session of the selected environment and stores it. Only over https; the session
     * is saved only when the request finally went to the origin captured at the start and the same environment is still
     * selected. A storage failure is [SignInResult.Unavailable], never a crash.
     */
    suspend fun exchange(idToken: String): SignInResult {
        // Captured before the call: the session belongs to the environment and origin the request was meant for.
        if (urlProvider.environmentId.value == null) return SignInResult.Unavailable
        val expected = expectedOrigin() ?: return SignInResult.InsecureServer
        val response = try {
            api.exchange(AuthTokenRequest(idToken), expected)
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // Network failure, or the interceptor refused a changed destination (OriginChangedException).
            return SignInResult.Unavailable
        }
        if (!response.isSuccessful) {
            return when (response.code()) {
                401 -> if (refusalCode(response.errorBody()) == NOT_INVITED) SignInResult.NotInvited else SignInResult.Refused
                429 -> SignInResult.RateLimited
                else -> SignInResult.Unavailable
            }
        }
        // Where the request finally went (after any redirect), and whether another environment was selected meanwhile.
        if (originOf(response.raw().request.url) != expected.origin ||
            urlProvider.environmentId.value != expected.environmentId
        ) {
            return SignInResult.Unavailable
        }
        val answer = response.body() ?: return SignInResult.Unavailable
        val expiresAt = parseInstant(answer.expiresAt) ?: return SignInResult.Unavailable
        try {
            sessions.save(
                SessionRecord(
                    environmentId = expected.environmentId,
                    origin = expected.origin,
                    token = answer.sessionToken,
                    expiresAt = expiresAt,
                    displayName = answer.user.displayName,
                    role = answer.user.role,
                )
            )
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // Keystore or disk failure: not signed in; the server session expires on its own. Nothing is logged.
            return SignInResult.Unavailable
        }
        // The capabilities answer for the new caller (role, contributor flags), D1.
        capabilities.refresh(urlProvider.current())
        return SignInResult.Ok
    }

    /**
     * Best-effort `POST /api/auth/logout`, then the local session is cleared whatever the call did. Never throws except
     * cancellation: a storage failure is swallowed (the session is still forgotten in memory, [SessionStore]).
     */
    suspend fun signOut() {
        val environmentId = urlProvider.environmentId.value ?: return
        val record = try {
            sessions.current(environmentId)
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            null
        } ?: return
        try {
            // Only tell the server when the selected backend is still the session's origin (the interceptor enforces
            // this too, on the final URL); otherwise just forget the session locally.
            if (originOf(urlProvider.current()) == record.origin) api.logout("Bearer ${record.token}")
        } catch (e: CancellationException) {
            clearQuietly(environmentId, record.token)
            throw e
        } catch (_: Exception) {
            // Ignored on purpose: the local session goes away anyway; the server one expires.
        }
        clearQuietly(environmentId, record.token)
        capabilities.refresh(urlProvider.current())
    }

    private suspend fun clearQuietly(environmentId: String, token: String) {
        try {
            sessions.clearIfToken(environmentId, token)
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // Disk or DataStore failure: the record is already gone from memory.
        }
    }

    /** The string `code` of a 401 answer, or null (no body, not a JSON object, not a string). */
    private fun refusalCode(body: ResponseBody?): String? = try {
        body?.source()?.let { source ->
            source.request(MAX_ERROR_BYTES)
            val text = source.buffer.readUtf8(minOf(source.buffer.size, MAX_ERROR_BYTES))
            val code = (Json.parseToJsonElement(text) as? JsonObject)?.get("code") as? JsonPrimitive
            code?.takeIf { it.isString }?.content
        }
    } catch (_: Exception) {
        null
    }

    /** The selected environment and its https origin, or null when none is selected or the base URL is not https. */
    private fun expectedOrigin(): ExpectedOrigin? {
        val environmentId = urlProvider.environmentId.value ?: return null
        val url = try {
            urlProvider.current().toHttpUrl()
        } catch (_: IllegalArgumentException) {
            return null
        }
        if (url.scheme != "https") return null
        return ExpectedOrigin(environmentId, originOf(url))
    }

    companion object {
        private const val PROD = "prod"
        private const val NOT_INVITED = "not_invited"
        private const val MAX_ERROR_BYTES = 4096L
        private val SIGNED_IN_ROLES = setOf("user", "contributor", "admin")

        /** `scheme://host:port` of [baseUrl] (port always explicit), or null for an invalid URL. */
        fun originOf(baseUrl: String): String? = try {
            originOf(baseUrl.toHttpUrl())
        } catch (_: IllegalArgumentException) {
            null
        }

        /** `scheme://host:port` of [url] (port always explicit, IPv6 host bracketed). */
        fun originOf(url: HttpUrl): String {
            val host = if (url.host.contains(':')) "[${url.host}]" else url.host
            return "${url.scheme}://$host:${url.port}"
        }

        private fun parseInstant(value: String): Instant? = try {
            OffsetDateTime.parse(value).toInstant()
        } catch (_: Exception) {
            null
        }
    }
}
