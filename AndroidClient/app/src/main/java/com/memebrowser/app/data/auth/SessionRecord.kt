package com.memebrowser.app.data.auth

import java.time.Instant

/**
 * One signed-in session of one environment. [origin] is `scheme://host:port` of the environment's base URL at sign-in:
 * the token is only ever sent to that origin. Never log [token] (or the record's toString, which contains it).
 */
data class SessionRecord(
    val environmentId: String,
    val origin: String,
    val token: String,
    val expiresAt: Instant,
    val displayName: String,
    val role: String,
) {
    override fun toString(): String =
        "SessionRecord(environmentId=$environmentId, origin=$origin, expiresAt=$expiresAt, role=$role)"
}
