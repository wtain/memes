package com.memebrowser.app.data.capabilities

import app.cash.turbine.test
import com.memebrowser.app.data.api.MemeApiService
import com.memebrowser.app.data.api.UrlProvider
import com.memebrowser.app.data.model.CapabilitiesFeatures
import com.memebrowser.app.data.model.CapabilitiesAuth
import com.memebrowser.app.data.model.CapabilitiesResponse
import io.mockk.coEvery
import io.mockk.coVerify
import io.mockk.mockk
import kotlinx.coroutines.test.runTest
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.ResponseBody.Companion.toResponseBody
import com.memebrowser.app.di.NetworkModule
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import kotlinx.serialization.decodeFromString
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import com.memebrowser.app.data.auth.FakeTokenCipher
import com.memebrowser.app.data.auth.MutableClock
import com.memebrowser.app.data.auth.SessionRecord
import com.memebrowser.app.data.auth.SessionStore
import java.io.File
import java.time.Duration
import java.time.Instant
import retrofit2.HttpException
import retrofit2.Response
import java.io.IOException

class CapabilitiesRepositoryTest {

    private val prod = CapabilitiesResponse(
        "prod", "general",
        CapabilitiesFeatures(false, true, false, false, false, false, false, false, false, false, false),
        CapabilitiesAuth("web-client.apps.example", "closed"), "anonymous"
    )
    @get:Rule
    val tmp = TemporaryFolder()

    private val api = mockk<MemeApiService>()
    private val urls = UrlProvider().apply { setBaseUrl("https://prod.example/") }
    private val clock = MutableClock(Instant.parse("2026-12-07T10:00:00Z"))
    private val dataStore by lazy {
        PreferenceDataStoreFactory.create(produceFile = { File(tmp.root, "auth_sessions.preferences_pb") })
    }
    private val sessions by lazy { SessionStore(dataStore, FakeTokenCipher(), clock) }
    private val repo by lazy { CapabilitiesRepository(api, urls, sessions) }

    private fun notFound() = HttpException(
        Response.error<CapabilitiesResponse>(404, "{}".toResponseBody("application/json".toMediaType()))
    )

    @Test
    fun `emits show-all first then the loaded visibility`() = runTest {
        coEvery { api.getCapabilities() } returns prod
        repo.visibility.test {
            assertTrue(awaitItem().showTrends)
            val loaded = awaitItem()
            assertFalse(loaded.showTrends)
            assertFalse(loaded.showFlagged)
            cancelAndIgnoreRemainingEvents()
        }
    }

    @Test
    fun `caches per base url for the session`() = runTest {
        coEvery { api.getCapabilities() } returns prod
        repo.visibility.test { awaitItem(); awaitItem(); cancelAndIgnoreRemainingEvents() }
        repo.visibility.test {
            assertFalse(awaitItem().showTrends) // straight from the cache, no show-all flash
            cancelAndIgnoreRemainingEvents()
        }
        coVerify(exactly = 1) { api.getCapabilities() }
    }

    @Test
    fun `capabilities emits null then the raw answer and shares the cache with visibility`() = runTest {
        coEvery { api.getCapabilities() } returns prod
        repo.capabilities.test {
            assertNull(awaitItem())
            assertEquals("prod", awaitItem()?.stage)
            cancelAndIgnoreRemainingEvents()
        }
        repo.visibility.test {
            assertFalse(awaitItem().showTrends)
            cancelAndIgnoreRemainingEvents()
        }
        repo.capabilities.test {
            assertEquals("prod", awaitItem()?.stage)
            cancelAndIgnoreRemainingEvents()
        }
        coVerify(exactly = 1) { api.getCapabilities() }
    }

    @Test
    fun `capabilities stays null on failure`() = runTest {
        coEvery { api.getCapabilities() } throws IOException("offline")
        repo.capabilities.test {
            assertNull(awaitItem())
            expectNoEvents()
            cancelAndIgnoreRemainingEvents()
        }
    }

    @Test
    fun `invalidate reloads a failed load, throttled, and leaves a prod answer alone`() = runTest {
        var clock = 0L
        repo.nanoTime = { clock }
        coEvery { api.getCapabilities() } throws IOException("offline")
        repo.capabilities.test {
            assertNull(awaitItem())
            repo.invalidate("https://prod.example/")
            testScheduler.advanceUntilIdle()
            coVerify(exactly = 2) { api.getCapabilities() }
            repo.invalidate("https://prod.example/") // within 10 s of the last reload: ignored
            testScheduler.advanceUntilIdle()
            coVerify(exactly = 2) { api.getCapabilities() }
            clock += 11_000_000_000L
            coEvery { api.getCapabilities() } returns prod
            repo.invalidate("https://prod.example/")
            assertEquals("prod", awaitItem()?.stage)
            clock += 11_000_000_000L
            repo.invalidate("https://prod.example/") // already prod: nothing to learn
            testScheduler.advanceUntilIdle()
            coVerify(exactly = 3) { api.getCapabilities() }
            repo.invalidate("http://other.example/") // not selected: no request
            testScheduler.advanceUntilIdle()
            coVerify(exactly = 3) { api.getCapabilities() }
            cancelAndIgnoreRemainingEvents()
        }
    }

