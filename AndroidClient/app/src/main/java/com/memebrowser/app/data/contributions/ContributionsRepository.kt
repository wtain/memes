package com.memebrowser.app.data.contributions

import com.memebrowser.app.data.api.UrlProvider
import com.memebrowser.app.data.auth.AuthRepository
import com.memebrowser.app.data.auth.ExpectedOrigin
import com.memebrowser.app.data.capabilities.CapabilitiesRepository
import com.memebrowser.app.data.model.Contribution
import com.memebrowser.app.data.model.ContributionFlagRequest
import com.memebrowser.app.data.model.ContributionNoteRequest
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.ResponseBody
import retrofit2.Response
import javax.inject.Inject
import javax.inject.Singleton

/** What a contributor call came to (A7b D4). Never carries the server's free text. */
sealed interface Outcome<out T> {
    data class Ok<T>(val value: T) : Outcome<T> {
        override fun toString(): String = "Ok"
    }

    /**
     * The server refused with a fixed [code] ([GENERIC] when it sent none we can trust). 429: [DAILY_CAP], or
     * [RATE_LIMITED] with [retryAfterSeconds] for the per-minute limit (the web shows "Daily limit reached." for both).
     */
    data class Refused(val code: String, val retryAfterSeconds: Int? = null) : Outcome<Nothing>

    /** A signed-in caller below contributor (404 `Not Found`): the capabilities were reloaded, the actions go away. */
    object NotAllowed : Outcome<Nothing> {
        override fun toString(): String = "NotAllowed"
    }

    /** 401: the session is gone (the auth interceptor already cleared its token). */
    object SignedOut : Outcome<Nothing> {
        override fun toString(): String = "SignedOut"
    }

    /**
     * No usable answer: a dropped connection, a 5xx, an unreadable answer or a changed destination. The write may
     * still have been stored (a 5xx on a POST can come after the commit), so a blind retry may answer `no_change`,
     * `conflict` or 409. Texts say "Try again", never "not saved".
     */
    object NetworkError : Outcome<Nothing> {
        override fun toString(): String = "NetworkError"
    }

    companion object {
        const val GENERIC = "generic"
        const val RATE_LIMITED = "rate_limited"
        const val NOT_FOUND = "not_found"
        const val DAILY_CAP = "daily_cap"
    }
}

/**
 * Notes, flags, withdrawals and "My suggestions" of the SELECTED environment (D18), through the main client. Nothing
 * here logs, and no outcome or view prints text or ids.
 */
