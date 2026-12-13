package com.memebrowser.app.data.auth

import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.stringPreferencesKey
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.emitAll
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.flatMapLatest
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import java.time.Clock
import java.time.Duration
import java.time.Instant
import java.util.Base64

/**
 * Per-environment session records in their own DataStore file (`auth_sessions`), one key per environment id, each value
 * the Base64 of the [TokenCipher]-encrypted JSON record. A record that is expired, or fails to decrypt or parse, reads as
 * null and is deleted.
 *
 * [snapshot] is the in-memory map of decrypted, unexpired records (as of load or the last write), for synchronous readers
 * such as an OkHttp interceptor. It is empty until the first suspending call ([ensureLoaded], [current], [session], ...);
 * readers should still check `expiresAt` against the clock ([peek] does both).
 */
class SessionStore(
    private val dataStore: DataStore<Preferences>,
    private val cipher: TokenCipher,
    private val clock: Clock,
) {
    private val mutex = Mutex()
    private val _snapshot = MutableStateFlow<Map<String, SessionRecord>>(emptyMap())
    val snapshot: StateFlow<Map<String, SessionRecord>> = _snapshot.asStateFlow()

    @Volatile
    private var loaded = false

    /** Synchronous: the unexpired record of [environmentId] from [snapshot], or null. Never touches disk. */
    fun peek(environmentId: String): SessionRecord? =
        _snapshot.value[environmentId]?.takeIf { !isExpired(it) }

    /** Reads and decrypts every stored record once; drops expired or unreadable ones from disk. */
    suspend fun ensureLoaded() {
        if (loaded) return
        mutex.withLock {
            if (loaded) return
            val prefs = dataStore.data.first()
            val records = mutableMapOf<String, SessionRecord>()
            val bad = mutableListOf<Preferences.Key<*>>()
            for ((key, value) in prefs.asMap()) {
                if (!key.name.startsWith(PREFIX)) continue
                val record = (value as? String)?.let(::decode)
                if (record == null || isExpired(record) || record.environmentId != key.name.removePrefix(PREFIX)) {
                    bad += key
                } else {
                    records[record.environmentId] = record
                }
            }
            if (bad.isNotEmpty()) dataStore.edit { p -> bad.forEach { p.remove(it) } }
            _snapshot.value = records
            loaded = true
        }
    }

    /**
     * The record of [environmentId] while it is valid: emits null when it is absent and again when the stored `expiresAt`
     * passes while collected (a timer on the record's expiry, not only on snapshot changes).
     */
    @OptIn(ExperimentalCoroutinesApi::class)
    fun session(environmentId: String): Flow<SessionRecord?> = flow {
        ensureLoaded()
        emitAll(
            _snapshot.map { it[environmentId] }
                .distinctUntilChanged()
                .flatMapLatest { record -> validity(environmentId, record) }
                .distinctUntilChanged()
        )
    }

    private fun validity(environmentId: String, record: SessionRecord?): Flow<SessionRecord?> = flow {
        if (record == null) {
            emit(null)
            return@flow
        }
        if (!isExpired(record)) {
            emit(record)
            while (!isExpired(record)) {
                delay(Duration.between(clock.instant(), record.expiresAt).toMillis().coerceAtLeast(1L))
            }
        }
        expire(environmentId, record.token)
        emit(null)
    }

    suspend fun current(environmentId: String): SessionRecord? {
        ensureLoaded()
        val record = _snapshot.value[environmentId] ?: return null
        if (isExpired(record)) {
            expire(environmentId, record.token)
            return null
        }
        return record
    }

    /** Drops an expired record; a disk failure is swallowed (memory is already forgotten, the record reads as null). */
    private suspend fun expire(environmentId: String, token: String) {
        try {
            clearIfToken(environmentId, token)
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // The disk record stays but is expired; the next load deletes it.
        }
    }

    suspend fun save(record: SessionRecord) {
        ensureLoaded()
        val encoded = encode(record)
        mutex.withLock {
            dataStore.edit { it[key(record.environmentId)] = encoded }
            _snapshot.value = _snapshot.value + (record.environmentId to record)
        }
    }

    suspend fun clear(environmentId: String) {
        ensureLoaded()
        mutex.withLock { remove(environmentId) }
    }

    /** Clears [environmentId] only while its stored token is still [token] (a newer sign-in is kept). */
    suspend fun clearIfToken(environmentId: String, token: String) {
        ensureLoaded()
        mutex.withLock {
            if (_snapshot.value[environmentId]?.token == token) remove(environmentId)
        }
    }

    /** Forgets the record in memory even when the disk write fails (the failure still propagates). */
    private suspend fun remove(environmentId: String) {
        try {
            dataStore.edit { it.remove(key(environmentId)) }
        } finally {
            _snapshot.value = _snapshot.value - environmentId
        }
    }

    private fun isExpired(record: SessionRecord) = !clock.instant().isBefore(record.expiresAt)

    private fun encode(record: SessionRecord): String {
        val stored = Stored(
            record.environmentId, record.origin, record.token, record.expiresAt.toEpochMilli(),
            record.displayName, record.role,
        )
        return Base64.getEncoder().encodeToString(cipher.encrypt(json.encodeToString(Stored.serializer(), stored).toByteArray()))
    }

    /** Null for anything unreadable; the exception (which may quote the input) is deliberately dropped, never logged. */
    private fun decode(value: String): SessionRecord? = try {
        val stored = json.decodeFromString(Stored.serializer(), String(cipher.decrypt(Base64.getDecoder().decode(value))))
        SessionRecord(
            stored.environmentId, stored.origin, stored.token, Instant.ofEpochMilli(stored.expiresAtMillis),
            stored.displayName, stored.role,
        )
    } catch (e: CancellationException) {
        throw e
    } catch (_: Exception) {
        null
    }

    @Serializable
    private data class Stored(
        val environmentId: String,
        val origin: String,
        val token: String,
        val expiresAtMillis: Long,
        val displayName: String,
        val role: String,
    )

    private companion object {
        const val PREFIX = "session_"
        val json = Json { ignoreUnknownKeys = true }
        fun key(environmentId: String) = stringPreferencesKey(PREFIX + environmentId)
    }
}
