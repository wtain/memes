package com.memebrowser.app.data.contributions

import android.util.Log
import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import com.jakewharton.retrofit2.converter.kotlinx.serialization.asConverterFactory
import com.memebrowser.app.data.api.UrlProvider
import com.memebrowser.app.data.auth.AuthInterceptor
import com.memebrowser.app.data.auth.AuthRepository
import com.memebrowser.app.data.auth.FailingDataStore
import com.memebrowser.app.data.auth.FakeTokenCipher
import com.memebrowser.app.data.auth.MutableClock
import com.memebrowser.app.data.auth.SessionRecord
import com.memebrowser.app.data.auth.SessionStore
import com.memebrowser.app.data.capabilities.CapabilitiesRepository
import com.memebrowser.app.di.NetworkModule
import io.mockk.every
import io.mockk.mockk
import io.mockk.mockkStatic
import io.mockk.unmockkStatic
import io.mockk.verify
import kotlinx.coroutines.test.runTest
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.SocketPolicy
import okhttp3.tls.HandshakeCertificates
import okhttp3.tls.HeldCertificate
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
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

/** The repository through the app's own interceptor chain (base-URL rewrite, then [AuthInterceptor]) over https. */
class ContributionsRepositoryTest {

    @get:Rule
    val tmp = TemporaryFolder()

    private val server = MockWebServer()
    private val clock = MutableClock(Instant.parse("2026-12-04T10:00:00Z"))
    private val urls = UrlProvider()
    private val capabilities = mockk<CapabilitiesRepository>(relaxed = true)
    private lateinit var sessions: SessionStore
    private lateinit var repo: ContributionsRepository
    private lateinit var baseUrl: String
    private var beforeRewrite: () -> Unit = {}
    private val logged = mutableListOf<String>()

    private val imageId = "11111111-2222-3333-4444-555555555555"
    private val contributionId = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    private val secretText = "SECRET-NOTE-TEXT-9f3a"
    private val secretComment = "SECRET-COMMENT-77c1"

    @Before
    fun setUp() {
        val cert = HeldCertificate.Builder().addSubjectAlternativeName("localhost").addSubjectAlternativeName("127.0.0.1").build()
        val serverCerts = HandshakeCertificates.Builder().heldCertificate(cert).build()
        val clientCerts = HandshakeCertificates.Builder().addTrustedCertificate(cert.certificate).build()
        server.useHttps(serverCerts.sslSocketFactory(), false)
        server.start()
        baseUrl = server.url("/").toString()
        sessions = SessionStore(
            FailingDataStore(PreferenceDataStoreFactory.create(produceFile = { File(tmp.root, "auth_sessions.preferences_pb") })),
            FakeTokenCipher(),
            clock,
        )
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
        repo = ContributionsRepository(retrofit.create(ContributionsApi::class.java), urls, capabilities)

        mockkStatic(Log::class)
        every { Log.v(any(), any()) } answers { logged += secondArg<String>(); 0 }
        every { Log.d(any(), any()) } answers { logged += secondArg<String>(); 0 }
        every { Log.i(any(), any()) } answers { logged += secondArg<String>(); 0 }
        every { Log.w(any(), any<String>()) } answers { logged += secondArg<String>(); 0 }
        every { Log.e(any(), any()) } answers { logged += secondArg<String>(); 0 }
        every { Log.e(any(), any(), any()) } answers { logged += secondArg<String>(); 0 }
        every { Log.w(any(), any<Throwable>()) } answers { logged += "throwable"; 0 }
        every { Log.w(any(), any<String>(), any()) } answers { logged += secondArg<String>(); 0 }
    }

    @After
    fun tearDown() {
        unmockkStatic(Log::class)
        server.shutdown()
    }

    private suspend fun signIn(token: String = "session-token-xyz") {
        sessions.save(
            SessionRecord(
                "env-prod", AuthRepository.originOf(baseUrl)!!, token,
                clock.now.plus(Duration.ofDays(30)), "Friend Person", "contributor",
            )
        )
    }