    @Test
    fun `404 from an old backend keeps everything visible and is remembered`() = runTest {
        coEvery { api.getCapabilities() } throws notFound()
        repo.visibility.test { assertTrue(awaitItem().showFlagged); cancelAndIgnoreRemainingEvents() }
        repo.visibility.test { assertTrue(awaitItem().showFlagged); cancelAndIgnoreRemainingEvents() }
        coVerify(exactly = 1) { api.getCapabilities() }
    }

    @Test
    fun `network failure keeps everything visible and is retried next time`() = runTest {
        var clock = 0L
        repo.nanoTime = { clock }
        coEvery { api.getCapabilities() } throws IOException("offline")
        repo.visibility.test { assertTrue(awaitItem().showFlagged); cancelAndIgnoreRemainingEvents() }
        clock += 3_000_000_000L // past the window in which collectors share one failure
        coEvery { api.getCapabilities() } returns prod
        repo.visibility.test {
            assertTrue(awaitItem().showFlagged)
            assertFalse(awaitItem().showFlagged)
            cancelAndIgnoreRemainingEvents()
        }
        coVerify(exactly = 2) { api.getCapabilities() }
    }

    @Test
    fun `each backend is read separately`() = runTest {
        coEvery { api.getCapabilities() } returns prod
        repo.visibility.test {
            awaitItem()
            assertFalse(awaitItem().showFlagged)
            coEvery { api.getCapabilities() } returns prod.copy(
                stage = "dev", features = prod.features.copy(trends = true, admin = true)
            )
            urls.setBaseUrl("http://192.168.1.118:8082/")
            assertTrue(awaitItem().showFlagged) // show-all while loading
            assertTrue(awaitItem().showFlagged) // loaded dev answer
            cancelAndIgnoreRemainingEvents()
        }
        coVerify(exactly = 2) { api.getCapabilities() }
    }

    @Test
    fun `a flag added by a newer backend does not break decoding with the app json config`() {
        // The converter of the real Retrofit client uses NetworkModule.json (ignoreUnknownKeys), so an additive flag
        // (or an unknown top-level key) is ignored and the known flags are still honoured.
        val body = """{"stage":"prod","environment":"general","newTopLevel":1,"features":{
            "memeFromText":false,"concepts":true,"trends":false,"comics":false,"ratings":false,
            "statistics":false,"uploads":false,"history":false,"admin":false,"contribute":false,"managePeople":false,"someFutureFlag":true},
            "auth":{"googleWebClientId":null,"anonymousAccess":"closed"},"role":"user"}"""
        val decoded = NetworkModule.json.decodeFromString<CapabilitiesResponse>(body)
        assertTrue(decoded.features.concepts)
        assertFalse(decoded.features.trends)
        assertFalse(FeatureVisibility(decoded).showTrends)
    }

    @Test
    fun `an answer without auth from an older backend still decodes to the same visibility`() {
        val features = """"features":{"memeFromText":false,"concepts":true,"trends":false,"comics":true,
            "ratings":false,"statistics":false,"uploads":true,"history":false,"admin":false,
            "contribute":false,"managePeople":false}"""
        val withoutAuth = NetworkModule.json.decodeFromString<CapabilitiesResponse>(
            """{"stage":"prod","environment":"general",$features,"role":"user"}"""
        )
        val withAuth = NetworkModule.json.decodeFromString<CapabilitiesResponse>(
            """{"stage":"prod","environment":"general",$features,"role":"user",
            "auth":{"googleWebClientId":"web-client.apps.example","anonymousAccess":"closed"}}"""
        )
        assertNull(withoutAuth.auth)
        assertEquals("web-client.apps.example", withAuth.auth?.googleWebClientId)
        val a = FeatureVisibility(withoutAuth)
        val b = FeatureVisibility(withAuth)
        assertEquals(
            listOf(b.showFlagged, b.showFlagToggle, b.showDescriptionFeedback, b.showHistory, b.showTrends,
                b.showStatistics, b.showComics, b.showAlbumSync),
            listOf(a.showFlagged, a.showFlagToggle, a.showDescriptionFeedback, a.showHistory, a.showTrends,
                a.showStatistics, a.showComics, a.showAlbumSync)
        )
        assertFalse(a.showTrends)
    }

