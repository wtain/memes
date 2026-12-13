package com.memebrowser.app.data.auth

import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import kotlinx.coroutines.flow.Flow
import java.io.IOException
import java.time.Clock
import java.time.Instant
import java.time.ZoneId
import java.time.ZoneOffset

/**
 * XOR cipher with a marker byte; [failDecrypt] makes every decrypt throw (a lost or rotated Keystore key), [failEncrypt]
 * every encrypt (a Keystore that refuses to work).
 */
class FakeTokenCipher : TokenCipher {
    var failDecrypt = false
    var failEncrypt = false

    override fun encrypt(plain: ByteArray): ByteArray =
        if (failEncrypt) throw java.security.ProviderException("keystore broken") else byteArrayOf(MARKER) + plain.map { (it.toInt() xor 0x5A).toByte() }.toByteArray()

    override fun decrypt(cipher: ByteArray): ByteArray {
        if (failDecrypt) throw IllegalStateException("key gone")
        require(cipher.isNotEmpty() && cipher[0] == MARKER) { "not ours" }
        return cipher.drop(1).map { (it.toInt() xor 0x5A).toByte() }.toByteArray()
    }

    private companion object {
        const val MARKER: Byte = 0x7F
    }
}

/** A clock the test moves by hand. */
class MutableClock(var now: Instant) : Clock() {
    override fun getZone(): ZoneId = ZoneOffset.UTC
    override fun withZone(zone: ZoneId?): Clock = this
    override fun instant(): Instant = now
}

/** Delegates to [delegate]; while [failWrites] is set every write throws (a full or failing disk). */
class FailingDataStore(private val delegate: DataStore<Preferences>) : DataStore<Preferences> {
    @Volatile
    var failWrites = false

    override val data: Flow<Preferences> get() = delegate.data

    override suspend fun updateData(transform: suspend (t: Preferences) -> Preferences): Preferences {
        if (failWrites) throw IOException("disk full")
        return delegate.updateData(transform)
    }
}
