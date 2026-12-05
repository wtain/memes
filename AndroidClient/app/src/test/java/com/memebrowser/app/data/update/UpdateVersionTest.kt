package com.memebrowser.app.data.update

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class UpdateVersionTest {

    private fun release(tag: String, asset: String = "app.apk") =
        GitHubRelease(tag, listOf(GitHubAsset(asset, "https://example/$asset", "application/octet-stream")))

    @Test
    fun `newer patch, minor and major are newer`() {
        assertTrue(isNewer("android-v1.0.1", "android-v1.0.0"))
        assertTrue(isNewer("android-v1.1.0", "android-v1.0.9"))
        assertTrue(isNewer("android-v2.0.0", "android-v1.9.9"))
    }

    @Test
    fun `same or older is not newer`() {
        assertFalse(isNewer("android-v1.0.0", "android-v1.0.0"))
        assertFalse(isNewer("android-v1.0.0", "android-v1.0.1"))
    }

    @Test
    fun `a non-release current version (dev build) counts as outdated`() {
        assertTrue(isNewer("android-v1.0.0", "dev"))
    }

    @Test
    fun `no release or no apk means up to date`() {
        assertEquals(UpdateStatus.UpToDate, statusFor(null, "android-v1.0.0"))
        assertEquals(UpdateStatus.UpToDate, statusFor(release("android-v2.0.0", "notes.txt"), "android-v1.0.0"))
    }

    @Test
    fun `newer release with an apk is available`() {
        assertEquals(
            UpdateStatus.Available("android-v2.0.0", "https://example/app.apk"),
            statusFor(release("android-v2.0.0"), "android-v1.0.0")
        )
    }

    @Test
    fun `a release build follows only release tags`() {
        val releases = listOf(release("android-debug-v1.40.0"), release("android-v1.39.0"), release("android-v1.38.0"))
        assertEquals("android-v1.39.0", latestFor(releases, RELEASE_TAG_PREFIX)?.tagName)
    }

    @Test
    fun `a debug build follows only debug tags`() {
        val releases = listOf(release("android-v1.40.0"), release("android-debug-v1.39.0"), release("android-v1.38.0"))
        assertEquals("android-debug-v1.39.0", latestFor(releases, DEBUG_TAG_PREFIX)?.tagName)
        assertEquals(null, latestFor(listOf(release("android-v1.40.0")), DEBUG_TAG_PREFIX))
    }

    @Test
    fun `debug versions compare within the debug channel`() {
        assertTrue(isNewer("android-debug-v1.40.0", "android-debug-v1.39.0", DEBUG_TAG_PREFIX))
        assertFalse(isNewer("android-debug-v1.39.0", "android-debug-v1.39.0", DEBUG_TAG_PREFIX))
        assertFalse(isNewer("android-v9.0.0", "android-debug-v1.39.0", DEBUG_TAG_PREFIX))
        assertTrue(isNewer("android-debug-v1.39.0", "dev", DEBUG_TAG_PREFIX))
        assertEquals(
            UpdateStatus.Available("android-debug-v2.0.0", "https://example/app.apk"),
            statusFor(release("android-debug-v2.0.0"), "android-debug-v1.0.0", DEBUG_TAG_PREFIX)
        )
    }

    @Test
    fun `a release build never takes a debug tag`() {
        assertFalse(isNewer("android-debug-v9.0.0", "android-v1.0.0"))
        assertEquals(UpdateStatus.UpToDate, statusFor(release("android-debug-v9.0.0"), "android-v1.0.0"))
    }
}