    @Test
    fun `a true pre-A3 answer without role contribute managePeople and auth decodes to unknown and false`() {
        val body = """{"stage":"prod","environment":"general","features":{"memeFromText":false,"concepts":true,
            "trends":false,"comics":true,"ratings":false,"statistics":false,"uploads":true,"history":false,
            "admin":false}}"""
        val decoded = NetworkModule.json.decodeFromString<CapabilitiesResponse>(body)
        assertNull(decoded.role)
        assertNull(decoded.auth)
        assertNull(decoded.features.contribute)
        assertNull(decoded.features.managePeople)
        assertTrue(decoded.features.concepts)
        val v = FeatureVisibility(decoded)
        assertFalse(v.showTrends)
    }

    // ---- A7b D1: the answer is per caller (base URL + session fingerprint) ----

    private val prodOrigin = "https://prod.example:443"

    private fun answer(role: String, contribute: Boolean) =
        prod.copy(role = role, features = prod.features.copy(contribute = contribute, uploads = contribute))

    private fun record(token: String = "tok-1", origin: String = prodOrigin) =
        SessionRecord("env-prod", origin, token, clock.now.plus(Duration.ofDays(30)), "Ann Lee", "contributor")

    @Test
    fun `signing in loads the answer for the new caller and signing out goes back`() = runTest {
        urls.setEnvironmentId("env-prod")
        coEvery { api.getCapabilities() } returns answer("anonymous", false)
        repo.visibility.test {
            var v = awaitItem()
            while (v === FeatureVisibility.ALL) v = awaitItem()
            assertFalse(v.contribute)
            coEvery { api.getCapabilities() } returns answer("contributor", true)
            sessions.save(record())
            while (!v.contribute) v = awaitItem()
            assertTrue(v.showMySuggestions)
            coEvery { api.getCapabilities() } returns answer("anonymous", false)
            sessions.clear("env-prod")
            while (v.contribute) v = awaitItem()
            cancelAndIgnoreRemainingEvents()
        }
        // Anonymous, contributor; the anonymous answer was still cached for the caller without a session.
        coVerify(exactly = 2) { api.getCapabilities() }
    }

    @Test
    fun `the first load waits for the stored sessions so it is made once for the signed-in caller`() = runTest {
        urls.setEnvironmentId("env-prod")
        sessions.save(record())
        val fresh = SessionStore(dataStore, FakeTokenCipher(), clock) // not loaded yet, like a cold start
        val coldRepo = CapabilitiesRepository(api, urls, fresh)
        coEvery { api.getCapabilities() } returns answer("contributor", true)
        coldRepo.visibility.test {
            var v = awaitItem()
            while (!v.contribute) v = awaitItem()
            cancelAndIgnoreRemainingEvents()
        }
        coVerify(exactly = 1) { api.getCapabilities() }
    }

    @Test
    fun `refresh reloads even a prod answer, without throttle, only for the selected url`() = runTest {
        coEvery { api.getCapabilities() } returns prod
        repo.capabilities.test {
            assertNull(awaitItem())
            assertEquals("prod", awaitItem()?.stage)
            repo.refresh("https://prod.example/")
            testScheduler.advanceUntilIdle()
            repo.refresh("https://prod.example/")
            testScheduler.advanceUntilIdle()
            coVerify(exactly = 3) { api.getCapabilities() }
            repo.refresh("https://other.example/")
            testScheduler.advanceUntilIdle()
            coVerify(exactly = 3) { api.getCapabilities() }
            cancelAndIgnoreRemainingEvents()
        }
    }

    @Test
    fun `refresh after sign-out keeps showing the last answer of the url until the new one arrives`() = runTest {
        urls.setEnvironmentId("env-prod")
        sessions.save(record())
        coEvery { api.getCapabilities() } returns answer("contributor", true)
        repo.capabilities.test {
            var c = awaitItem()
            while (c == null) c = awaitItem()
            assertEquals("contributor", c.role)
            coEvery { api.getCapabilities() } returns answer("anonymous", false)
            sessions.clear("env-prod")
            repo.refresh("https://prod.example/")
            // Never null in between: a prod backend must not read as "no capabilities" (no flash of a dev menu or gate).
            while (c?.role != "anonymous") {
                c = awaitItem()
                assertEquals("prod", c?.stage)
            }
            cancelAndIgnoreRemainingEvents()
        }
    }

    // ---- A7b D16 (M-2): an anonymous answer to a request that carried a stored token clears that token ----