    private fun contributionJson(
        kind: String = "note",
        payload: String = """{"text":"$secretText"}""",
        decision: String = "null",
        status: String = "pending",
    ) = """{"id":"$contributionId","kind":"$kind","imageId":"$imageId","imageUrl":"/api/images/$imageId",
        "payload":$payload,"status":"$status","createdAt":"2026-12-04T09:00:00Z","statusChangedAt":"2026-12-04T09:00:00Z",
        "decision":$decision}"""

    private fun enqueue(code: Int, body: String = "", vararg headers: Pair<String, String>) {
        val response = MockResponse().setResponseCode(code).setBody(body)
        headers.forEach { (k, v) -> response.addHeader(k, v) }
        server.enqueue(response)
    }

    // ---- requests ----

    @Test
    fun suggestNotePostsTheBodyAndMapsTheRow() = runTest {
        signIn()
        enqueue(201, contributionJson())
        val outcome = repo.suggestNote(imageId, secretText)
        val request = server.takeRequest()
        assertEquals("POST", request.method)
        assertEquals("/api/contributions/notes", request.path)
        val body = request.body.readUtf8()
        assertTrue(body.contains("\"imageId\":\"$imageId\""))
        assertTrue(body.contains("\"text\":\"$secretText\""))
        assertEquals("Bearer session-token-xyz", request.getHeader("Authorization"))
        val view = (outcome as Outcome.Ok).value
        assertEquals(ContributionKind.NOTE, view.kind)
        assertEquals(secretText, view.payload["text"])
        assertNull(view.decision)
    }

    @Test
    fun suggestFlagPostsReasonCommentAndDuplicate() = runTest {
        enqueue(201, contributionJson("flag", """{"reason":"duplicate","duplicateOf":"$imageId"}"""))
        val outcome = repo.suggestFlag(imageId, "duplicate", secretComment, imageId)
        val request = server.takeRequest()
        assertEquals("/api/contributions/flags", request.path)
        val body = request.body.readUtf8()
        assertTrue(body.contains("\"reason\":\"duplicate\""))
        assertTrue(body.contains("\"comment\":\"$secretComment\""))
        assertTrue(body.contains("\"duplicateOf\":\"$imageId\""))
        assertEquals(ContributionKind.FLAG, (outcome as Outcome.Ok).value.kind)
    }

    @Test
    fun suggestFlagOmitsABlankCommentAndDuplicate() = runTest {
        enqueue(201, contributionJson("flag", """{"reason":"offensive"}"""))
        repo.suggestFlag(imageId, "offensive", "  ", "")
        val body = server.takeRequest().body.readUtf8()
        assertFalse(body.contains("comment"))
        assertFalse(body.contains("duplicateOf"))
    }

    @Test
    fun withdrawPostsToTheIdPath() = runTest {
        enqueue(200, contributionJson(status = "withdrawn"))
        val outcome = repo.withdraw(contributionId)
        val request = server.takeRequest()
        assertEquals("POST", request.method)
        assertEquals("/api/contributions/$contributionId/withdraw", request.path)
        assertEquals("withdrawn", (outcome as Outcome.Ok).value.status)
    }

    @Test
    fun mineSendsKindCursorAndLimitAndMapsThePage() = runTest {
        enqueue(
            200,
            """{"items":[${contributionJson()},${contributionJson(kind = "mystery")}],"nextCursor":"cur-2"}""",
        )
        val outcome = repo.mine(ContributionKind.NOTE, "cur-1", 20)
        val request = server.takeRequest()
        assertEquals("GET", request.method)
        assertEquals("/api/contributions/mine?kind=note&cursor=cur-1&limit=20", request.path)
        val page = (outcome as Outcome.Ok).value
        assertEquals(1, page.items.size) // the unknown kind is dropped
        assertEquals("cur-2", page.nextCursor)
    }

    @Test
    fun mineWithoutKindOrCursorSendsOnlyTheLimit() = runTest {
        enqueue(200, """{"items":[],"nextCursor":null}""")
        repo.mine(null)
        assertEquals("/api/contributions/mine?limit=50", server.takeRequest().path)
    }

