package com.memebrowser.app.ui.auth

import android.app.Activity
import com.memebrowser.app.data.api.UrlProvider
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.memebrowser.app.data.auth.AuthRepository
import com.memebrowser.app.data.auth.AuthSnapshot
import com.memebrowser.app.data.auth.AuthState
import com.memebrowser.app.data.auth.GoogleIdTokenProvider
import com.memebrowser.app.data.auth.IdTokenResult
import com.memebrowser.app.data.auth.InsecureServerException
import com.memebrowser.app.data.auth.SignInResult
import com.memebrowser.app.data.model.CapabilitiesAuth
import com.memebrowser.app.data.telemetry.PageviewReporter
import dagger.hilt.android.lifecycle.HiltViewModel
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import javax.inject.Inject

/** User-facing sign-in texts. */
object SignInMessages {
    const val NOT_SET_UP = "Sign-in is not set up for this server."
    const val NOT_INVITED = "This account is not invited."
    const val REFUSED = "Sign-in was refused."
    const val RATE_LIMITED = "Too many attempts, try again in a minute."
    const val UNAVAILABLE = "Could not reach the server."
    const val NO_ACCOUNT = "Add a Google account to this phone to sign in."
    const val FAILED = "Google sign-in did not work, try again."
    const val INSECURE_SERVER = "Sign-in needs a secure (https) server address."
}

data class SignInUiState(
    val authState: AuthState = AuthState.NotRequired,
    /** Full-screen gate: prod, anonymous access `closed`, signed out. */
    val gateVisible: Boolean = false,
    /** False when the server publishes no Google web client id (no sign-in button). */
    val signInAvailable: Boolean = false,
    /** The selected base URL is not https: sign-in is refused ([SignInMessages.INSECURE_SERVER], no button). */
    val insecureServer: Boolean = false,
    /** Anonymous access is `closed` (or unknown): the screen says the server is for invited users. */
    val invitedOnly: Boolean = true,
    val inProgress: Boolean = false,
    val message: String? = null,
)

/** The published web client id, or null when absent or blank (sign-in not set up). */
internal fun clientIdOf(auth: CapabilitiesAuth?): String? = auth?.googleWebClientId?.takeUnless { it.isBlank() }

/** True when the selected backend requires a signed-in user before anything else can be used. */
internal fun gateVisible(state: AuthState, auth: CapabilitiesAuth?): Boolean =
    state == AuthState.SignedOut && (auth?.anonymousAccess ?: CLOSED) == CLOSED

/** M6: the "for invited users" text is true only while anonymous access is `closed` (unknown counts as closed). */
internal fun invitedOnly(auth: CapabilitiesAuth?): Boolean = (auth?.anonymousAccess ?: CLOSED) == CLOSED

private const val CLOSED = "closed"

@HiltViewModel
class SignInViewModel @Inject constructor(
    private val auth: AuthRepository,
    private val provider: GoogleIdTokenProvider,
    private val pageviews: PageviewReporter,
    private val urlProvider: UrlProvider,
) : ViewModel() {

    private data class Local(val inProgress: Boolean = false, val message: String? = null)

    private val local = MutableStateFlow(Local())

    /** Auth state and the capabilities `auth` block of the selected backend, from ONE emission (M5, no flash of the gate). */
    private val snapshot: StateFlow<AuthSnapshot> =
        auth.snapshot.stateIn(viewModelScope, SharingStarted.Eagerly, AuthSnapshot(AuthState.NotRequired, null))

    init {
        // A message is about the backend it came from: drop it when another environment is selected.
        viewModelScope.launch {
            urlProvider.environmentId.drop(1).collect { local.update { it.copy(message = null) } }
        }
    }

    val state: StateFlow<SignInUiState> =
        combine(snapshot, local, urlProvider.baseUrl) { (authState, caps), local, baseUrl ->
            SignInUiState(
                authState = authState,
                gateVisible = gateVisible(authState, caps),
                invitedOnly = invitedOnly(caps),
                signInAvailable = clientIdOf(caps) != null,
                insecureServer = !isHttps(baseUrl),
                inProgress = local.inProgress,
                message = local.message,
            )
        }.stateIn(viewModelScope, SharingStarted.Eagerly, SignInUiState())

    /** Runs the Google account picker on [activity] (used for this call only, never stored), then the exchange. */
    fun signIn(activity: Activity) {
        val clientId = clientIdOf(snapshot.value.auth) ?: return
        if (!isHttps(urlProvider.current())) return
        if (local.value.inProgress) return
        local.value = Local(inProgress = true)
        // The message belongs to the environment the attempt started on; after a switch it is dropped.
        val startedOn = urlProvider.environmentId.value
        viewModelScope.launch {
            var message: String? = null
            try {
                message = attempt(activity, clientId)
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                message = SignInMessages.UNAVAILABLE
            } finally {
                val sameEnvironment = urlProvider.environmentId.value == startedOn
                local.update { Local(inProgress = false, message = message.takeIf { sameEnvironment }) }
            }
        }
    }

    private fun isHttps(baseUrl: String): Boolean = baseUrl.startsWith("https://", ignoreCase = true)

    /** Sign out from the drawer's account row. Never crashes: a storage failure is swallowed (memory is already cleared). */
    fun signOut() {
        viewModelScope.launch {
            try {
                auth.signOut()
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                // Nothing to show: the account row follows the session state.
            }
        }
    }

    fun dismissMessage() {
        local.update { it.copy(message = null) }
    }

    private suspend fun attempt(activity: Activity, clientId: String): String? {
        val nonce = try {
            auth.nonce()
        } catch (e: CancellationException) {
            throw e
        } catch (_: InsecureServerException) {
            return SignInMessages.INSECURE_SERVER
        } catch (_: Exception) {
            return SignInMessages.UNAVAILABLE
        }
        return when (val token = provider.idToken(activity, clientId, nonce)) {
            is IdTokenResult.Token -> when (auth.exchange(token.idToken)) {
                SignInResult.Ok -> {
                    pageviews.resume()
                    null
                }
                SignInResult.NotInvited -> SignInMessages.NOT_INVITED
                SignInResult.Refused -> SignInMessages.REFUSED
                SignInResult.RateLimited -> SignInMessages.RATE_LIMITED
                SignInResult.Unavailable -> SignInMessages.UNAVAILABLE
                SignInResult.InsecureServer -> SignInMessages.INSECURE_SERVER
            }
            IdTokenResult.Cancelled -> null
            IdTokenResult.NoAccount -> SignInMessages.NO_ACCOUNT
            is IdTokenResult.Failed -> SignInMessages.FAILED
        }
    }
}
