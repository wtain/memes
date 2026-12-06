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
import org.junit.Test
import retrofit2.HttpException
import retrofit2.Response
import java.io.IOException

class CapabilitiesRepositoryTest {

    private val prod = CapabilitiesResponse(
        "prod", "general",
        CapabilitiesFeatures(false, true, false, false, false, false, false, false, false, false, false),
        CapabilitiesAuth("web-client.apps.example", "closed"), "anonymous"
    )
    private val api = mockk<MemeApiService>()
    private val urls = UrlProvider().apply { setBaseUrl("https://prod.example/") }
    private val repo = CapabilitiesRepository(api, urls)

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
        coEvery { api.getCapabilities() } throws IOException("offline")
        repo.visibility.test { assertTrue(awaitItem().showFlagged); cancelAndIgnoreRemainingEvents() }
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
}