    @Test
    fun contextMapsNoteAndPendingRowsWithTheirDecision() = runTest {
        val decision = """{"result":"accepted","comment":"$secretComment","decidedAt":"2026-12-05T10:00:00Z"}"""
        enqueue(
            200,
            """{"note":"live note","pendingNote":${contributionJson(decision = decision)},"pendingFlag":null}""",
        )
        val outcome = repo.context(imageId)
        assertEquals("/api/contributions/context/$imageId", server.takeRequest().path)
        val ctx = (outcome as Outcome.Ok).value
        assertEquals("live note", ctx.note)
        assertNull(ctx.pendingFlag)
        val d = ctx.pendingNote!!.decision!!
        assertEquals(DecisionResult.ACCEPTED, d.result)
        assertEquals(secretComment, d.comment)
        assertTrue(ctx.pendingNote!!.isDecided)
    }

    // ---- errors ----

    @Test
    fun everyServerCodeMapsToItsRefusal() = runTest {
        val cases = listOf(
            409 to "no_change", 409 to "not_pending", 409 to "conflict", 409 to "already_decided",
            409 to "not_withdrawable", 409 to "contributions_are_made_on_prod",
            422 to "bad_reason", 422 to "bad_duplicate", 422 to "comment_required", 422 to "bad_text",
            422 to "too_long", 422 to "bad_cursor", 404 to "not_found", 429 to "daily_cap",
        )
        for ((status, code) in cases) {
            enqueue(status, """{"detail":"$code"}""")
            assertEquals("$status $code", Outcome.Refused(code), repo.suggestNote(imageId, secretText))
            server.takeRequest()
        }
        verify(exactly = 0) { capabilities.refresh(any()) }
    }

    @Test
    fun a401IsSignedOutAndTheInterceptorClearedTheToken() = runTest {
        signIn()
        enqueue(401, """{"detail":"Not authenticated"}""")
        assertEquals(Outcome.SignedOut, repo.suggestNote(imageId, secretText))
        assertNull(sessions.current("env-prod"))
    }

    @Test
    fun a404NotFoundIsARefusalAndKeepsTheActions() = runTest {
        enqueue(404, """{"detail":"not_found"}""")
        assertEquals(Outcome.Refused("not_found"), repo.context(imageId))
        verify(exactly = 0) { capabilities.refresh(any()) }
    }

    @Test
    fun anyOther404IsNotAllowedAndReloadsTheCapabilities() = runTest {
        enqueue(404, """{"detail":"Not Found"}""")
        assertEquals(Outcome.NotAllowed, repo.suggestNote(imageId, secretText))
        enqueue(404, "<html>nope</html>")
        assertEquals(Outcome.NotAllowed, repo.mine(null))
        verify(exactly = 2) { capabilities.refresh(baseUrl) }
    }

    @Test
    fun aValidationListOrFreeTextIsTheGenericRefusal() = runTest {
        enqueue(422, """{"detail":[{"loc":["body","imageId"],"msg":"$secretText","type":"x"}]}""")
        assertEquals(Outcome.Refused(Outcome.GENERIC), repo.suggestNote(imageId, secretText))
        enqueue(400, """{"detail":"Some free text from a proxy!"}""")
        assertEquals(Outcome.Refused(Outcome.GENERIC), repo.suggestNote(imageId, secretText))
        enqueue(422, "not json")
        assertEquals(Outcome.Refused(Outcome.GENERIC), repo.suggestNote(imageId, secretText))
        enqueue(413)
        assertEquals(Outcome.Refused(Outcome.GENERIC), repo.suggestNote(imageId, secretText))
    }

    @Test
    fun theRateLimit429CarriesRetryAfter() = runTest {
        enqueue(429, """{"detail":"Too many requests"}""", "Retry-After" to "17")
        assertEquals(Outcome.Refused(Outcome.RATE_LIMITED, 17), repo.suggestNote(imageId, secretText))
        enqueue(429, "", "Retry-After" to "soon")
        assertEquals(Outcome.Refused(Outcome.RATE_LIMITED, null), repo.suggestNote(imageId, secretText))
    }

