package com.memebrowser.app.data.repository

import com.memebrowser.app.data.api.MemeApiService
import com.memebrowser.app.data.model.UploadResponse
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MediaType.Companion.toMediaTypeOrNull
import okhttp3.MultipartBody
import okhttp3.RequestBody
import okio.Buffer
import okio.BufferedSink
import okio.ForwardingSource
import okio.source
import retrofit2.HttpException
import java.io.IOException
import java.io.InputStream
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.time.format.DateTimeParseException
import java.util.concurrent.atomic.AtomicReference
import kotlin.coroutines.cancellation.CancellationException

/** A tracked album file to send: where to open it (tree + document id), the part name and the part content type. */
data class UploadFile(
    val treeUri: String,
    val documentId: String,
    val displayName: String,
    val mimeType: String,
)

/** Opens an album document for reading. Throws (FileNotFoundException, SecurityException, ...) when it cannot. */
fun interface AlbumFileSource {
    fun open(treeUri: String, documentId: String): InputStream
}

/** What one `POST /api/uploads` call came to. Never thrown: failures are values, except cancellation. */
sealed interface UploadAttempt {
    /** HTTP 200 with a parsed body. */
    data class Response(val body: UploadResponse) : UploadAttempt

    /** A non-2xx answer. [detail] is the backend's `detail` text when it had one; [retryAfterSeconds] the header if sent. */
    data class HttpError(val code: Int, val detail: String?, val retryAfterSeconds: Long?) : UploadAttempt

    /** No answer: connect/read/write failure, timeout, broken connection. */
    data class NetworkError(val message: String?) : UploadAttempt

    /** Reading a local file failed with a SecurityException while the request was written (grant lost or denied). */
    data class AccessDenied(val message: String?) : UploadAttempt

    /** Reading a local file failed (not a network problem) while the request was written. */
    data class ReadFailed(val message: String?) : UploadAttempt

    /** Anything else: unparsable 200 body, invalid environment URL, ... */
    data class Unexpected(val message: String?) : UploadAttempt
}

/** Where an album sync sends its files (A7b plan D5). */
enum class UploadRoute {
    /** `POST /api/uploads`: a dev backend, or an old backend without capabilities. Today's batching (1..50, no byte bound). */
    DEV,

    /** `POST /api/contributions/uploads`: a prod backend whose capabilities allow uploads for this caller. */
    PROD,
}

/** What the synced environment's capabilities say about uploads. Never thrown: failures are values, except cancellation. */
sealed interface RouteResolution {
    data class Route(val route: UploadRoute) : RouteResolution

    /** Prod, and `features.uploads` is false for this caller; [anonymous] when the server sees no signed-in caller. */
    data class NotAllowed(val anonymous: Boolean) : RouteResolution

    /** The capabilities could not be fetched or read (no answer, 5xx, unreadable body): retryable, no route is guessed. */
    data class Unavailable(val message: String?) : RouteResolution

    /** An unknown environment, an invalid URL or an unknown stage. */
    data class Unexpected(val message: String?) : RouteResolution
}

/**
 * The seam between the sync engine and Retrofit. One call sends [files] as one multipart request, in list order,
 * so the backend's per-file `index` is the position in [files]. It goes to the backend of [environmentId], NOT the
 * currently selected one (the user may switch environments while a sync runs).
 */
interface BatchUploader {
    /** Asks the backend of [environmentId] (with that environment's own session) which upload route applies (plan D5). */
    suspend fun route(environmentId: String): RouteResolution

    /**
     * On [UploadRoute.PROD] an [UploadAttempt.HttpError.detail] is only ever the `detail` string of a JSON object (a fixed
     * code), never raw body text; on [UploadRoute.DEV] it falls back to the start of the raw body as before.
     */
    suspend fun upload(environmentId: String, files: List<UploadFile>, route: UploadRoute = UploadRoute.DEV): UploadAttempt
}

private const val MAX_RETRY_AFTER_PARSE_SECONDS = Long.MAX_VALUE / 2000

/**
 * Parses a `Retry-After` header: delta-seconds, or an HTTP-date (RFC 1123) relative to [nowMs]. Returns whole seconds
 * (never negative; a date in the past is 0), or null for blank/garbage. The caller applies its own cap.
 */
fun parseRetryAfter(value: String?, nowMs: Long): Long? {
    val v = value?.trim().orEmpty()
    if (v.isEmpty()) return null
    if (v.all { it in '0'..'9' }) return v.toLongOrNull()?.coerceAtMost(MAX_RETRY_AFTER_PARSE_SECONDS) ?: MAX_RETRY_AFTER_PARSE_SECONDS
    return try {
        val at = ZonedDateTime.parse(v, DateTimeFormatter.RFC_1123_DATE_TIME).toInstant().toEpochMilli()
        val deltaMs = at - nowMs
        if (deltaMs <= 0) 0 else (deltaMs + 999) / 1000
    } catch (_: DateTimeParseException) {
        null
    }
}

/**
 * Real [BatchUploader]. [apiFor] returns the service for an environment (a client with long timeouts and the
 * environment's own base URL), or null for an unknown environment. Files are streamed from [source] while the
 * request is written, never held in memory; the part length is unknown, so the request is chunked.
 */
