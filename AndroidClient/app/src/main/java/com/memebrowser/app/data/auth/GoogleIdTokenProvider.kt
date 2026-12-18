package com.memebrowser.app.data.auth

import android.app.Activity
import androidx.credentials.CredentialManager
import androidx.credentials.CustomCredential
import androidx.credentials.GetCredentialRequest
import androidx.credentials.exceptions.GetCredentialCancellationException
import androidx.credentials.exceptions.GetCredentialException
import androidx.credentials.exceptions.NoCredentialException
import com.google.android.libraries.identity.googleid.GetGoogleIdOption
import com.google.android.libraries.identity.googleid.GoogleIdTokenCredential
import com.google.android.libraries.identity.googleid.GoogleIdTokenParsingException

sealed interface IdTokenResult {
    data class Token(val idToken: String) : IdTokenResult {
        /** Never print the ID token. */
        override fun toString(): String = "Token(<redacted>)"
    }

    /** The user dismissed the account picker. */
    object Cancelled : IdTokenResult

    /** No Google account on the phone. */
    object NoAccount : IdTokenResult

    /** Any other failure; [kind] is a fixed code (a Credential Manager error type), never user data. */
    data class Failed(val kind: String) : IdTokenResult
}

/** Asks Google for an ID token bound to [nonce], for the backend's web client id. */
interface GoogleIdTokenProvider {
    suspend fun idToken(activity: Activity, webClientId: String, nonce: String): IdTokenResult
}

/** Credential Manager implementation. The [Activity] is only used for this call, never kept. Never logs. */
class CredentialManagerIdTokenProvider : GoogleIdTokenProvider {
    override suspend fun idToken(activity: Activity, webClientId: String, nonce: String): IdTokenResult {
        val credential = try {
            // Built inside the handler: the builders throw IllegalArgumentException on a bad client id, never crash.
            val option = GetGoogleIdOption.Builder()
                .setServerClientId(webClientId)
                .setNonce(nonce)
                .setFilterByAuthorizedAccounts(false)
                .setAutoSelectEnabled(false)
                .build()
            val request = GetCredentialRequest.Builder().addCredentialOption(option).build()
            CredentialManager.create(activity).getCredential(activity, request).credential
        } catch (_: GetCredentialCancellationException) {
            return IdTokenResult.Cancelled
        } catch (_: NoCredentialException) {
            return IdTokenResult.NoAccount
        } catch (e: GetCredentialException) {
            return IdTokenResult.Failed(e.type)
        } catch (_: IllegalArgumentException) {
            return IdTokenResult.Failed("invalid_request")
        }
        if (credential !is CustomCredential ||
            credential.type != GoogleIdTokenCredential.TYPE_GOOGLE_ID_TOKEN_CREDENTIAL
        ) {
            return IdTokenResult.Failed("unexpected_credential")
        }
        return try {
            IdTokenResult.Token(GoogleIdTokenCredential.createFrom(credential.data).idToken)
        } catch (_: GoogleIdTokenParsingException) {
            IdTokenResult.Failed("unparsable_credential")
        }
    }
}