    @Test
    fun serverErrorsAndDroppedConnectionsAreNetworkErrors() = runTest {
        enqueue(500, """{"detail":"boom"}""")
        assertEquals(Outcome.NetworkError, repo.suggestNote(imageId, secretText))
        enqueue(503)
        assertEquals(Outcome.NetworkError, repo.withdraw(contributionId))
        server.enqueue(MockResponse().setSocketPolicy(SocketPolicy.DISCONNECT_AT_START))
        assertEquals(Outcome.NetworkError, repo.mine(null))
    }

    @Test
    fun anUnreadableSuccessBodyIsANetworkError() = runTest {
        enqueue(201, """{"id":"x"}""")
        assertEquals(Outcome.NetworkError, repo.suggestNote(imageId, secretText))
    }

    @Test
    fun aPostIsNotSentWhenTheEnvironmentChangedOrIsNotHttps() = runTest {
        beforeRewrite = { urls.setEnvironmentId("env-other") }
        enqueue(201, contributionJson())
        assertEquals(Outcome.NetworkError, repo.suggestNote(imageId, secretText))
        assertEquals(0, server.requestCount)
        beforeRewrite = {}
        urls.setEnvironmentId("env-prod")
        urls.setBaseUrl("http://${server.hostName}:${server.port}/")
        assertEquals(Outcome.NetworkError, repo.suggestNote(imageId, secretText))
        assertEquals(0, server.requestCount)
    }

    // ---- privacy ----

    @Test
    fun noLogLineAndNoStringHoldsTheTextTheCommentOrIds() = runTest {
        signIn()
        val decision = """{"result":"rejected","comment":"$secretComment","decidedAt":"2026-12-05T10:00:00Z"}"""
        val outcomes = mutableListOf<Any>()
        enqueue(201, contributionJson(decision = decision))
        outcomes += repo.suggestNote(imageId, secretText)
        enqueue(422, """{"detail":"bad_text"}""")
        outcomes += repo.suggestNote(imageId, secretText)
        enqueue(404, """{"detail":"Not Found"}""")
        outcomes += repo.suggestFlag(imageId, "other", secretComment, null)
        enqueue(500)
        outcomes += repo.withdraw(contributionId)
        enqueue(200, """{"items":[${contributionJson(decision = decision)}],"nextCursor":"c"}""")
        outcomes += repo.mine(null)
        enqueue(200, """{"note":"$secretText","pendingNote":${contributionJson(decision = decision)},"pendingFlag":null}""")
        outcomes += repo.context(imageId)
        enqueue(401)
        outcomes += repo.suggestNote(imageId, secretText)

        val forbidden = listOf(secretText, secretComment, imageId, contributionId, "session-token-xyz")
        val text = (logged + outcomes.map { it.toString() }).joinToString("\n")
        forbidden.forEach { assertFalse("leaked $it", text.contains(it)) }
        val ok = (outcomes[0] as Outcome.Ok<ContributionView>).value
        assertFalse(ok.toString().contains(secretText))
        assertFalse(ok.decision.toString().contains(secretComment))
        assertTrue("no Log call at all", logged.isEmpty())
    }

    @Test
    fun theContributionsSourcesNeverCallLog() {
        val dir = File("src/main/java/com/memebrowser/app/data/contributions")
        val files = dir.listFiles { f -> f.extension == "kt" }.orEmpty()
        assertTrue("sources found from ${File(".").absolutePath}", files.isNotEmpty())
        files.forEach { assertFalse("${it.name} uses Log", Regex("""\bLog\.|android\.util\.Log|Timber""").containsMatchIn(it.readText())) }
    }

    // ---- pure decoding ----

