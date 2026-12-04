package com.memebrowser.app.data.auth

import java.time.Clock
import java.time.Instant
import java.time.ZoneId
import java.time.ZoneOffset

/** XOR cipher with a marker byte; [failDecrypt] makes every decrypt throw (a lost or rotated Keystore key). */
class FakeTokenCipher : TokenCipher {
    var failDecrypt = false

    override fun encrypt(plain: ByteArray): ByteArray =
        byteArrayOf(MARKER) + plain.map { (it.toInt() xor 0x5A).toByte() }.toByteArray()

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
