package com.memebrowser.app.data.auth

import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import app.cash.turbine.test
import com.jakewharton.retrofit2.converter.kotlinx.serialization.asConverterFactory
import com.memebrowser.app.data.api.MemeApiService
import com.memebrowser.app.data.api.UrlProvider
import com.memebrowser.app.data.capabilities.CapabilitiesRepository
import com.memebrowser.app.data.model.CapabilitiesAuth
import com.memebrowser.app.data.model.CapabilitiesFeatures
import com.memebrowser.app.data.model.CapabilitiesResponse
import com.memebrowser.app.di.NetworkModule
import io.mockk.coEvery
import io.mockk.mockk
import kotlinx.coroutines.test.runTest
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import retrofit2.Retrofit
import java.io.File
import java.time.Duration
import java.time.Instant

class AuthRepositoryTest {

    @get:Rule
    val tmp = TemporaryFolder()

    private val server = MockWebServer()
    private val clock = MutableClock(Instant.parse("2026-12-04T10:00:00Z"))
    private val urls = UrlProvider()
    private val capsApi = mockk<MemeApiService>()
    private lateinit var sessions: SessionStore
    private lateinit var repo: AuthRepository

    private fun caps(stage: String) = CapabilitiesResponse(
        stage, "general",
        CapabilitiesFeatures(false, true, false, false, false, false, false, false, false),
        CapabilitiesAuth("web-client.apps.example", "closed")
    )

    @Before
    fun setUp() {
        server.start()
        val api = Retrofit.Builder()
            .baseUrl(server.url("/"))
            .addConverterFactory(NetworkModule.json.asConverterFactory("application/json".toMediaType()))
            .build()
            .create(AuthApi::class.java)
        sessions = SessionStore(
            PreferenceDataStoreFactory.create(produceFile = { File(tmp.root, "auth_sessions.preferences_pb") }),
            FakeTokenCipher(),
            clock,
        )
        urls.setEnvironmentId("env-prod")
        urls.setBaseUrl("https://prod.example:8443/")
        coEvery { capsApi.getCapabilities() } returns caps("prod")
        repo = AuthRepository(api, sessions, urls, CapabilitiesRepository(capsApi, urls))
    }

    @After
    fun tearDown() {
        server.shutdown()
    }

    private val tokenBody = """{"sessionToken":"session-token-xyz","expiresAt":"2027-01-03T10:00:00Z",
        "user":{"displayName":"Friend Person","role":"contributor"}}"""

    @Test
    fun exchangeSavesSessionForSelectedEnvironmentWithItsOrigin() = runTest {
        server.enqueue(MockResponse().setResponseCode(200).setBody(tokenBody))
        assertEquals(SignInResult.Ok, repo.exchange("google-id-token"))
        val recorded = server.takeRequest()
        assertEquals("/api/auth/token/google", recorded.path)
        assertTrue(recorded.body.readUtf8().contains("\"idToken\":\"google-id-token\""))
        val saved = sessions.current("env-prod")!!
        assertEquals("session-token-xyz", saved.token)
        assertEquals("https://prod.example:8443", saved.origin)
        assertEquals(Instant.parse("2027-01-03T10:00:00Z"), saved.expiresAt)
        assertEquals("Friend Person", saved.displayName)
        assertEquals("contributor", saved.role)
        repo.state.test {
            var item = awaitItem()
            while (item !is AuthState.SignedIn) item = awaitItem()
            assertEquals(AuthState.SignedIn("Friend Person", "contributor"), item)
            cancelAndIgnoreRemainingEvents()
        }
    }

    @Test
    fun exchange401IsNotInvitedAndSavesNothing() = runTest {
        server.enqueue(MockResponse().setResponseCode(401).setBody("""{"detail":"not_invited"}"""))
        assertEquals(SignInResult.NotInvited, repo.exchange("google-id-token"))
        assertNull(sessions.current("env-prod"))
    }

    @Test
    fun exchange429IsRateLimited() = runTest {
        server.enqueue(MockResponse().setResponseCode(429))
        assertEquals(SignInResult.RateLimited, repo.exchange("google-id-token"))
        server.enqueue(MockResponse().setResponseCode(503))
        assertEquals(SignInResult.Unavailable, repo.exchange("google-id-token"))
        assertNull(sessions.current("env-prod"))
    }

    @Test
    fun signOutClearsLocallyEvenWhenLogoutFails() = runTest {
        sessions.save(
            SessionRecord("env-prod", "https://prod.example:8443", "session-token-xyz",
                clock.now.plus(Duration.ofDays(30)), "Friend Person", "user")
        )
        server.enqueue(MockResponse().setResponseCode(500))
        repo.signOut()
        val recorded = server.takeRequest()
        assertEquals("/api/auth/logout", recorded.path)
        assertEquals("Bearer session-token-xyz", recorded.getHeader("Authorization"))
        assertNull(sessions.current("env-prod"))
    }

    @Test
    fun signOutSkipsServerWhenBaseUrlNoLongerMatchesOrigin() = runTest {
        sessions.save(
            SessionRecord("env-prod", "https://prod.example:8443", "session-token-xyz",
                clock.now.plus(Duration.ofDays(30)), "Friend Person", "user")
        )
        urls.setBaseUrl("http://192.168.1.5:8082/")
        repo.signOut()
        assertEquals(0, server.requestCount)
        assertNull(sessions.current("env-prod"))
    }

    @Test
    fun devEnvironmentStateIsNotRequired() = runTest {
        coEvery { capsApi.getCapabilities() } returns caps("dev")
        sessions.save(
            SessionRecord("env-prod", "https://prod.example:8443", "t",
                clock.now.plus(Duration.ofDays(30)), "Friend Person", "user")
        )
        repo.state.test {
            assertEquals(AuthState.NotRequired, awaitItem())
            expectNoEvents()
            cancelAndIgnoreRemainingEvents()
        }
    }

    @Test
    fun prodEnvironmentWithoutSessionIsSignedOut() = runTest {
        repo.state.test {
            var item = awaitItem()
            while (item == AuthState.NotRequired) item = awaitItem()
            assertEquals(AuthState.SignedOut, item)
            cancelAndIgnoreRemainingEvents()
        }
    }

    @Test
    fun nonceReturnsServerValue() = runTest {
        server.enqueue(MockResponse().setResponseCode(200).setBody("""{"nonce":"n-123"}"""))
        assertEquals("n-123", repo.nonce())
        assertEquals("/api/auth/nonce", server.takeRequest().path)
    }
}
