package com.memebrowser.app.data.auth

import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import com.memebrowser.app.di.AuthModule
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.File
import java.time.Duration
import java.time.Instant

class SessionStoreTest {

    @get:Rule
    val tmp = TemporaryFolder()

    private val clock = MutableClock(Instant.parse("2026-12-04T10:00:00Z"))
    private val cipher = FakeTokenCipher()
    private val dataStore: DataStore<Preferences> by lazy {
        PreferenceDataStoreFactory.create(produceFile = { File(tmp.root, "auth_sessions.preferences_pb") })
    }

    private fun store() = SessionStore(dataStore, cipher, clock)

    private fun record(env: String = "builtin-general", token: String = "tok-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA") =
        SessionRecord(
            environmentId = env,
            origin = "https://prod.example:443",
            token = token,
            expiresAt = clock.now.plus(Duration.ofDays(30)),
            displayName = "Friend Person",
            role = "user",
        )

    @Test
    fun corruptStoreReadsAsSignedOut() = runTest {
        val file = File(tmp.root, "corrupt_sessions.preferences_pb")
        file.writeBytes(ByteArray(64) { 0xFF.toByte() })
        val corrupt = PreferenceDataStoreFactory.create(
            corruptionHandler = AuthModule.sessionsCorruptionHandler(),
            produceFile = { file },
        )
        val s = SessionStore(corrupt, cipher, clock)
        assertNull(s.current("builtin-general"))
        // The file was replaced by an empty one, so signing in works again.
        val r = record()
        s.save(r)
        assertEquals(r, SessionStore(corrupt, cipher, clock).current("builtin-general"))
    }

    @Test
    fun saveThenCurrentReturnsRecord() = runTest {
        val s = store()
        val r = record()
        s.save(r)
        assertEquals(r, s.current("builtin-general"))
        assertEquals(r, s.session("builtin-general").first())
        assertEquals(r, s.snapshot.value["builtin-general"])
        // A fresh store over the same file reads it back from disk.
        assertEquals(r, store().current("builtin-general"))
    }

    @Test
    fun recordsAreSeparatePerEnvironment() = runTest {
        val s = store()
        val a = record("env-a", "token-a")
        val b = record("env-b", "token-b")
        s.save(a)
        s.save(b)
        assertEquals(a, s.current("env-a"))
        assertEquals(b, s.current("env-b"))
        s.clear("env-a")
        assertNull(s.current("env-a"))
        assertEquals(b, s.current("env-b"))
    }

    @Test
    fun expiredRecordReadsAsSignedOut() = runTest {
        val s = store()
        s.save(record())
        clock.now = clock.now.plus(Duration.ofDays(31))
        assertNull(s.current("builtin-general"))
        assertNull(s.session("builtin-general").first())
        assertTrue(dataStore.data.first().asMap().isEmpty())
        assertFalse(s.snapshot.value.containsKey("builtin-general"))
    }

    @Test
    fun undecryptableRecordReadsAsSignedOutAndIsDeleted() = runTest {
        store().save(record())
        cipher.failDecrypt = true
        val fresh = store()
        assertNull(fresh.current("builtin-general"))
        assertTrue(dataStore.data.first().asMap().isEmpty())
    }

    @Test
    fun unparsableStoredValuesReadAsSignedOutAndAreDeleted() = runTest {
        // A valid record of another environment stored under this key (key mismatch).
        store().save(record(env = "builtin-other"))
        val valid = dataStore.data.first()[stringPreferencesKey("session_builtin-other")]!!
        dataStore.edit {
            it[stringPreferencesKey("session_not-base64")] = "%%% not base64 %%%"
            it[stringPreferencesKey("session_not-json")] =
                java.util.Base64.getEncoder().encodeToString(cipher.encrypt("not json".toByteArray()))
            it[stringPreferencesKey("session_mismatch")] = valid
            it.remove(stringPreferencesKey("session_builtin-other"))
        }
        val fresh = store()
        assertNull(fresh.current("not-base64"))
        assertNull(fresh.current("not-json"))
        assertNull(fresh.current("mismatch"))
        assertNull(fresh.current("builtin-other"))
        assertTrue(dataStore.data.first().asMap().isEmpty())
    }

    @Test
    fun clearForgetsInMemoryEvenWhenDiskWriteFails() = runTest {
        val failing = FailingDataStore(dataStore)
        val s = SessionStore(failing, cipher, clock)
        s.save(record())
        failing.failWrites = true
        assertThrows(java.io.IOException::class.java) {
            kotlinx.coroutines.runBlocking { s.clearIfToken("builtin-general", record().token) }
        }
        assertNull(s.peek("builtin-general"))
    }

    @Test
    fun clearIfTokenKeepsNewerToken() = runTest {
        val s = store()
        s.save(record(token = "old-token"))
        s.save(record(token = "new-token"))
        s.clearIfToken("builtin-general", "old-token")
        assertEquals("new-token", s.current("builtin-general")?.token)
        s.clearIfToken("builtin-general", "new-token")
        assertNull(s.current("builtin-general"))
    }

    @Test
    fun storedBytesDoNotContainPlainToken() = runTest {
        val token = "secret-session-token-1234567890"
        store().save(record(token = token))
        val values = dataStore.data.first().asMap().values.map { it.toString() }
        assertEquals(1, values.size)
        values.forEach { assertFalse(it.contains(token)) }
        assertFalse(values.single().contains("Friend Person"))
    }
}
