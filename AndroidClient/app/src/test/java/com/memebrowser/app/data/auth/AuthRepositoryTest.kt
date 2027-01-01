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
import com.memebrowser.app.di.AuthModule
import com.memebrowser.app.di.NetworkModule
import io.mockk.coEvery
import io.mockk.mockk
import io.mockk.spyk
import io.mockk.verify
import kotlinx.coroutines.test.runTest
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import okhttp3.mockwebserver.SocketPolicy
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import retrofit2.Retrofit
import java.io.File
import java.time.Duration
import java.time.Instant

/**
 * Runs the repository through the app's own interceptor chain (base-URL rewrite, then [AuthInterceptor]) against an
 * https MockWebServer, like the app does: the selected base URL is the server's.
 */
class AuthRepositoryTest {

    @get:Rule
    val tmp = TemporaryFolder()

    private val server = MockWebServer()
    private val clock = MutableClock(Instant.parse("2026-12-04T10:00:00Z"))
    private val urls = UrlProvider()
    private val capsApi = mockk<MemeApiService>()
    private val cipher = FakeTokenCipher()
    private lateinit var dataStore: FailingDataStore
    private lateinit var sessions: SessionStore
    private lateinit var repo: AuthRepository
    private lateinit var capabilities: CapabilitiesRepository
    private lateinit var baseUrl: String
    private lateinit var origin: String
    private lateinit var otherHost: String

    /** Runs in the app-level chain BEFORE the base-URL rewrite (simulates a switch while the call waits to be sent). */
    private var beforeRewrite: () -> Unit = {}

    private fun caps(stage: String) = CapabilitiesResponse(
        stage, "general",
        CapabilitiesFeatures(false, true, false, false, false, false, false, false, false, false, false),
        // No role (an older backend's answer): the stored record's role is shown and M-2 never clears a session here.
        CapabilitiesAuth("web-client.apps.example", "closed"), null
    )

    @Before
    fun setUp() {
        val cert = HeldCertificate.Builder()
            .addSubjectAlternativeName("localhost")
            .addSubjectAlternativeName("127.0.0.1")
            .build()
        val serverCerts = HandshakeCertificates.Builder().heldCertificate(cert).build()
        val clientCerts = HandshakeCertificates.Builder().addTrustedCertificate(cert.certificate).build()
        server.useHttps(serverCerts.sslSocketFactory(), false)
        server.start()
        baseUrl = server.url("/").toString()
        origin = AuthRepository.originOf(baseUrl)!!
        otherHost = if (server.hostName == "localhost") "127.0.0.1" else "localhost"

        dataStore = FailingDataStore(
            PreferenceDataStoreFactory.create(produceFile = { File(tmp.root, "auth_sessions.preferences_pb") })
        )
        sessions = SessionStore(dataStore, cipher, clock)
        urls.setEnvironmentId("env-prod")
        urls.setBaseUrl(baseUrl)

        val client = OkHttpClient.Builder()
            .sslSocketFactory(clientCerts.sslSocketFactory(), clientCerts.trustManager)
            // A dropped connection must fail at once. With the retry on, OkHttp reconnects, the mock server has nothing queued
            // and the call waits out the 10 s read timeout; the stuck handler then made server.shutdown() time out (flaky).
            .retryOnConnectionFailure(false)
            .addInterceptor { chain -> beforeRewrite(); chain.proceed(chain.request()) }
            .addInterceptor(NetworkModule.baseUrlInterceptor(urls))
            .addInterceptor(AuthInterceptor(sessions, urls, clock) {})
            .build()
        val retrofit = Retrofit.Builder()
            .baseUrl("http://localhost/")
            .client(client)
            .addConverterFactory(NetworkModule.json.asConverterFactory("application/json".toMediaType()))
            .build()
        val api = AuthModule.authApi(retrofit, client)
        coEvery { capsApi.getCapabilities() } returns caps("prod")
        capabilities = spyk(CapabilitiesRepository(capsApi, urls, sessions))
        repo = AuthRepository(api, sessions, urls, capabilities)
    }

    @After
    fun tearDown() {
        server.shutdown()
    }

    private val tokenBody = """{"sessionToken":"session-token-xyz","expiresAt":"2027-01-03T10:00:00Z",
        "user":{"displayName":"Friend Person","role":"contributor"}}"""

