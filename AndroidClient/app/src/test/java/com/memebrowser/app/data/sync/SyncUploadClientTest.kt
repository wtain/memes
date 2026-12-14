package com.memebrowser.app.data.sync

import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import com.memebrowser.app.data.auth.AuthRepository
import com.memebrowser.app.data.auth.FakeTokenCipher
import com.memebrowser.app.data.auth.MutableClock
import com.memebrowser.app.data.auth.SessionRecord
import com.memebrowser.app.data.auth.SessionStore
import com.memebrowser.app.data.repository.RetrofitBatchUploader
import com.memebrowser.app.data.repository.RouteResolution
import com.memebrowser.app.data.repository.UploadAttempt
import com.memebrowser.app.data.repository.UploadFile
import com.memebrowser.app.data.repository.UploadRoute
import com.memebrowser.app.di.SyncModule
import kotlinx.coroutines.runBlocking
import okhttp3.OkHttpClient
import okhttp3.logging.HttpLoggingInterceptor
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.ByteArrayInputStream
import java.io.File
import java.time.Duration
import java.time.Instant
import java.util.Collections
import java.util.concurrent.TimeUnit

/**
 * The real upload client of one synced environment over TLS (plan D5, D6): the route check, the two upload paths, the
 * bearer of THAT environment only to its own https origin, a 401 clearing the token that was sent, and the prod route's
 * `detail` being a code only when it is the JSON `detail` string.
 */
class SyncUploadClientTest {

    @get:Rule
    val tmp = TemporaryFolder()

    private val now = Instant.parse("2026-12-08T10:00:00Z")
    private val clock = MutableClock(now)
    private val server = MockWebServer()
    private val logLines: MutableList<String> = Collections.synchronizedList(mutableListOf())
    private lateinit var base: OkHttpClient
    private lateinit var sessions: SessionStore
    private lateinit var baseUrl: String
    private lateinit var certificate: java.security.cert.X509Certificate

    private val files = listOf(UploadFile(TREE, "d1", "holiday-secret.jpg", "image/jpeg"), UploadFile(TREE, "d2", "b.png", "image/png"))

    @Before
    fun setUp() {
        val cert = HeldCertificate.Builder().addSubjectAlternativeName("localhost").addSubjectAlternativeName("127.0.0.1").build()
        certificate = cert.certificate
        val serverCerts = HandshakeCertificates.Builder().heldCertificate(cert).build()
        val clientCerts = HandshakeCertificates.Builder().addTrustedCertificate(cert.certificate).build()
        server.useHttps(serverCerts.sslSocketFactory(), false)
        server.start()
        baseUrl = server.url("/").toString()
        base = OkHttpClient.Builder().sslSocketFactory(clientCerts.sslSocketFactory(), clientCerts.trustManager).build()
        sessions = SessionStore(
            PreferenceDataStoreFactory.create(produceFile = { File(tmp.root, "auth_sessions.preferences_pb") }),
            FakeTokenCipher(),
            clock,
        )
    }

    @After
    fun tearDown() = server.shutdown()

    private fun signIn(env: String = "env-a", token: String = TOKEN, origin: String = AuthRepository.originOf(baseUrl)!!) = runBlocking {
        sessions.save(SessionRecord(env, origin, token, now.plus(Duration.ofDays(30)), "Friend", "contributor"))
    }

    /** The uploader of the app's SyncModule wiring for [env] at [url] (the selected environment plays no part). */
    private fun uploaderFor(env: String = "env-a", url: String = baseUrl): RetrofitBatchUploader {
        val logging = SyncModule.uploadLoggingInterceptor(debug = true) { logLines += it }
        val client = SyncModule.uploadClient(base, env, sessions, clock, logging)
        val api = SyncModule.uploadService(url, client)
        return RetrofitBatchUploader({ _, id -> ByteArrayInputStream("data-$id".toByteArray()) }, clock::millis) { api }
    }

    private fun caps(stage: String, uploads: Boolean, role: String?) = MockResponse().setBody(
        """{"stage":"$stage","environment":"general","features":{"memeFromText":true,"concepts":false,"trends":false,
        |"comics":false,"ratings":false,"statistics":false,"uploads":$uploads,"history":false,"admin":false,"contribute":$uploads}
        |${role?.let { ""","role":"$it"""" } ?: ""}}""".trimMargin()
    )

