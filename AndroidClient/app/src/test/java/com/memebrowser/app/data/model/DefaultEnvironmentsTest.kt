package com.memebrowser.app.data.model

import com.memebrowser.app.data.api.UrlProvider
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class DefaultEnvironmentsTest {

    @Test
    fun `release ships the three production servers, General first`() {
        val release = defaultEnvironments(debug = false)

        assertEquals(listOf("prod-general", "prod-it", "prod-metal"), release.map { it.id })
        assertEquals(listOf("General", "IT", "Metal"), release.map { it.name })
        assertEquals(
            listOf("https://general.ramiz.fyi", "https://it.ramiz.fyi", "https://metal.ramiz.fyi"),
            release.map { it.baseUrl },
        )
        assertTrue(release.all { it.isBuiltIn })
    }

    @Test
    fun `debug ships the dev servers`() {
        val debug = defaultEnvironments(debug = true)

        assertEquals(listOf("builtin-general", "builtin-it", "builtin-metal"), debug.map { it.id })
        assertTrue(debug.all { it.baseUrl.startsWith("http://192.168.") && it.isBuiltIn })
    }

    @Test
    fun `the initial base url is the first built-in one`() {
        assertEquals(DEFAULT_ENVIRONMENTS.first().baseUrl + "/", UrlProvider().current())
    }
}