    private fun record(origin: String = this.origin, token: String = "session-token-xyz") =
        SessionRecord("env-prod", origin, token, clock.now.plus(Duration.ofDays(30)), "Friend Person", "user")

    @Test
    fun exchangeSavesSessionForSelectedEnvironmentWithItsOrigin() = runTest {
        server.enqueue(MockResponse().setResponseCode(200).setBody(tokenBody))
        assertEquals(SignInResult.Ok, repo.exchange("google-id-token"))
        val recorded = server.takeRequest()
        assertEquals("/api/auth/token/google", recorded.path)
        assertTrue(recorded.body.readUtf8().contains("\"idToken\":\"google-id-token\""))
        val saved = sessions.current("env-prod")!!
        assertEquals("session-token-xyz", saved.token)
        assertEquals(origin, saved.origin)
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

    /** D1: the capabilities are per caller, so they are reloaded after a sign-in and after a sign-out. */
    @Test
    fun signInAndSignOutRefreshTheCapabilities() = runTest {
        server.enqueue(MockResponse().setResponseCode(200).setBody(tokenBody))
        assertEquals(SignInResult.Ok, repo.exchange("google-id-token"))
        verify(exactly = 1) { capabilities.refresh(baseUrl) }
        server.enqueue(MockResponse().setResponseCode(204))
        repo.signOut()
        verify(exactly = 2) { capabilities.refresh(baseUrl) }
    }

    @Test
    fun exchange401WithTheNotInvitedCodeIsNotInvitedAndSavesNothing() = runTest {
        server.enqueue(MockResponse().setResponseCode(401).setBody("""{"detail":"x","code":"not_invited"}"""))
        assertEquals(SignInResult.NotInvited, repo.exchange("google-id-token"))
        assertNull(sessions.current("env-prod"))
    }

    /** Only the server's `not_invited` code blames the invite: another code, an old server or a proxy page does not. */
    @Test
    fun exchange401WithoutTheNotInvitedCodeIsRefused() = runTest {
        val bodies = listOf(
            """{"detail":"x","code":"refused"}""", """{"detail":"This account is not invited."}""",
            """{"code":["not_invited"]}""", """["not_invited"]""", "<html>401</html>", "",
        )
        for (body in bodies) {
            server.enqueue(MockResponse().setResponseCode(401).setBody(body))
            assertEquals(body, SignInResult.Refused, repo.exchange("google-id-token"))
        }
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

    // ---- I-1: never over http ----

    @Test
    fun exchangeRefusesHttpBaseUrl() = runTest {
        urls.setBaseUrl("http://${server.hostName}:${server.port}/")
        assertEquals(SignInResult.InsecureServer, repo.exchange("google-id-token"))
        assertEquals(0, server.requestCount)
        assertNull(sessions.current("env-prod"))
    }

    @Test
    fun nonceRefusesHttpBaseUrl() = runTest {
        urls.setBaseUrl("http://${server.hostName}:${server.port}/")
        assertThrows(InsecureServerException::class.java) { kotlinx.coroutines.runBlocking { repo.nonce() } }
        assertEquals(0, server.requestCount)
    }

    // ---- I-2: storage failures never crash ----

    @Test
    fun exchangeWithFailingCipherIsUnavailable() = runTest {
        cipher.failEncrypt = true
        server.enqueue(MockResponse().setResponseCode(200).setBody(tokenBody))
        assertEquals(SignInResult.Unavailable, repo.exchange("google-id-token"))
        assertNull(sessions.current("env-prod"))
    }

    @Test
    fun exchangeWithFailingDiskIsUnavailable() = runTest {
        sessions.ensureLoaded()
        dataStore.failWrites = true
        server.enqueue(MockResponse().setResponseCode(200).setBody(tokenBody))
        assertEquals(SignInResult.Unavailable, repo.exchange("google-id-token"))
        assertNull(sessions.peek("env-prod"))
    }

    @Test
    fun signOutSurvivesStoreFailureAndForgetsTheSessionInMemory() = runTest {
        sessions.save(record())
        dataStore.failWrites = true
        server.enqueue(MockResponse().setResponseCode(204))
        repo.signOut() // must not throw
        assertEquals("/api/auth/logout", server.takeRequest().path)
        assertNull(sessions.peek("env-prod"))
    }

    // ---- I-3: the token is only saved for the origin and environment the request was meant for ----

    @Test
    fun exchangeDiscardedWhenEnvironmentSwitchedDuringCall() = runTest {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                urls.setEnvironmentId("env-other") // the user picked another server while the call was in flight
                return MockResponse().setResponseCode(200).setBody(tokenBody)
            }
        }
        assertEquals(SignInResult.Unavailable, repo.exchange("google-id-token"))
        assertNull(sessions.current("env-prod"))
        assertNull(sessions.current("env-other"))
    }