    private val okUpload = MockResponse().setBody(
        """{"uploaded":[{"original_filename":"a","saved_as":"a","size_bytes":1,"content_type":"image/jpeg","status":"accepted","index":0,
        |"contribution_id":"c1"},{"original_filename":"b","saved_as":"b","size_bytes":1,"content_type":"image/png","status":"duplicate",
        |"index":1}],"failed":[],"total_accepted":2,"total_failed":0}""".trimMargin()
    )

    // ---- route choice -------------------------------------------------------------------------------------

    @Test
    fun devCapabilities_chooseTheDevRoute_andPostToApiUploads() = runBlocking {
        server.enqueue(caps("dev", uploads = true, role = "admin"))
        server.enqueue(okUpload)
        val u = uploaderFor()
        assertEquals(RouteResolution.Route(UploadRoute.DEV), u.route("env-a"))
        assertEquals("/api/diagnostics/capabilities", server.takeRequest().path)
        assertTrue(u.upload("env-a", files, UploadRoute.DEV) is UploadAttempt.Response)
        val post = server.takeRequest()
        assertEquals("POST", post.method)
        assertEquals("/api/uploads", post.path)
    }

    @Test
    fun prodContributor_choosesTheContributionsRoute_withTheSyncedEnvironmentsBearer() = runBlocking {
        signIn()
        server.enqueue(caps("prod", uploads = true, role = "contributor"))
        server.enqueue(okUpload)
        val u = uploaderFor()
        assertEquals(RouteResolution.Route(UploadRoute.PROD), u.route("env-a"))
        assertEquals("Bearer $TOKEN", server.takeRequest().getHeader("Authorization"))
        val attempt = u.upload("env-a", files, UploadRoute.PROD) as UploadAttempt.Response
        assertEquals(listOf(0, 1), attempt.body.uploaded.map { it.index })
        val post = server.takeRequest()
        assertEquals("/api/contributions/uploads", post.path)
        assertEquals("Bearer $TOKEN", post.getHeader("Authorization"))
        assertTrue(post.getHeader("Content-Type")!!.startsWith("multipart/form-data"))
        assertTrue(post.body.readUtf8().contains("name=\"files\"; filename=\"holiday-secret.jpg\""))
    }

    @Test
    fun prodUser_isNotAllowed_andAnonymousIsSignedOut() = runBlocking {
        val u = uploaderFor()
        server.enqueue(caps("prod", uploads = false, role = "user"))
        assertEquals(RouteResolution.NotAllowed(anonymous = false), u.route("env-a"))
        server.enqueue(caps("prod", uploads = false, role = "anonymous"))
        assertEquals(RouteResolution.NotAllowed(anonymous = true), u.route("env-a"))
        server.enqueue(caps("prod", uploads = false, role = null))
        assertEquals(RouteResolution.NotAllowed(anonymous = false), u.route("env-a"))
    }

    @Test
    fun capabilities404_isAnOldBackend_onTheDevRoute_otherFailuresAreUnavailable() = runBlocking {
        val u = uploaderFor()
        server.enqueue(MockResponse().setResponseCode(404))
        assertEquals(RouteResolution.Route(UploadRoute.DEV), u.route("env-a"))
        server.enqueue(MockResponse().setResponseCode(502))
        assertTrue(u.route("env-a") is RouteResolution.Unavailable)
        server.enqueue(MockResponse().setBody("not json"))
        assertTrue(u.route("env-a") is RouteResolution.Unavailable)
        server.enqueue(caps("staging", uploads = true, role = "admin"))
        assertTrue(u.route("env-a") is RouteResolution.Unexpected) // never guess a route
    }

    @Test
    fun noAnswerAtAll_isUnavailable() = runBlocking {
        server.enqueue(MockResponse().setHeadersDelay(5, TimeUnit.SECONDS))
        val shortBase = base.newBuilder().readTimeout(200, TimeUnit.MILLISECONDS).build()
        val api = SyncModule.uploadService(baseUrl, SyncModule.uploadClient(shortBase, "env-a", sessions, clock))
        val u = RetrofitBatchUploader({ _, _ -> ByteArrayInputStream(ByteArray(1)) }) { api }
        assertTrue(u.route("env-a") is RouteResolution.Unavailable)
    }

    @Test
    fun capabilities401_clearsTheSentTokenAndIsSignedOut() = runBlocking {
        signIn()
        server.enqueue(MockResponse().setResponseCode(401).setBody("""{"detail":"Not authenticated"}"""))
        assertEquals(RouteResolution.NotAllowed(anonymous = true), uploaderFor().route("env-a"))
        assertNull(sessions.peek("env-a"))
    }

