package com.memebrowser.app.data.contributions

import com.memebrowser.app.data.model.Contribution
import com.memebrowser.app.data.model.ContributionContext
import com.memebrowser.app.data.model.ContributionPage
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import java.util.Locale

enum class ContributionKind(val wire: String) {
    NOTE("note"),
    FLAG("flag"),
    UPLOAD("upload");

    companion object {
        fun fromWire(value: String): ContributionKind? = entries.firstOrNull { it.wire == value }
    }
}

enum class DecisionResult { ACCEPTED, REJECTED }

/** The owner's decision on a row. [comment] is untrusted text written by the owner: render it as plain text. */
data class Decision(val result: DecisionResult, val comment: String?, val decidedAt: String?) {
    // Never print the comment (privacy: nothing of the text in a log line or a failure message).
    override fun toString(): String = "Decision(result=$result)"
}

/**
 * A contribution as the screens use it (D13): the untyped `payload` and `decision` of the generated DTO read into typed
 * values. [payload] holds only the string values (note: `text`; flag: `reason`, `comment`, `duplicateOf`; upload:
 * `fileName`, `sha256`, `size`), all untrusted. A row with a [decision] is settled although its [status] may still be
 * `pending` (the decision wins).
 */
data class ContributionView(
    val id: String,
    val kind: ContributionKind,
    val imageId: String?,
    val status: String,
    val createdAt: String,
    val statusChangedAt: String,
    val payload: Map<String, String>,
    val decision: Decision?,
) {
    /** True once the owner decided this row. */
    val isDecided: Boolean get() = decision != null

    // Ids and the payload (note text, comment, file name, hash) never appear in a string of this object.
    override fun toString(): String = "ContributionView(kind=$kind, status=$status, decided=$isDecided)"
}

data class ContributionPageView(val items: List<ContributionView>, val nextCursor: String?) {
    override fun toString(): String = "ContributionPageView(items=${items.size}, more=${nextCursor != null})"
}

/** `GET context/{imageId}`: the live [note] and the caller's own open suggestions for the meme. */
data class ContributionContextView(
    val note: String?,
    val pendingNote: ContributionView?,
    val pendingFlag: ContributionView?,
) {
    override fun toString(): String =
        "ContributionContextView(hasNote=${note != null}, pendingNote=${pendingNote != null}, pendingFlag=${pendingFlag != null})"
}

/** Hand-written decoding of the generated DTOs' untyped JSON objects (D13). Pure; never throws. */
object ContributionMapper {

    /** Null for a row of a kind this app does not know (it cannot be shown). */
    fun view(dto: Contribution): ContributionView? {
        val kind = ContributionKind.fromWire(dto.kind) ?: return null
        return ContributionView(
            id = dto.id,
            kind = kind,
            imageId = dto.imageId,
            status = dto.status,
            createdAt = dto.createdAt,
            statusChangedAt = dto.statusChangedAt,
            payload = payload(dto.payload),
            decision = decision(dto.decision),
        )
    }

    fun page(dto: ContributionPage): ContributionPageView =
        ContributionPageView(dto.items.mapNotNull(::view), dto.nextCursor)

    fun context(dto: ContributionContext): ContributionContextView =
        ContributionContextView(dto.note, dto.pendingNote?.let(::view), dto.pendingFlag?.let(::view))

    /** Only the string values; a number, object or null value is dropped. */
    fun payload(json: JsonObject): Map<String, String> = buildMap {
        for ((key, value) in json) stringOf(value)?.let { put(key, it) }
    }

    /** An absent object or an unknown `result` reads as no decision. */
    fun decision(json: JsonObject?): Decision? {
        if (json == null) return null
        val result = when (stringOf(json["result"])) {
            "accepted" -> DecisionResult.ACCEPTED
            "rejected" -> DecisionResult.REJECTED
            else -> return null
        }
        return Decision(result, stringOf(json["comment"]), stringOf(json["decidedAt"]))
    }

    private fun stringOf(element: JsonElement?): String? =
        (element as? JsonPrimitive)?.takeIf { it !is JsonNull && it.isString }?.content
}

private val UUID_REGEX = Regex("[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", RegexOption.IGNORE_CASE)
private val PAGE_ADDRESS = Regex("(?U)/memes/([^/?#\\s]+)", RegexOption.IGNORE_CASE)

/**
 * The meme id of a pasted page address (`.../memes/<id>`) or a bare id, lowercased; null when it is neither (D15).
 * Mirrors the web's `parseMemeId.ts`: trim; the text after the first `/memes/` up to `/ ? #` or whitespace, else the
 * whole text; it must be exactly a UUID.
 */
fun parseMemeId(input: String): String? {
    val text = input.trim()
    if (text.isEmpty()) return null
    val candidate = PAGE_ADDRESS.find(text)?.groupValues?.get(1) ?: text
    return if (UUID_REGEX.matches(candidate)) candidate.lowercase(Locale.ROOT) else null
}