    @Test
    fun anUnknownDecisionResultReadsAsNoDecisionAndOddPayloadValuesAreDropped() {
        val dto = com.memebrowser.app.data.model.Contribution(
            id = contributionId, kind = "upload", imageId = null, imageUrl = null,
            payload = NetworkModule.json.parseToJsonElement("""{"fileName":"a.jpg","size":"1234","n":5,"o":{},"z":null}""")
                as kotlinx.serialization.json.JsonObject,
            status = "pending", createdAt = "t", statusChangedAt = "t",
            decision = NetworkModule.json.parseToJsonElement("""{"result":"maybe","comment":null,"decidedAt":"t"}""")
                as kotlinx.serialization.json.JsonObject,
        )
        val view = ContributionMapper.view(dto)!!
        assertEquals(mapOf("fileName" to "a.jpg", "size" to "1234"), view.payload)
        // A5: any decision object settles the row, an unknown result is UNKNOWN, not "no decision".
        assertEquals(DecisionResult.UNKNOWN, view.decision!!.result)
        assertTrue(view.isDecided)
    }

    @Test
    fun aRowWithoutAPictureLinkHasNoPicture() {
        fun view(imageUrl: String?) = ContributionMapper.view(
            com.memebrowser.app.data.model.Contribution(
                id = contributionId, kind = "note", imageId = contributionId, imageUrl = imageUrl,
                payload = json("{}") as kotlinx.serialization.json.JsonObject,
                status = "pending", createdAt = "t", statusChangedAt = "t", decision = null,
            ),
        )!!
        assertTrue(view("/api/images/$contributionId").hasPicture)
        assertFalse(view(null).hasPicture)
    }

    private fun json(text: String) = NetworkModule.json.parseToJsonElement(text)

    @Test
    fun anyDecisionObjectIsDecidedAndAnythingElseIsNot() {
        assertEquals(DecisionResult.ACCEPTED, ContributionMapper.decision(json("""{"result":"accepted","comment":null,"decidedAt":"t"}"""))!!.result)
        assertEquals(DecisionResult.UNKNOWN, ContributionMapper.decision(json("""{"result":"withdrawn","comment":"c","decidedAt":"t"}"""))!!.result)
        assertEquals(DecisionResult.UNKNOWN, ContributionMapper.decision(json("""{"comment":"c"}"""))!!.result)
        assertEquals(DecisionResult.UNKNOWN, ContributionMapper.decision(json("""{}"""))!!.result)
        assertEquals(DecisionResult.UNKNOWN, ContributionMapper.decision(json("""{"result":5}"""))!!.result)
        assertNull(ContributionMapper.decision(null))
        assertNull(ContributionMapper.decision(json("null")))
        assertNull(ContributionMapper.decision(json("[]")))
        assertNull(ContributionMapper.decision(json("\"accepted\"")))
        assertNull(ContributionMapper.decision(json("7")))
    }

    @Test
    fun untrustedTextIsCutToItsBounds() {
        val long = "x".repeat(5000)
        val payload = ContributionMapper.payload(
            json("""{"text":"$long","comment":"$long","fileName":"$long","sha256":"$long","size":"123456789012","other":"$long"}""")
                as kotlinx.serialization.json.JsonObject
        )
        assertEquals(1000, payload["text"]!!.length)
        assertEquals(300, payload["comment"]!!.length)
        assertEquals(120, payload["fileName"]!!.length)
        assertEquals(64, payload["sha256"]!!.length)
        assertEquals(8, payload["size"]!!.length)
        assertEquals(300, payload["other"]!!.length)
        val d = ContributionMapper.decision(json("""{"result":"rejected","comment":"$long","decidedAt":"$long"}"""))!!
        assertEquals(300, d.comment!!.length)
        assertEquals(40, d.decidedAt!!.length)
    }

    @Test
    fun unknownServerCodesBecomeGeneric() = runTest {
        for (code in listOf("oops", "forbidden", "Not_Found", "")) {
            enqueue(409, """{"detail":"$code"}""")
            assertEquals(code, Outcome.Refused(Outcome.GENERIC), repo.suggestNote(imageId, secretText))
        }
        enqueue(404, """{"detail":"oops"}""")
        assertEquals(Outcome.NotAllowed, repo.suggestNote(imageId, secretText))
    }