@Singleton
class ContributionsRepository @Inject constructor(
    private val api: ContributionsApi,
    private val urlProvider: UrlProvider,
    private val capabilities: CapabilitiesRepository,
) {
    suspend fun suggestNote(imageId: String, text: String): Outcome<ContributionView> =
        post { expected -> api.postNote(ContributionNoteRequest(imageId, text), expected) }

    /** [comment] and [duplicateOf] are sent only when not blank. */
    suspend fun suggestFlag(
        imageId: String,
        reason: String,
        comment: String?,
        duplicateOf: String?,
    ): Outcome<ContributionView> = post { expected ->
        api.postFlag(
            ContributionFlagRequest(imageId, reason, comment?.takeIf { it.isNotBlank() }, duplicateOf?.takeIf { it.isNotBlank() }),
            expected,
        )
    }

    suspend fun withdraw(id: String): Outcome<ContributionView> = post { expected -> api.withdraw(id, expected) }

    /** One page, newest first; pass the previous page's `nextCursor` for the next one. [kind] null = all kinds. */
    suspend fun mine(kind: ContributionKind?, cursor: String? = null, limit: Int = PAGE_LIMIT): Outcome<ContributionPageView> =
        call({ api.mine(kind?.wire, cursor, limit.coerceIn(1, 100)) }) { ContributionMapper.page(it) }

    suspend fun context(imageId: String): Outcome<ContributionContextView> =
        call({ api.context(imageId) }) { ContributionMapper.context(it) }

    private suspend fun post(send: suspend (ExpectedOrigin) -> Response<Contribution>): Outcome<ContributionView> {
        val expected = expectedOrigin() ?: return Outcome.NetworkError
        return call({ send(expected) }) { ContributionMapper.view(it) }
    }

    private suspend fun <D, V : Any> call(request: suspend () -> Response<D>, map: (D) -> V?): Outcome<V> {
        // The base URL the request was meant for, for the capabilities reload of a role refusal.
        val url = urlProvider.current()
        val response = try {
            request()
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // IOException, a destination change refused by the interceptor, or an unreadable 2xx body.
            return Outcome.NetworkError
        }
        if (response.isSuccessful) {
            val mapped = response.body()?.let(map) ?: return Outcome.NetworkError
            return Outcome.Ok(mapped)
        }
        return refusal(response, url)
    }

    private fun refusal(response: Response<*>, url: String): Outcome<Nothing> {
        val status = response.code()
        val code = detailCode(response.errorBody())
        return when {
            // The interceptor cleared the token already (clearIfToken); clearing again could drop a newer sign-in.
            status == 401 -> Outcome.SignedOut
            status == 404 && code == Outcome.NOT_FOUND -> Outcome.Refused(Outcome.NOT_FOUND)
            status == 404 -> {
                // Below contributor: the actions must go away (D4).
                capabilities.refresh(url)
                Outcome.NotAllowed
            }
            status == 429 && code == Outcome.DAILY_CAP -> Outcome.Refused(Outcome.DAILY_CAP)
            status == 429 -> Outcome.Refused(Outcome.RATE_LIMITED, retryAfter(response))
            status >= 500 || status < 400 -> Outcome.NetworkError
            else -> Outcome.Refused(code ?: Outcome.GENERIC)
        }
    }

    private fun retryAfter(response: Response<*>): Int? =
        response.headers()["Retry-After"]?.trim()?.takeIf { it.length in 1..6 && it.all(Char::isDigit) }?.toInt()

    /** `detail` of a JSON object, only when it is a JSON string shaped like a code; a list (422) or free text is null. */
    private fun detailCode(body: ResponseBody?): String? {
        if (body == null) return null
        return try {
            val source = body.source()
            // At most MAX_ERROR_BYTES are READ here; Retrofit has already buffered the whole error body before this runs, so this is not a memory bound.
            source.request(MAX_ERROR_BYTES)
            val text = source.buffer.readUtf8(minOf(source.buffer.size, MAX_ERROR_BYTES))
            val detail = (Json.parseToJsonElement(text) as? JsonObject)?.get("detail")
            (detail as? JsonPrimitive)?.takeIf { it.isString }?.content?.let(::normalise)
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            null
        }
    }

    /** The selected environment and its https origin, or null when none is selected or the base URL is not https. */
    private fun expectedOrigin(): ExpectedOrigin? {
        val environmentId = urlProvider.environmentId.value ?: return null
        val url = try {
            urlProvider.current().toHttpUrl()
        } catch (_: IllegalArgumentException) {
            return null
        }
        if (url.scheme != "https") return null
        return ExpectedOrigin(environmentId, AuthRepository.originOf(url))
    }

    private companion object {
        const val PAGE_LIMIT = 50
        const val MAX_ERROR_BYTES = 8192L

        /** The backend's refusal codes (contributions.py STATUS_BY_CODE, the dev write guard, the body limit). */
        val KNOWN_CODES = setOf(
            "not_found", "no_change", "not_pending", "conflict", "already_decided", "contributions_are_made_on_prod",
            "not_withdrawable", "bad_reason", "bad_duplicate", "comment_required", "bad_text", "too_long", "bad_cursor",
            "daily_cap", "too_large", "too_many_files", "inbox_unavailable", "duplicate_check_unavailable", "inbox_full",
            "inbox_write_failed",
        )

        /** A code outside the closed set is [Outcome.GENERIC]: server text never travels further. */
        fun normalise(code: String): String = if (code in KNOWN_CODES) code else Outcome.GENERIC
    }
}
