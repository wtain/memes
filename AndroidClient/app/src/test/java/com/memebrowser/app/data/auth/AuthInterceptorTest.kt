package com.memebrowser.app.data.auth

import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import app.cash.turbine.test
import com.memebrowser.app.data.api.MemeApiService
import com.memebrowser.app.data.api.UrlProvider
import com.memebrowser.app.data.capabilities.CapabilitiesRepository
import com.memebrowser.app.data.model.CapabilitiesAuth
import com.memebrowser.app.data.model.CapabilitiesFeatures
import com.memebrowser.app.data.model.CapabilitiesResponse
import com.memebrowser.app.di.NetworkModule
import io.mockk.coEvery
import io.mockk.mockk
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.runTest
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.mockwebserver.Dispatcher
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.RecordedRequest
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.io.IOException
import java.time.Duration
import java.time.Instant
import java.util.Collections

class AuthInterceptorTest {

    // ---- pure bearerFor ----

    private val now = Instant.parse("2026-12-04T10:00:00Z")

    private fun rec(origin: String = "https://prod.example:443", expiresAt: Instant = now.plus(Duration.ofDays(1))) =
        SessionRecord("env-a", origin, TOKEN, expiresAt, "Friend", "user")

    @Test
    fun sentForMatchingHttpsOrigin() {
        assertEquals(TOKEN, bearerFor("https://prod.example/api/images?limit=1".toHttpUrl(), rec(), now))
        assertEquals(TOKEN, bearerFor("https://prod.example:443/api/x".toHttpUrl(), rec(), now))
    }

    @Test
    fun notSentOverHttp() {
        // Even when the stored origin itself is plain http (a record that should never exist), no token over http.
        assertNull(bearerFor("http://prod.example/api/x".toHttpUrl(), rec("http://prod.example:80"), now))
        assertNull(bearerFor("http://prod.example:443/api/x".toHttpUrl(), rec(), now))
    }

    @Test
    fun notSentForOtherHost() {
        assertNull(bearerFor("https://other.example/api/x".toHttpUrl(), rec(), now))
        assertNull(bearerFor("https://evil.prod.example/api/x".toHttpUrl(), rec(), now))
    }

    @Test
    fun notSentForOtherPort() {
        assertNull(bearerFor("https://prod.example:8443/api/x".toHttpUrl(), rec(), now))
    }

    @Test
    fun notSentWhenExpired() {
        assertNull(bearerFor("https://prod.example/api/x".toHttpUrl(), rec(expiresAt = now), now))
        assertNull(bearerFor("https://prod.example/api/x".toHttpUrl(), null, now))
    }

    // ---- interceptor over TLS ----

    @get:Rule
    val tmp = TemporaryFolder()

    private val server = MockWebServer()
    private val clock = MutableClock(now)
    private val urls = UrlProvider()
    private val logLines: MutableList<String> = Collections.synchronizedList(mutableListOf())
    private val unauthorizedCalls: MutableList<String> = Collections.synchronizedList(mutableListOf())
    private var onUnauthorized: (String) -> Unit = { unauthorizedCalls += it }
    private lateinit var sessions: SessionStore
    private lateinit var client: OkHttpClient
    private lateinit var baseUrl: String
    private lateinit var otherHost: String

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
        otherHost = if (server.hostName == "localhost") "127.0.0.1" else "localhost"