    // ---- bearer rule --------------------------------------------------------------------------------------

    @Test
    fun anotherEnvironmentsSessionIsNeverUsed() = runBlocking {
        signIn(env = "env-b") // e.g. the SELECTED environment, same server: not the synced one
        server.enqueue(caps("prod", uploads = false, role = "anonymous"))
        server.enqueue(MockResponse().setResponseCode(401))
        val u = uploaderFor(env = "env-a")
        u.route("env-a")
        assertNull(server.takeRequest().getHeader("Authorization"))
        u.upload("env-a", files, UploadRoute.PROD)
        assertNull(server.takeRequest().getHeader("Authorization"))
        assertNotNull(sessions.peek("env-b")) // a 401 without a token sent clears nothing
    }

    @Test
    fun theTokenGoesOnlyToItsOwnHttpsOrigin() = runBlocking {
        val otherHost = if (server.hostName == "localhost") "127.0.0.1" else "localhost"
        signIn(origin = "https://$otherHost:${server.port}")
        server.enqueue(caps("prod", uploads = false, role = "anonymous"))
        uploaderFor().route("env-a")
        assertNull(server.takeRequest().getHeader("Authorization"))

        // Plain http, even with a session whose origin names that very server.
        val plain = MockWebServer().also { it.start() }
        try {
            val plainUrl = plain.url("/").toString()
            runBlocking { sessions.save(SessionRecord("env-c", AuthRepository.originOf(plainUrl)!!, TOKEN, now.plus(Duration.ofDays(1)), "F", "contributor")) }
            plain.enqueue(caps("prod", uploads = false, role = "anonymous"))
            uploaderFor(env = "env-c", url = plainUrl).route("env-c")
            assertNull(plain.takeRequest().getHeader("Authorization"))
        } finally {
            plain.shutdown()
        }
    }

    @Test
    fun anExpiredSessionSendsNothing() = runBlocking {
        signIn()
        clock.now = now.plus(Duration.ofDays(31))
        server.enqueue(caps("prod", uploads = false, role = "anonymous"))
        uploaderFor().route("env-a")
        assertNull(server.takeRequest().getHeader("Authorization"))
    }

    @Test
    fun a401OnTheUploadClearsTheSentToken() = runBlocking {
        signIn()
        signIn(env = "env-b", token = "other-token")
        server.enqueue(MockResponse().setResponseCode(401).setBody("""{"detail":"Not authenticated"}"""))
        val attempt = uploaderFor().upload("env-a", files, UploadRoute.PROD)
        assertEquals(UploadAttempt.HttpError(401, "Not authenticated", null), attempt)
        assertNull(sessions.peek("env-a"))
        assertEquals("other-token", sessions.peek("env-b")?.token) // only the synced environment's session
    }

    // ---- prod error codes ---------------------------------------------------------------------------------

    @Test
    fun onTheProdRouteADetailIsOnlyTheJsonDetailString() = runBlocking {
        val u = uploaderFor()
        server.enqueue(MockResponse().setResponseCode(429).setHeader("Retry-After", "7").setBody("""{"detail":"daily_cap"}"""))
        assertEquals(UploadAttempt.HttpError(429, "daily_cap", 7L), u.upload("env-a", files, UploadRoute.PROD))
        server.enqueue(MockResponse().setResponseCode(429).setBody("daily_cap"))
        assertEquals(UploadAttempt.HttpError(429, null, null), u.upload("env-a", files, UploadRoute.PROD))
        server.enqueue(MockResponse().setResponseCode(413).setBody("<html>Request Entity Too Large</html>"))
        assertEquals(UploadAttempt.HttpError(413, null, null), u.upload("env-a", files, UploadRoute.PROD))
        server.enqueue(MockResponse().setResponseCode(422).setBody("""{"detail":[{"loc":["body","files"],"msg":"x"}]}"""))
        assertEquals(UploadAttempt.HttpError(422, null, null), u.upload("env-a", files, UploadRoute.PROD))
        server.enqueue(MockResponse().setResponseCode(503).setBody("""{"detail":"inbox_unavailable"}"""))
        assertEquals(UploadAttempt.HttpError(503, "inbox_unavailable", null), u.upload("env-a", files, UploadRoute.PROD))
        // The dev route keeps its raw-text fallback.
        server.enqueue(MockResponse().setResponseCode(507).setBody("not json"))
        assertEquals(UploadAttempt.HttpError(507, "not json", null), u.upload("env-a", files, UploadRoute.DEV))
    }

