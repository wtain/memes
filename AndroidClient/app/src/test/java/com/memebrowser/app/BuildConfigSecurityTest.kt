package com.memebrowser.app

import com.memebrowser.app.di.NetworkModule
import okhttp3.logging.HttpLoggingInterceptor
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * Build-level security settings that no JVM test can read from a merged manifest, checked on the source files instead
 * (unit tests run with the module directory as the working directory).
 */
class BuildConfigSecurityTest {

    private val debugConfig = File("src/debug/res/xml/network_security_config.xml")

    @Test
    fun `debug builds trust user-installed CAs`() {
        assertTrue("missing $debugConfig", debugConfig.isFile)
        val xml = debugConfig.readText()
        assertTrue(xml.contains("<certificates src=\"user\""))
        assertTrue(xml.contains("<certificates src=\"system\""))
    }

    @Test
    fun `debug manifest points at the debug network security config`() {
        val manifest = File("src/debug/AndroidManifest.xml")
        assertTrue("missing $manifest", manifest.isFile)
        assertTrue(manifest.readText().contains("android:networkSecurityConfig=\"@xml/network_security_config\""))
    }

    @Test
    fun `release and main keep the system trust anchors only`() {
        assertFalse(File("src/release/res/xml/network_security_config.xml").exists())
        assertFalse(File("src/main/res/xml/network_security_config.xml").exists())
        assertFalse(File("src/main/AndroidManifest.xml").readText().contains("networkSecurityConfig"))
        val release = File("src/release/AndroidManifest.xml")
        assertFalse(release.isFile && release.readText().contains("networkSecurityConfig"))
    }

    @Test
    fun `auth sessions are excluded from backup and device transfer`() {
        val path = "path=\"datastore/auth_sessions.preferences_pb\""
        assertTrue(File("src/main/res/xml/backup_rules.xml").readText().contains(path))
        val rules = File("src/main/res/xml/data_extraction_rules.xml").readText()
        val cloud = rules.substringAfter("<cloud-backup>").substringBefore("</cloud-backup>")
        val transfer = rules.substringAfter("<device-transfer>").substringBefore("</device-transfer>")
        assertTrue(cloud.contains(path))
        assertTrue(transfer.contains(path))
    }

    @Test
    fun `http log is headers in debug and off in release`() {
        assertEquals(HttpLoggingInterceptor.Level.HEADERS, NetworkModule.loggingInterceptor(debug = true).level)
        assertEquals(HttpLoggingInterceptor.Level.NONE, NetworkModule.loggingInterceptor(debug = false).level)
    }
}
