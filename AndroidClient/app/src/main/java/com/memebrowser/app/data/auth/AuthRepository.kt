package com.memebrowser.app.data.auth

import com.memebrowser.app.data.api.UrlProvider
import com.memebrowser.app.data.capabilities.CapabilitiesRepository
import com.memebrowser.app.data.model.AuthTokenRequest
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.flatMapLatest
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.flow.map
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import retrofit2.HttpException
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

sealed interface SignInResult {
    object Ok : SignInResult
    /** HTTP 401: the Google account is not invited (or the ID token was refused). */
    object NotInvited : SignInResult
    /** HTTP 429. */
    object RateLimited : SignInResult
    /** Any other failure (network, other status, unreadable answer). */
    object Unavailable : SignInResult
}

/**
 * Sign-in state and actions for the SELECTED environment ([UrlProvider.environmentId] / [UrlProvider.baseUrl]).
 * Never logs a token, ID token, nonce or email.
 */
@Singleton
class AuthRepository @Inject constructor(
    private val api: AuthApi,
    private val sessions: SessionStore,
    private val urlProvider: UrlProvider,
    capabilities: CapabilitiesRepository,
) {
    @OptIn(ExperimentalCoroutinesApi::class)
    val state: Flow<AuthState> =
        combine(urlProvider.environmentId, capabilities.capabilities.map { it?.stage == PROD }) { id, prod -> id to prod }
            .distinctUntilChanged()
            .flatMapLatest { (id, prod) ->
                when {
                    !prod -> flowOf(AuthState.NotRequired)
                    id == null -> flowOf(AuthState.SignedOut)
                    else -> sessions.session(id).map { record ->
                        if (record == null) AuthState.SignedOut else AuthState.SignedIn(record.displayName, record.role)
                    }
                }
            }
            .distinctUntilChanged()

    /** A fresh sign-in nonce from the selected backend; throws on failure (the caller shows "unavailable"). */
    suspend fun nonce(): String = api.nonce().nonce

    /** Exchanges a Google ID token for a session of the selected environment and stores it. */
    suspend fun exchange(idToken: String): SignInResult {
        // Captured before the call: the session belongs to the environment the request was meant for.
        val environmentId = urlProvider.environmentId.value ?: return SignInResult.Unavailable
        val origin = originOf(urlProvider.current()) ?: return SignInResult.Unavailable
        val answer = try {
            api.exchange(AuthTokenRequest(idToken))
        } catch (e: CancellationException) {
            throw e
        } catch (e: HttpException) {
            return when (e.code()) {
                401 -> SignInResult.NotInvited
                429 -> SignInResult.RateLimited
                else -> SignInResult.Unavailable
            }
        } catch (_: Exception) {
            return SignInResult.Unavailable
        }
        val expiresAt = parseInstant(answer.expiresAt) ?: return SignInResult.Unavailable
        sessions.save(
            SessionRecord(
                environmentId = environmentId,
                origin = origin,
                token = answer.sessionToken,
                expiresAt = expiresAt,
                displayName = answer.user.displayName,
                role = answer.user.role,
            )
        )
        return SignInResult.Ok
    }

    /** Best-effort `POST /api/auth/logout`, then the local session is cleared whatever the call did. */
    suspend fun signOut() {
        val environmentId = urlProvider.environmentId.value ?: return
        val record = sessions.current(environmentId) ?: return
        try {
            // Only tell the server when the selected backend is still the session's origin (the interceptor enforces
            // this too, on the final URL); otherwise just forget the session locally.
            if (originOf(urlProvider.current()) == record.origin) api.logout("Bearer ${record.token}")
        } catch (e: CancellationException) {
            sessions.clearIfToken(environmentId, record.token)
            throw e
        } catch (_: Exception) {
            // Ignored on purpose: the local session goes away anyway; the server one expires.
        }
        sessions.clearIfToken(environmentId, record.token)
    }

    companion object {
        private const val PROD = "prod"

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
