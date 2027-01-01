package com.memebrowser.app.data.repository

import com.memebrowser.app.data.api.MemeApiService
import com.memebrowser.app.data.api.UrlProvider
import com.memebrowser.app.di.NetworkModule
import io.mockk.mockk
import kotlinx.coroutines.runBlocking
import okhttp3.OkHttpClient
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class MemeRepositoryHealthTest {

    private val selected = MockWebServer()
    private val checked = MockWebServer()
    private lateinit var repo: MemeRepository

    @Before
    fun setup() {
        selected.start()
        checked.start()
        val urls = UrlProvider().apply { setBaseUrl(selected.url("/").toString()) }
        // The app's client: it rewrites every request to the selected server and adds that server's token.
        val appClient = OkHttpClient.Builder()
            .addInterceptor(NetworkModule.baseUrlInterceptor(urls))
            .addInterceptor { chain ->
                chain.proceed(chain.request().newBuilder().header("Authorization", "Bearer selected-token").build())
            }
            .build()
        repo = MemeRepository(mockk<MemeApiService>(relaxed = true), appClient)
    }

    @After
    fun teardown() {
        selected.shutdown()
        checked.shutdown()
    }

    private fun check(body: String, code: Int = 200): Result<Unit> {
        checked.enqueue(MockResponse().setResponseCode(code).setBody(body))
        return runBlocking { repo.healthCheck(checked.url("/").toString()) }
    }

    @Test
    fun `asks the checked server, not the selected one, without its token`() {
        assertTrue(check("""{"backend":true,"database":true}""").isSuccess)

        assertEquals(0, selected.requestCount)
        val request = checked.takeRequest()
        assertEquals("/api/diagnostics/health", request.path)
        assertNull(request.getHeader("Authorization"))
    }

    @Test
    fun `database down is not healthy`() {
        assertTrue(check("""{"backend":true,"database":false}""").isFailure)
    }

    @Test
    fun `a web page answered with 200 is not healthy`() {
        assertTrue(check("<!doctype html><html></html>").isFailure)
    }

    @Test
    fun `an error status is not healthy`() {
        assertTrue(check("""{"backend":true,"database":true}""", code = 502).isFailure)
    }
}
