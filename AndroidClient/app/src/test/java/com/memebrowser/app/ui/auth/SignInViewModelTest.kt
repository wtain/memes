package com.memebrowser.app.ui.auth

import android.app.Activity
import com.memebrowser.app.data.api.UrlProvider
import com.memebrowser.app.data.auth.AuthRepository
import com.memebrowser.app.data.auth.AuthSnapshot
import com.memebrowser.app.data.auth.AuthState
import com.memebrowser.app.data.auth.GoogleIdTokenProvider
import com.memebrowser.app.data.auth.IdTokenResult
import com.memebrowser.app.data.auth.SignInResult
import com.memebrowser.app.data.model.CapabilitiesAuth
import com.memebrowser.app.data.telemetry.PageviewReporter
import com.memebrowser.app.util.MainDispatcherRule
import io.mockk.coEvery
import io.mockk.coVerify
import io.mockk.every
import io.mockk.mockk
import io.mockk.verify
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class SignInViewModelTest {

    @get:Rule
    val mainDispatcherRule = MainDispatcherRule()

    private val authState = MutableStateFlow<AuthState>(AuthState.SignedOut)
    private val capsAuth = MutableStateFlow<CapabilitiesAuth?>(CapabilitiesAuth(CLIENT_ID, "closed"))
    private val repository = mockk<AuthRepository>(relaxed = true).also {
        every { it.state } returns authState
        every { it.snapshot } returns combine(authState, capsAuth) { state, auth -> AuthSnapshot(state, auth) }
        coEvery { it.nonce() } returns NONCE
    }
    private val provider = FakeIdTokenProvider()
    private val pageviews = mockk<PageviewReporter>(relaxed = true)
    private val activity = mockk<Activity>()
    private val urlProvider = UrlProvider().also {
        it.setEnvironmentId("prod-a")
        it.setBaseUrl("https://prod-a.example/")
    }

    private fun viewModel() = SignInViewModel(repository, provider, pageviews, urlProvider)

    /** D17: the drawer's account row signs out through this ViewModel; a failure never crashes. */
    @Test
    fun signOutCallsTheRepositoryAndSwallowsFailures() = runTest {
        coEvery { repository.signOut() } throws java.io.IOException("disk full")
        val vm = viewModel()
        vm.signOut()
        coVerify(exactly = 1) { repository.signOut() }
    }

    @Test
    fun signInSuccessMovesToSignedIn() = runTest {
        provider.result = IdTokenResult.Token("id-token")
        coEvery { repository.exchange("id-token") } answers {
            authState.value = AuthState.SignedIn("Ann", "admin")
            SignInResult.Ok
        }
        val vm = viewModel()
        assertTrue(vm.state.value.gateVisible)

        vm.signIn(activity)

        assertEquals(AuthState.SignedIn("Ann", "admin"), vm.state.value.authState)
        assertFalse(vm.state.value.gateVisible)
        assertFalse(vm.state.value.inProgress)
        assertNull(vm.state.value.message)
        assertEquals(listOf(Triple(CLIENT_ID, NONCE, activity)), provider.calls)
        verify(exactly = 1) { pageviews.resume() }
    }

    @Test
    fun m6_invitedOnlyTextShowsOnlyWhenAnonymousAccessIsClosed() = runTest {
        val vm = viewModel()
        assertTrue(vm.state.value.invitedOnly)

        capsAuth.value = CapabilitiesAuth(CLIENT_ID, "browse")

        assertFalse(vm.state.value.invitedOnly)
    }

    @Test
    fun cancelledCredentialLeavesSignedOutWithoutExchange() = runTest {
        provider.result = IdTokenResult.Cancelled
        val vm = viewModel()

        vm.signIn(activity)

        assertEquals(AuthState.SignedOut, vm.state.value.authState)
        assertNull(vm.state.value.message)
        assertFalse(vm.state.value.inProgress)
        coVerify(exactly = 0) { repository.exchange(any()) }
        verify(exactly = 0) { pageviews.resume() }
    }

    @Test
    fun noAccountShowsAddAccountMessage() = runTest {
        provider.result = IdTokenResult.NoAccount
        val vm = viewModel()

        vm.signIn(activity)

        assertEquals("Add a Google account to this phone to sign in.", vm.state.value.message)
        coVerify(exactly = 0) { repository.exchange(any()) }
    }

    @Test
    fun notInvitedShowsCopy() = runTest {
        provider.result = IdTokenResult.Token("id-token")
        val vm = viewModel()

        coEvery { repository.exchange(any()) } returns SignInResult.NotInvited
        vm.signIn(activity)
        assertEquals("This account is not invited.", vm.state.value.message)

        coEvery { repository.exchange(any()) } returns SignInResult.Refused
        vm.signIn(activity)
        assertEquals("Sign-in was refused.", vm.state.value.message)

        coEvery { repository.exchange(any()) } returns SignInResult.RateLimited
        vm.signIn(activity)
        assertEquals("Too many attempts, try again in a minute.", vm.state.value.message)

        coEvery { repository.exchange(any()) } returns SignInResult.Unavailable
        vm.signIn(activity)
        assertEquals("Could not reach the server.", vm.state.value.message)

        coEvery { repository.nonce() } throws java.io.IOException("down")
        vm.signIn(activity)
        assertEquals("Could not reach the server.", vm.state.value.message)

        assertEquals(AuthState.SignedOut, vm.state.value.authState)
        verify(exactly = 0) { pageviews.resume() }
    }

    @Test
    fun missingClientIdDisablesSignIn() = runTest {
        capsAuth.value = CapabilitiesAuth(googleWebClientId = null, anonymousAccess = "closed")
        val vm = viewModel()

        assertFalse(vm.state.value.signInAvailable)
        assertTrue(vm.state.value.gateVisible)
        vm.signIn(activity)
        assertTrue(provider.calls.isEmpty())
        coVerify(exactly = 0) { repository.nonce() }

        // An older backend without the auth block reads the same way, and as closed.
        capsAuth.value = null
        assertFalse(vm.state.value.signInAvailable)
        assertTrue(vm.state.value.gateVisible)

        capsAuth.value = CapabilitiesAuth(CLIENT_ID, "closed")
        assertTrue(vm.state.value.signInAvailable)
    }

    @Test
    fun blankClientIdCountsAsNotSetUp() = runTest {
        capsAuth.value = CapabilitiesAuth(googleWebClientId = "  ", anonymousAccess = "closed")
        val vm = viewModel()

        assertFalse(vm.state.value.signInAvailable)
        assertTrue(vm.state.value.gateVisible)
        vm.signIn(activity)
        assertTrue(provider.calls.isEmpty())
        coVerify(exactly = 0) { repository.nonce() }
    }

    @Test
    fun messageClearedWhenEnvironmentChangesOrDismissed() = runTest {
        provider.result = IdTokenResult.NoAccount
        val vm = viewModel()

        vm.signIn(activity)
        assertEquals(SignInMessages.NO_ACCOUNT, vm.state.value.message)
        urlProvider.setEnvironmentId("prod-b")
        assertNull(vm.state.value.message)

        vm.signIn(activity)
        assertEquals(SignInMessages.NO_ACCOUNT, vm.state.value.message)
        vm.dismissMessage()
        assertNull(vm.state.value.message)
    }

    @Test
    fun insecureServerShowsMessageAndNoSignIn() = runTest {
        urlProvider.setBaseUrl("http://prod-a.example/")
        provider.result = IdTokenResult.Token("id-token")
        val vm = viewModel()

        assertTrue(vm.state.value.insecureServer)
        assertTrue(vm.state.value.gateVisible)
        vm.signIn(activity)
        assertTrue(provider.calls.isEmpty())
        coVerify(exactly = 0) { repository.nonce() }
        assertEquals("Sign-in needs a secure (https) server address.", SignInMessages.INSECURE_SERVER)

        urlProvider.setBaseUrl("https://prod-a.example/")
        assertFalse(vm.state.value.insecureServer)
    }

    @Test
    fun insecureAnswersFromRepositoryShowTheHttpsMessage() = runTest {
        provider.result = IdTokenResult.Token("id-token")
        val vm = viewModel()

        coEvery { repository.exchange(any()) } returns SignInResult.InsecureServer
        vm.signIn(activity)
        assertEquals(SignInMessages.INSECURE_SERVER, vm.state.value.message)

        coEvery { repository.nonce() } throws com.memebrowser.app.data.auth.InsecureServerException()
        vm.signIn(activity)
        assertEquals(SignInMessages.INSECURE_SERVER, vm.state.value.message)
    }

    @Test
    fun noMessageAfterSwitchDuringSignIn() = runTest {
        provider.result = IdTokenResult.Token("id-token")
        coEvery { repository.exchange(any()) } coAnswers {
            urlProvider.setEnvironmentId("prod-b") // the user chose another server while the exchange ran
            kotlinx.coroutines.yield() // like a real network call: the switch's own clearing runs before the answer
            SignInResult.NotInvited
        }
        val vm = viewModel()

        vm.signIn(activity)

        assertNull(vm.state.value.message)
        assertFalse(vm.state.value.inProgress)
    }

    @Test
    fun unexpectedFailureShowsUnavailableInsteadOfCrashing() = runTest {
        provider.result = IdTokenResult.Token("id-token")
        coEvery { repository.exchange(any()) } throws IllegalStateException("boom")
        val vm = viewModel()

        vm.signIn(activity)

        assertEquals(SignInMessages.UNAVAILABLE, vm.state.value.message)
        assertFalse(vm.state.value.inProgress)
    }

    @Test
    fun gateShownOnlyForClosedProdSignedOut() = runTest {
        val vm = viewModel()
        assertTrue(vm.state.value.gateVisible)

        authState.value = AuthState.NotRequired // dev
        assertFalse(vm.state.value.gateVisible)

        authState.value = AuthState.SignedOut
        capsAuth.value = CapabilitiesAuth(CLIENT_ID, "browse")
        assertFalse(vm.state.value.gateVisible)

        capsAuth.value = CapabilitiesAuth(CLIENT_ID, "closed")
        authState.value = AuthState.SignedIn("Ann", "user")
        assertFalse(vm.state.value.gateVisible)

        authState.value = AuthState.SignedOut
        assertTrue(vm.state.value.gateVisible)
    }

    private class FakeIdTokenProvider : GoogleIdTokenProvider {
        var result: IdTokenResult = IdTokenResult.Cancelled
        val calls = mutableListOf<Triple<String, String, Activity>>()
        override suspend fun idToken(activity: Activity, webClientId: String, nonce: String): IdTokenResult {
            calls += Triple(webClientId, nonce, activity)
            return result
        }
    }

    private companion object {
        const val CLIENT_ID = "web-client.apps.googleusercontent.com"
        const val NONCE = "nonce-1"
    }
}