    @Test
    fun errorDetailThatIsNotAStringIsGenericAndAnOversizedBodyIsBounded() = runTest {
        for (detail in listOf("5", """{"a":1}""", "[\"no_change\"]", "null", "true")) {
            enqueue(409, """{"detail":$detail}""")
            assertEquals(detail, Outcome.Refused(Outcome.GENERIC), repo.suggestNote(imageId, secretText))
        }
        // 1 MB of padding after the code: the first 8 KiB are unparseable JSON -> generic, and nothing crashes.
        enqueue(409, """{"detail":"no_change","pad":"${"y".repeat(1_000_000)}"}""")
        assertEquals(Outcome.Refused(Outcome.GENERIC), repo.suggestNote(imageId, secretText))
        // A code inside the first 8 KiB of a short body still reads.
        enqueue(409, """{"detail":"no_change"}""")
        assertEquals(Outcome.Refused("no_change"), repo.suggestNote(imageId, secretText))
    }

    @Test
    fun parseMemeIdMoreHostileInputs() {
        assertNull(parseMemeId(uuid.replace('0', '٠'))) // Arabic-Indic digits
        assertNull(parseMemeId("‏$uuid‏")) // RTL marks are not whitespace
        assertNull(parseMemeId("0b1c2d3e-4f50-6172-8394-a5b6c7d8e9f0".replaceRange(8, 9, " -")))
        assertNull(parseMemeId("0b1c2d3e -4f50-6172-8394-a5b6c7d8e9f0"))
        assertEquals(uuid, parseMemeId(uuid.uppercase()))
        // Several /memes/ segments: the first one decides.
        assertNull(parseMemeId("https://x/memes/abc/memes/$uuid"))
        assertEquals(uuid, parseMemeId("https://x/memes/$uuid/memes/abc"))
        // userinfo: the host part cannot smuggle an id
        assertNull(parseMemeId("https://$uuid@evil.example/"))
        assertEquals(uuid, parseMemeId("https://user:pw@x.example/memes/$uuid"))
        // a fragment before the path ends the address: no /memes/ segment follows the '#'
        assertNull(parseMemeId("https://x/#/memes/abc"))
        assertEquals(uuid, parseMemeId("https://x/#/memes/$uuid"))
    }

    // ---- duplicate id parser (D15) ----

    private val uuid = "0b1c2d3e-4f50-6172-8394-a5b6c7d8e9f0"

    @Test
    fun parseMemeIdAcceptsABareIdAndAPageAddress() {
        assertEquals(uuid, parseMemeId(uuid))
        assertEquals(uuid, parseMemeId("  ${uuid.uppercase()}\n"))
        assertEquals(uuid, parseMemeId("https://memes.example/memes/$uuid"))
        assertEquals(uuid, parseMemeId("https://memes.example/MEMES/$uuid?x=1#top"))
        assertEquals(uuid, parseMemeId("/memes/$uuid/similar"))
        assertEquals(uuid, parseMemeId("see /memes/$uuid please"))
    }

    @Test
    fun parseMemeIdRefusesHostileInput() {
        listOf(
            "", "   ", "not an id", "${uuid}0", "${uuid}x", "x$uuid", "${uuid.dropLast(1)}",
            "$uuid\n$uuid", "$uuid extra", "https://memes.example/other/$uuid",
            "https://memes.example/memes/", "https://memes.example/memes/${uuid}0",
            "https://memes.example/memes/$uuid".replace("/memes/", "/memesx/"),
            "0b1c2d3e4f5061728394a5b6c7d8e9f0", "${uuid.replace('0', 'g')}", "../$uuid/../",
            "javascript:alert(1)//$uuid", "$uuid;drop", "'$uuid'",
        ).forEach { assertNull("accepted [$it]", parseMemeId(it)) }
        // A query or fragment ends the segment, so a bad id behind /memes/ is refused even if a good id follows it.
        assertNull(parseMemeId("https://x/memes/abc?$uuid"))
        assertNull(parseMemeId("https://x/memes/#$uuid"))
    }
}