        sessions = SessionStore(
            PreferenceDataStoreFactory.create(produceFile = { File(tmp.root, "auth_sessions.preferences_pb") }),
            FakeTokenCipher(),
            clock,
        )
        urls.setEnvironmentId("env-a")
        urls.setBaseUrl(baseUrl)
        client = OkHttpClient.Builder()
            .sslSocketFactory(clientCerts.sslSocketFactory(), clientCerts.trustManager)
            .addInterceptor(NetworkModule.baseUrlInterceptor(urls))
            .addInterceptor(AuthInterceptor(sessions, urls, clock) { onUnauthorized(it) })
            .addInterceptor(NetworkModule.loggingInterceptor { logLines += it })
            .build()
    }

    @After
    fun tearDown() {
        server.shutdown()
    }

    private fun signIn(env: String = "env-a", token: String = TOKEN) = runBlocking {
        sessions.save(
            SessionRecord(env, AuthRepository.originOf(baseUrl)!!, token, now.plus(Duration.ofDays(30)), "Friend", "user")
        )
    }

    /** Placeholder URL like the app's Retrofit; the base-URL interceptor rewrites it to the selected backend. */
    private fun call(path: String = "/api/images") =
        client.newCall(Request.Builder().url("http://localhost$path").build()).execute().use { it.code }

    @Test
    fun tokenIsSentToItsOwnOrigin() {
        signIn()
        server.enqueue(MockResponse())
        call()
        assertEquals("Bearer $TOKEN", server.takeRequest().getHeader("Authorization"))
    }

    @Test
    fun tokenNotSentAfterSwitchToOtherEnvironment() {
        signIn()
        urls.setEnvironmentId("env-b") // same backend URL, other environment: its own (absent) session applies
        server.enqueue(MockResponse())
        call()
        assertNull(server.takeRequest().getHeader("Authorization"))
    }

    @Test
    fun tokenNotSentWhenBaseUrlHostChanged() {
        signIn()
        // Same environment id, but its base URL now names another host (an edit, or the id/url switch window).
        urls.setBaseUrl("https://$otherHost:${server.port}/")
        server.enqueue(MockResponse())
        call()
        assertNull(server.takeRequest().getHeader("Authorization"))
    }

    /** Like the explicit logout call: the request already carries `Authorization: Bearer <token>`. */
    private fun callWithPreset(token: String = TOKEN, path: String = "/api/auth/logout") =
        client.newCall(
            Request.Builder().url("http://localhost$path").header("Authorization", "Bearer $token").build()
        ).execute().use { it.code }

    @Test
    fun presetTokenKeptForItsOwnOrigin() {
        signIn()
        server.enqueue(MockResponse())
        callWithPreset()
        assertEquals("Bearer $TOKEN", server.takeRequest().getHeader("Authorization"))
    }

    @Test
    fun logoutTokenNotSentWhenBaseUrlHostChanged() {
        signIn()
        // signOut built the header for env-a, then env-a's base URL changed before the call went out.
        urls.setBaseUrl("https://$otherHost:${server.port}/")
        server.enqueue(MockResponse())
        callWithPreset()
        assertNull(server.takeRequest().getHeader("Authorization"))
    }

    @Test
    fun presetTokenOverHttpIsStripped() {
        val plain = MockWebServer()
        plain.start()
        try {
            val httpBase = plain.url("/").toString()
            // Even a session whose stored origin is this very http backend never sends its token in clear text.
            runBlocking {
                sessions.save(
                    SessionRecord("env-a", AuthRepository.originOf(httpBase)!!, TOKEN, now.plus(Duration.ofDays(30)), "F", "user")
                )
            }
            urls.setBaseUrl(httpBase)
            plain.enqueue(MockResponse())
            plain.enqueue(MockResponse())
            callWithPreset()
            assertNull(plain.takeRequest().getHeader("Authorization"))
            call() // and the interceptor attaches nothing either
            assertNull(plain.takeRequest().getHeader("Authorization"))
        } finally {
            plain.shutdown()
        }
    }

    @Test
    fun presetUnknownTokenIsStripped() {
        signIn()
        server.enqueue(MockResponse())
        callWithPreset(token = "not-a-stored-token")
        assertNull(server.takeRequest().getHeader("Authorization"))
    }

    @Test
    fun unauthorizedClearsTheTokenItSent() {
        signIn()
        server.enqueue(MockResponse().setResponseCode(401))
        assertEquals(401, call())
        assertNull(sessions.peek("env-a"))
        assertTrue(sessions.snapshot.value.isEmpty())
    }

    @Test
    fun staleUnauthorizedDoesNotClearNewerToken() {
        signIn(token = "old-token")
        // While the request with the old token is in flight, the user signs in again; the late 401 must not clear it.
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                signIn(token = "new-token")
                return MockResponse().setResponseCode(401)
            }
        }
        assertEquals(401, call())
        assertEquals("new-token", sessions.peek("env-a")?.token)
    }

    @Test
    fun unauthorizedWithoutTokenKeepsOtherSessions() {
        signIn(env = "env-b", token = "token-b")
        server.enqueue(MockResponse().setResponseCode(401))
        call()
        assertEquals("token-b", sessions.peek("env-b")?.token)
    }

    @Test
    fun authorizationHeaderIsRedactedInLogs() {
        signIn()
        server.enqueue(MockResponse().addHeader("Set-Cookie", "sid=cookie-secret"))
        call()
        assertEquals("Bearer $TOKEN", server.takeRequest().getHeader("Authorization"))
        val log = logLines.joinToString("\n")
        assertTrue("the header line is logged, redacted", log.contains("Authorization: "))
        assertFalse(log.contains(TOKEN))
        assertFalse(log.contains("cookie-secret"))
    }

    @Test
    fun unauthorizedTriggersCapabilitiesReload() = runTest {
        val api = mockk<MemeApiService>()
        val capabilities = CapabilitiesRepository(api, urls, sessions)
        onUnauthorized = capabilities::invalidate
        coEvery { api.getCapabilities() } throws IOException("offline")
        capabilities.capabilities.test {
            assertNull(awaitItem()) // the load failed: reads as no capabilities (NotRequired)
            coEvery { api.getCapabilities() } returns PROD
            server.enqueue(MockResponse().setResponseCode(401))
            call()
            assertEquals("prod", awaitItem()?.stage)
            cancelAndIgnoreRemainingEvents()
        }
    }

    @Test
    fun unauthorizedFromOtherBackendOrCapabilitiesDoesNotReload() {
        server.enqueue(MockResponse().setResponseCode(401))
        call("/api/diagnostics/capabilities") // would loop otherwise
        assertTrue(unauthorizedCalls.isEmpty())
        server.enqueue(MockResponse().setResponseCode(401))
        call()
        assertEquals(listOf(baseUrl), unauthorizedCalls.toList())
        // A late 401 from the previous backend (the user switched while it was in flight) reloads nothing.
        server.dispatcher = object : Dispatcher() {
            override fun dispatch(request: RecordedRequest): MockResponse {
                urls.setBaseUrl("https://$otherHost:${server.port}/")
                return MockResponse().setResponseCode(401)
            }
        }
        call()
        assertEquals(listOf(baseUrl), unauthorizedCalls.toList())
    }

    // ---- tagged sign-in requests (nonce, exchange): only to the expected https origin and environment ----

    private fun tagged(expected: ExpectedOrigin) = Request.Builder()
        .url("http://localhost/api/auth/token/google")
        .tag(ExpectedOrigin::class.java, expected)
        .build()

    @Test
    fun taggedRequestSentToItsExpectedOrigin() {
        server.enqueue(MockResponse())
        client.newCall(tagged(ExpectedOrigin("env-a", AuthRepository.originOf(baseUrl)!!))).execute().close()
        assertEquals(1, server.requestCount)
    }

    @Test
    fun taggedRequestRefusedWhenRewrittenToOtherOrigin() {
        val expected = ExpectedOrigin("env-a", AuthRepository.originOf(baseUrl)!!)
        urls.setBaseUrl("https://$otherHost:${server.port}/")
        val e = assertThrows(IOException::class.java) { client.newCall(tagged(expected)).execute() }
        assertFalse(e.message.orEmpty().contains(server.hostName))
        assertEquals(0, server.requestCount)
    }

    @Test
    fun taggedRequestRefusedAfterEnvironmentSwitch() {
        val expected = ExpectedOrigin("env-a", AuthRepository.originOf(baseUrl)!!)
        urls.setEnvironmentId("env-b")
        assertThrows(IOException::class.java) { client.newCall(tagged(expected)).execute() }
        assertEquals(0, server.requestCount)
    }

    @Test
    fun taggedRequestRefusedOverHttp() {
        val plain = MockWebServer()
        plain.start()
        try {
            val httpBase = plain.url("/").toString()
            urls.setBaseUrl(httpBase)
            // Even when the expected origin is that very http backend.
            val expected = ExpectedOrigin("env-a", AuthRepository.originOf(httpBase)!!)
            assertThrows(IOException::class.java) { client.newCall(tagged(expected)).execute() }
            assertEquals(0, plain.requestCount)
        } finally {
            plain.shutdown()
        }
    }

    private companion object {
        const val TOKEN = "tok-SECRETSECRETSECRETSECRETSECRETSECRET"
        val PROD = CapabilitiesResponse(
            "prod", "general",
            CapabilitiesFeatures(false, true, false, false, false, false, false, false, false, false, false),
            CapabilitiesAuth("web-client.apps.example", "closed"), "anonymous",
        )
    }
}