class RetrofitBatchUploader(
    private val source: AlbumFileSource,
    private val clock: () -> Long = System::currentTimeMillis,
    private val apiFor: suspend (environmentId: String) -> MemeApiService?,
) : BatchUploader {

    override suspend fun route(environmentId: String): RouteResolution {
        val api = try {
            apiFor(environmentId)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            return RouteResolution.Unexpected(e.message ?: "invalid environment URL")
        } ?: return RouteResolution.Unexpected("unknown environment")
        val caps = try {
            api.getCapabilities()
        } catch (e: CancellationException) {
            throw e
        } catch (e: HttpException) {
            return when (e.code()) {
                404 -> RouteResolution.Route(UploadRoute.DEV) // a backend older than capabilities: dev only
                401 -> RouteResolution.NotAllowed(anonymous = true) // the token was refused (and cleared by the interceptor)
                else -> RouteResolution.Unavailable("capabilities answered HTTP ${e.code()}")
            }
        } catch (e: Exception) {
            return RouteResolution.Unavailable(e.message ?: e.javaClass.simpleName)
        }
        return when (caps.stage) {
            STAGE_DEV -> RouteResolution.Route(UploadRoute.DEV)
            STAGE_PROD ->
                if (caps.features.uploads) RouteResolution.Route(UploadRoute.PROD)
                else RouteResolution.NotAllowed(anonymous = caps.role == ROLE_ANONYMOUS)
            else -> RouteResolution.Unexpected("unknown stage")
        }
    }

    override suspend fun upload(environmentId: String, files: List<UploadFile>, route: UploadRoute): UploadAttempt {
        val api = try {
            apiFor(environmentId)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            return UploadAttempt.Unexpected(e.message ?: "invalid environment URL")
        } ?: return UploadAttempt.Unexpected("unknown environment")
        // The first failure while reading a LOCAL file; OkHttp wraps it in an IOException, which would look like a network error.
        val readFailure = AtomicReference<Throwable?>(null)
        return try {
            val parts = files.map { part(it, readFailure) }
            UploadAttempt.Response(
                when (route) {
                    UploadRoute.DEV -> api.uploadImages(parts)
                    UploadRoute.PROD -> api.uploadContributions(parts)
                }
            )
        } catch (e: CancellationException) {
            throw e
        } catch (e: HttpException) {
            val detail = if (route == UploadRoute.PROD) codeOf(e) else detailOf(e)
            UploadAttempt.HttpError(e.code(), detail, parseRetryAfter(e.response()?.headers()?.get("Retry-After"), clock()))
        } catch (e: Exception) {
            val local = readFailure.get()
            when {
                local is SecurityException -> UploadAttempt.AccessDenied(local.message)
                local != null -> UploadAttempt.ReadFailed(local.message ?: local.javaClass.simpleName)
                e is IOException -> UploadAttempt.NetworkError(e.message)
                else -> UploadAttempt.Unexpected(e.message)
            }
        }
    }

    private fun part(file: UploadFile, readFailure: AtomicReference<Throwable?>): MultipartBody.Part {
        // A malformed stored mime type must not throw here (it would wedge the batch forever): send it as opaque bytes.
        val type = file.mimeType.toMediaTypeOrNull() ?: "application/octet-stream".toMediaType()
        val body = object : RequestBody() {
            override fun contentType() = type
            override fun writeTo(sink: BufferedSink) {
                val input = try {
                    source.open(file.treeUri, file.documentId)
                } catch (t: Throwable) {
                    readFailure.compareAndSet(null, t)
                    throw t
                }
                input.use {
                    val watched = object : ForwardingSource(it.source()) {
                        override fun read(sink: Buffer, byteCount: Long): Long = try {
                            super.read(sink, byteCount)
                        } catch (t: Throwable) {
                            readFailure.compareAndSet(null, t)
                            throw t
                        }
                    }
                    sink.writeAll(watched)
                }
            }
        }
        return MultipartBody.Part.createFormData("files", file.displayName, body)
    }

    private fun bodyOf(e: HttpException): String? = try {
        e.response()?.errorBody()?.string()
    } catch (_: Exception) {
        null
    }?.takeIf { it.isNotBlank() }

    /** The primitive `detail` of a JSON object body, else null (a list, as in a validation 422, or a non-JSON body). */
    private fun jsonDetail(text: String): JsonPrimitive? = try {
        (Json.parseToJsonElement(text) as? JsonObject)?.get("detail") as? JsonPrimitive
    } catch (_: Exception) {
        null
    }

    /** Dev route (unchanged): the JSON detail, or the start of the raw body. */
    private fun detailOf(e: HttpException): String? {
        val text = bodyOf(e) ?: return null
        return jsonDetail(text)?.content ?: text.take(200)
    }

    /** Prod route (plan D8): a code only when it is the JSON `detail` string; anything else is status-only. */
    private fun codeOf(e: HttpException): String? = bodyOf(e)?.let(::jsonDetail)?.takeIf { it.isString }?.content

    private companion object {
        const val STAGE_DEV = "dev"
        const val STAGE_PROD = "prod"
        const val ROLE_ANONYMOUS = "anonymous"
    }
}