    // ---- redirects are never followed (like AuthModule's auth client, P11) ----------------------------------

    /** The client of the app's wiring for [env], built from the module's own base builder (so its redirect policy counts). */
    private fun appUploaderFor(env: String = "env-a"): RetrofitBatchUploader {
        val clientCerts = HandshakeCertificates.Builder().addTrustedCertificate(certificate).build()
        val appBase = SyncModule.uploadBaseClient()
            .sslSocketFactory(clientCerts.sslSocketFactory(), clientCerts.trustManager)
            .build()
        val api = SyncModule.uploadService(baseUrl, SyncModule.uploadClient(appBase, env, sessions, clock))
        return RetrofitBatchUploader({ _, id -> ByteArrayInputStream("data-$id".toByteArray()) }, clock::millis) { api }
    }

    @Test
    fun aRedirectOnTheProdUploadIsARequestLevelAnswer_notFollowed() = runBlocking {
        signIn()
        server.enqueue(MockResponse().setResponseCode(307).setHeader("Location", "/api/uploads"))
        server.enqueue(okUpload)
        val attempt = appUploaderFor().upload("env-a", files, UploadRoute.PROD)
        assertEquals(UploadAttempt.HttpError(307, null, null), attempt)
        assertEquals(1, server.requestCount)
    }

    @Test
    fun aRedirectOnTheCapabilitiesGetIsUnavailable() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(302).setHeader("Location", "/elsewhere"))
        server.enqueue(caps("prod", uploads = true, role = "contributor"))
        assertTrue(appUploaderFor().route("env-a") is RouteResolution.Unavailable)
        assertEquals(1, server.requestCount)
    }

    // ---- privacy ------------------------------------------------------------------------------------------

    @Test
    fun theUploadLogHasNoTokenAndNoFileName() = runBlocking {
        signIn()
        server.enqueue(caps("prod", uploads = true, role = "contributor"))
        server.enqueue(okUpload)
        val u = uploaderFor()
        u.route("env-a")
        u.upload("env-a", files, UploadRoute.PROD)
        assertTrue(logLines.isNotEmpty())
        val all = logLines.joinToString("\n")
        assertFalse(all, all.contains(TOKEN))
        assertFalse(all, all.contains("Authorization"))
        assertFalse(all, all.contains("holiday-secret"))
    }

    @Test
    fun noLogLineCarriesTheTokenOrAFileName() = runBlocking {
        val lines = Collections.synchronizedList(mutableListOf<String>())
        io.mockk.mockkStatic(android.util.Log::class)
        io.mockk.every { android.util.Log.v(any(), any<String>()) } answers { lines += secondArg<String>(); 0 }
        io.mockk.every { android.util.Log.d(any(), any<String>()) } answers { lines += secondArg<String>(); 0 }
        io.mockk.every { android.util.Log.i(any(), any<String>()) } answers { lines += secondArg<String>(); 0 }
        io.mockk.every { android.util.Log.w(any(), any<String>()) } answers { lines += secondArg<String>(); 0 }
        io.mockk.every { android.util.Log.e(any(), any<String>()) } answers { lines += secondArg<String>(); 0 }
        io.mockk.every { android.util.Log.e(any(), any<String>(), any()) } answers { lines += secondArg<String>(); 0 }
        try {
            signIn()
            server.enqueue(caps("prod", uploads = true, role = "contributor"))
            server.enqueue(MockResponse().setResponseCode(500).setBody("""{"detail":"inbox_write_failed"}"""))
            server.enqueue(MockResponse().setResponseCode(401))
            val u = uploaderFor()
            u.route("env-a")
            u.upload("env-a", files, UploadRoute.PROD)
            u.upload("env-a", files, UploadRoute.PROD)
            val all = lines.joinToString("\n")
            assertFalse(all, all.contains(TOKEN))
            assertFalse(all, all.contains("holiday-secret"))
        } finally {
            io.mockk.unmockkStatic(android.util.Log::class)
        }
    }

    @Test
    fun releaseBuildsLogNothing() {
        assertEquals(HttpLoggingInterceptor.Level.NONE, SyncModule.uploadLoggingInterceptor(debug = false).level)
    }

    private companion object {
        const val TOKEN = "secret-token-abc"
    }
}
