package com.memebrowser.app.data.capabilities

import com.memebrowser.app.data.model.CapabilitiesFeatures
import com.memebrowser.app.data.model.CapabilitiesAuth
import com.memebrowser.app.data.model.CapabilitiesResponse
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class FeatureVisibilityTest {

    private fun features(all: Boolean = true, block: (CapabilitiesFeatures) -> CapabilitiesFeatures = { it }) =
        block(CapabilitiesFeatures(all, all, all, all, all, all, all, all, all, all, all))

    private fun caps(stage: String, f: CapabilitiesFeatures) =
        CapabilitiesResponse(stage, "general", f, CapabilitiesAuth(null, "browse"), "admin")

    private fun assertAll(v: FeatureVisibility, expected: Boolean) {
        assertEquals(expected, v.showFlagged)
        assertEquals(expected, v.showFlagToggle)
        assertEquals(expected, v.showDescriptionFeedback)
        assertEquals(expected, v.showHistory)
        assertEquals(expected, v.showTrends)
        assertEquals(expected, v.showStatistics)
        assertEquals(expected, v.showComics)
        assertEquals(expected, v.showAlbumSync)
    }

    @Test
    fun `no capabilities shows everything`() = assertAll(FeatureVisibility(null), true)

    @Test
    fun `ALL shows everything`() = assertAll(FeatureVisibility.ALL, true)

    @Test
    fun `dev with all flags shows everything`() = assertAll(FeatureVisibility(caps("dev", features())), true)

    @Test
    fun `prod hides everything even if flags are true`() {
        // D2: on prod album sync follows the per-caller `uploads` flag; every other dev entry stays hidden.
        val v = FeatureVisibility(caps("prod", features()))
        assertFalse(v.showFlagged)
        assertFalse(v.showFlagToggle)
        assertFalse(v.showDescriptionFeedback)
        assertFalse(v.showHistory)
        assertFalse(v.showTrends)
        assertFalse(v.showStatistics)
        assertFalse(v.showComics)
        assertTrue(v.showAlbumSync)
    }

    @Test
    fun `prod with all flags false hides everything`() = assertAll(FeatureVisibility(caps("prod", features(false))), false)

    @Test
    fun `dev with a flag false hides only the matching entries`() {
        val v = FeatureVisibility(caps("dev", features { it.copy(trends = false) }))
        assertFalse(v.showTrends)
        assertTrue(v.showStatistics)
        assertTrue(v.showFlagged)
        assertTrue(v.showAlbumSync)
    }

    @Test
    fun `each flag drives its own entries`() {
        val noAdmin = FeatureVisibility(caps("dev", features { it.copy(admin = false) }))
        assertFalse(noAdmin.showFlagged)
        assertFalse(noAdmin.showFlagToggle)
        assertFalse(noAdmin.showDescriptionFeedback)
        assertFalse(FeatureVisibility(caps("dev", features { it.copy(history = false) })).showHistory)
        assertFalse(FeatureVisibility(caps("dev", features { it.copy(statistics = false) })).showStatistics)
        assertFalse(FeatureVisibility(caps("dev", features { it.copy(comics = false) })).showComics)
        assertFalse(FeatureVisibility(caps("dev", features { it.copy(uploads = false) })).showAlbumSync)
    }

    @Test
    fun `unknown stage is treated as not prod`() = assertAll(FeatureVisibility(caps("staging", features())), true)

    // ---- A7b D2: role-aware entries fail closed ----

    private fun prodAs(role: String, contribute: Boolean?, uploads: Boolean) = FeatureVisibility(
        CapabilitiesResponse(
            "prod", "general",
            features(false) { it.copy(contribute = contribute, uploads = uploads) },
            CapabilitiesAuth("client", "browse"), role,
        )
    )

    @Test
    fun `prod user sees no contributor entry and no album sync`() {
        val v = prodAs("user", contribute = false, uploads = false)
        assertFalse(v.contribute)
        assertFalse(v.showMySuggestions)
        assertFalse(v.showAlbumSync)
        assertFalse(v.showUploadFiles)
    }

    @Test
    fun `prod contributor sees contribute, my suggestions and album sync but not the dev upload screen`() {
        val v = prodAs("contributor", contribute = true, uploads = true)
        assertTrue(v.contribute)
        assertTrue(v.showMySuggestions)
        assertTrue(v.showAlbumSync)
        assertFalse(v.showUploadFiles)
    }

    @Test
    fun `a missing contribute flag hides the contributor entries`() {
        val v = prodAs("contributor", contribute = null, uploads = true)
        assertFalse(v.contribute)
        assertFalse(v.showMySuggestions)
    }

    @Test
    fun `dev never shows contributor entries even when the flag is true`() {
        val v = FeatureVisibility(caps("dev", features()))
        assertFalse(v.contribute)
        assertFalse(v.showMySuggestions)
        assertTrue(v.showUploadFiles)
    }

    @Test
    fun `no capabilities keeps the dev entries and no contributor entry`() {
        for (v in listOf(FeatureVisibility(null), FeatureVisibility.ALL)) {
            assertFalse(v.contribute)
            assertFalse(v.showMySuggestions)
            assertTrue(v.showAlbumSync)
            assertTrue(v.showUploadFiles)
        }
    }

    @Test
    fun `dev with uploads false hides album sync and the upload screen`() {
        val v = FeatureVisibility(caps("dev", features { it.copy(uploads = false) }))
        assertFalse(v.showAlbumSync)
        assertFalse(v.showUploadFiles)
    }
}