    @Test
    fun exchangeRequestRefusedWhenRewrittenToOtherOrigin() = runTest {
        // The switch happens after the origin was captured but before the base-URL rewrite: the ID token must not leave.
        beforeRewrite = { urls.setBaseUrl("https://$otherHost:${server.port}/") }
        assertEquals(SignInResult.Unavailable, repo.exchange("google-id-token"))
        assertEquals(0, server.requestCount)
        assertNull(sessions.current("env-prod"))
    }

    @Test
    fun nonceRequestRefusedWhenRewrittenToOtherOrigin() = runTest {
        beforeRewrite = { urls.setBaseUrl("https://$otherHost:${server.port}/") }
        assertThrows(java.io.IOException::class.java) { kotlinx.coroutines.runBlocking { repo.nonce() } }
        assertEquals(0, server.requestCount)
    }

    @Test
    fun exchangeDiscardedWhenRedirectedToOtherOrigin() = runTest {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse =
                if (server.requestCount == 1) {
                    MockResponse().setResponseCode(308)
                        .addHeader("Location", "https://$otherHost:${server.port}/api/auth/token/google")
                } else {
                    MockResponse().setResponseCode(200).setBody(tokenBody)
                }
        }
        assertEquals(SignInResult.Unavailable, repo.exchange("google-id-token"))
        assertNull(sessions.current("env-prod"))
    }

    @Test
    fun p11_tokenExchangeRejectsASameOriginRedirect() = runTest {
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse =
                if (server.requestCount == 1) {
                    MockResponse().setResponseCode(307).addHeader("Location", "${baseUrl}api/auth/token/google")
                } else {
                    MockResponse().setResponseCode(200).setBody(tokenBody)
                }
        }
        assertEquals(SignInResult.Unavailable, repo.exchange("google-id-token"))
        assertEquals(1, server.requestCount)
        assertNull(sessions.current("env-prod"))
    }

    // ---- sign-out ----

    @Test
    fun signOutClearsLocallyEvenWhenLogoutFails() = runTest {
        sessions.save(record())
        server.enqueue(MockResponse().setResponseCode(500))
        repo.signOut()
        val recorded = server.takeRequest()
        assertEquals("/api/auth/logout", recorded.path)
        assertEquals("Bearer session-token-xyz", recorded.getHeader("Authorization"))
        assertNull(sessions.current("env-prod"))
    }

    @Test
    fun signOutClearsLocallyOnNetworkFailure() = runTest {
        sessions.save(record())
        server.enqueue(MockResponse().setSocketPolicy(SocketPolicy.DISCONNECT_AT_START))
        repo.signOut() // the IOException is swallowed
        assertNull(sessions.current("env-prod"))
    }

    @Test
    fun signOutSkipsServerWhenBaseUrlNoLongerMatchesOrigin() = runTest {
        sessions.save(record())
        urls.setBaseUrl("http://192.168.1.5:8082/")
        repo.signOut()
        assertEquals(0, server.requestCount)
        assertNull(sessions.current("env-prod"))
    }

    // ---- state ----

    @Test
    fun devEnvironmentStateIsNotRequired() = runTest {
        coEvery { capsApi.getCapabilities() } returns caps("dev")
        sessions.save(record(token = "t"))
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
    fun recordForOtherOriginReadsAsSignedOut() = runTest {
        // The environment's base URL was edited after sign-in: the old session is not usable here.
        sessions.save(record(origin = "https://old-host.example:443"))
        repo.state.test {
            var item = awaitItem()
            while (item == AuthState.NotRequired) item = awaitItem()
            assertEquals(AuthState.SignedOut, item)
            expectNoEvents()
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