    @Test
    fun `an anonymous answer while a session is stored clears that session without another request`() = runTest {
        urls.setEnvironmentId("env-prod")
        sessions.save(record())
        coEvery { api.getCapabilities() } returns answer("anonymous", false)
        repo.capabilities.test {
            var c = awaitItem()
            while (c == null) c = awaitItem()
            testScheduler.advanceUntilIdle()
            cancelAndIgnoreRemainingEvents()
        }
        assertNull(sessions.peek("env-prod"))
        coVerify(exactly = 1) { api.getCapabilities() }
    }

    @Test
    fun `a signed-in answer keeps the session`() = runTest {
        urls.setEnvironmentId("env-prod")
        sessions.save(record())
        coEvery { api.getCapabilities() } returns answer("user", false)
        repo.capabilities.test {
            var c = awaitItem()
            while (c == null) c = awaitItem()
            cancelAndIgnoreRemainingEvents()
        }
        assertEquals("tok-1", sessions.peek("env-prod")?.token)
    }

    @Test
    fun `a session of another origin was not sent and is not cleared by an anonymous answer`() = runTest {
        urls.setEnvironmentId("env-prod")
        sessions.save(record(origin = "https://old.example:443"))
        coEvery { api.getCapabilities() } returns answer("anonymous", false)
        repo.capabilities.test {
            var c = awaitItem()
            while (c == null) c = awaitItem()
            cancelAndIgnoreRemainingEvents()
        }
        assertEquals("tok-1", sessions.peek("env-prod")?.token)
    }

    @Test
    fun `an old backend without role never clears the session`() = runTest {
        urls.setEnvironmentId("env-prod")
        sessions.save(record())
        coEvery { api.getCapabilities() } returns prod.copy(role = null)
        repo.capabilities.test {
            var c = awaitItem()
            while (c == null) c = awaitItem()
            cancelAndIgnoreRemainingEvents()
        }
        assertEquals("tok-1", sessions.peek("env-prod")?.token)
    }

    // ---- A7b D3: status ----

    @Test
    fun `status is loading then ready`() = runTest {
        coEvery { api.getCapabilities() } returns prod
        repo.status.test {
            assertEquals(CapabilitiesStatus.Loading, awaitItem())
            assertEquals(CapabilitiesStatus.Ready, awaitItem())
            cancelAndIgnoreRemainingEvents()
        }
    }

    @Test
    fun `a 404 from an old backend is ready`() = runTest {
        coEvery { api.getCapabilities() } throws notFound()
        repo.status.test {
            assertEquals(CapabilitiesStatus.Loading, awaitItem())
            assertEquals(CapabilitiesStatus.Ready, awaitItem())
            cancelAndIgnoreRemainingEvents()
        }
    }

    @Test
    fun `a network failure is failed and refresh tries again`() = runTest {
        coEvery { api.getCapabilities() } throws IOException("offline")
        repo.status.test {
            assertEquals(CapabilitiesStatus.Loading, awaitItem())
            assertEquals(CapabilitiesStatus.Failed, awaitItem())
            coEvery { api.getCapabilities() } returns prod
            repo.refresh("https://prod.example/")
            assertEquals(CapabilitiesStatus.Loading, awaitItem())
            assertEquals(CapabilitiesStatus.Ready, awaitItem())
            cancelAndIgnoreRemainingEvents()
        }
        coVerify(exactly = 2) { api.getCapabilities() }
    }

    @Test
    fun `a server error is failed`() = runTest {
        coEvery { api.getCapabilities() } throws HttpException(
            Response.error<CapabilitiesResponse>(503, "{}".toResponseBody("application/json".toMediaType()))
        )
        repo.status.test {
            assertEquals(CapabilitiesStatus.Loading, awaitItem())
            assertEquals(CapabilitiesStatus.Failed, awaitItem())
            cancelAndIgnoreRemainingEvents()
        }
    }

    @Test
    fun `collectors of one selection share one failed request`() = runTest {
        repo.nanoTime = { 0L }
        coEvery { api.getCapabilities() } throws IOException("offline")
        repo.status.test {
            assertEquals(CapabilitiesStatus.Loading, awaitItem())
            assertEquals(CapabilitiesStatus.Failed, awaitItem())
            repo.visibility.test { assertTrue(awaitItem().showFlagged); cancelAndIgnoreRemainingEvents() }
            repo.capabilities.test { assertNull(awaitItem()); cancelAndIgnoreRemainingEvents() }
            testScheduler.advanceUntilIdle()
            cancelAndIgnoreRemainingEvents()
        }
        coVerify(exactly = 1) { api.getCapabilities() }
    }
}
