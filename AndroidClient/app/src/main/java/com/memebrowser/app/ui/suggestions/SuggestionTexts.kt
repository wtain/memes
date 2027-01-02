package com.memebrowser.app.ui.suggestions

import com.memebrowser.app.data.contributions.ContributionKind
import com.memebrowser.app.data.contributions.ContributionView
import com.memebrowser.app.data.contributions.DecisionResult
import com.memebrowser.app.data.contributions.Outcome
import java.util.Locale

/**
 * The contributor copy (A7b D12), mirroring the web (`contributions/messages.ts`, the two dialogs and
 * `MySuggestionsPage.tsx`). Inline English like the rest of the app.
 */
object SuggestionTexts {
    const val SUGGEST_NOTE = "Suggest a note"
    const val SUGGEST_FLAG = "Suggest a flag"
    const val MY_SUGGESTIONS = "My suggestions"
    const val SEND = "Send suggestion"
    const val CANCEL = "Cancel"
    const val SENT = "Suggestion sent."

    const val NOTE_LABEL = "Description note"
    const val NOTE_REPLACES = "You already suggested a note. Sending again replaces it."
    const val FLAG_REPLACES = "You already suggested a flag. Sending again replaces it."
    const val REVIEWED = "Your last suggestion was reviewed. A new one will be reviewed separately."
    const val REASON_LABEL = "Reason"
    const val OTHER_MEME_LABEL = "Other meme (page address or id)"
    const val COMMENT_LABEL = "Comment"

    const val GENERIC = "Something went wrong."
    const val DAILY_LIMIT = "Daily limit reached."
    const val BAD_ADDRESS = "That meme address is not valid."
    const val SEND_FAILED = "Couldn't send. Try again."
    const val NOT_ALLOWED = "Suggestions are not available for your account."
    const val SIGNED_OUT = "Please sign in again."

    const val WITHDRAW = "Withdraw"
    const val WITHDRAW_HINT = "It may already be under review."
    const val REVIEWER_COMMENT = "Comment from the reviewer:"
    const val ACCEPTED_FLAG_HINT = "The meme will leave the site with a later update."
    const val SHOW_MORE = "Show more"
    const val TRY_AGAIN = "Try again"
    const val EMPTY = "You have no suggestions yet."
    const val UNAVAILABLE = "Sign in as a contributor to see your suggestions."

    /** Mirrors the server setting `contributions.note_max_chars`; the server enforces it. */
    const val NOTE_MAX_CHARS = 1000
    const val COMMENT_MAX_CHARS = 300

    const val REASON_DUPLICATE = "duplicate"
    const val REASON_OTHER = "other"

    /** Wire value to label, in the web's order (`messages.ts` FLAG_REASONS). */
    val FLAG_REASONS: List<Pair<String, String>> = listOf(
        REASON_DUPLICATE to "Duplicate of another meme",
        "not_a_meme" to "Not a meme",
        "offensive" to "Offensive",
        "broken_image" to "Broken image",
        REASON_OTHER to "Other",
    )

    fun tooLong(max: Int) = "Too long: at most $max characters."

    fun counter(length: Int, max: Int) = "$length / $max"
}

private val CODE_MESSAGES = mapOf(
    "no_change" to "Nothing changed.",
    "daily_cap" to SuggestionTexts.DAILY_LIMIT,
    "too_long" to "That text is not acceptable.",
    "bad_text" to "That text is not acceptable.",
    "comment_required" to "Please add a short comment.",
    "bad_duplicate" to SuggestionTexts.BAD_ADDRESS,
    "not_pending" to "It was already settled.",
    "not_withdrawable" to "An uploaded file cannot be withdrawn.",
)

/**
 * A fixed text per outcome of a write (note, flag, withdraw). Any 429 is the daily limit (the repository reads both
 * kinds of 429 as [Outcome.DAILY_CAP] or [Outcome.RATE_LIMITED]); the server's own text never reaches the screen.
 */
fun messageFor(outcome: Outcome<*>): String = when (outcome) {
    is Outcome.Refused -> when (outcome.code) {
        Outcome.DAILY_CAP, Outcome.RATE_LIMITED -> SuggestionTexts.DAILY_LIMIT
        else -> CODE_MESSAGES[outcome.code] ?: SuggestionTexts.GENERIC
    }
    // A 5xx may come after the write was stored: "try again", never "not saved".
    Outcome.NetworkError -> SuggestionTexts.SEND_FAILED
    Outcome.NotAllowed -> SuggestionTexts.NOT_ALLOWED
    Outcome.SignedOut -> SuggestionTexts.SIGNED_OUT
    is Outcome.Ok -> SuggestionTexts.GENERIC
}

/** The text for a failed read of the list: like [messageFor], but a network error is the web's generic text. */
internal fun loadMessageFor(outcome: Outcome<*>): String =
    if (outcome == Outcome.NetworkError) SuggestionTexts.GENERIC else messageFor(outcome)

private const val BYTES_PER_MB = 1024.0 * 1024.0
private val SIZE_DIGITS = Regex("[0-9]{1,12}")
private val UUID = Regex("[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", RegexOption.IGNORE_CASE)

/** The `size` of an upload payload (bytes as decimal digits, A6) in MB; anything else is "unknown size". */
fun uploadSizeText(size: String?): String {
    if (size == null || !SIZE_DIGITS.matches(size)) return "unknown size"
    val mb = size.toLong() / BYTES_PER_MB
    return if (mb < 0.1) "less than 0.1 MB" else String.format(Locale.ROOT, "%.1f MB", mb)
}

/** One row of "My suggestions", every text ready to render as plain text (server text is untrusted). */
data class SuggestionRow(
    val id: String,
    val kindLabel: String,
    /** The meme to show, only for a note or flag whose id is a UUID (it goes into a route and an image URL) and that
     * has a picture (a meme hidden on prod has none). */
    val imageId: String?,
    /** What was proposed: the note text; "Flag: <reason>", the comment, the other meme; or the file name and size. */
    val lines: List<String>,
    val stateLabel: String,
    val reviewerComment: String?,
    val acceptedFlagHint: Boolean,
    val canWithdraw: Boolean,
) {
    // Never print the proposal or the reviewer's comment.
    override fun toString(): String = "SuggestionRow(kind=$kindLabel, state=$stateLabel)"
}

private val REASON_LABELS = SuggestionTexts.FLAG_REASONS.toMap()

fun suggestionRow(view: ContributionView): SuggestionRow {
    val decision = view.decision
    val stateLabel = when (decision?.result) {
        DecisionResult.ACCEPTED -> "Accepted"
        DecisionResult.REJECTED -> "Not accepted"
        // A decision this app does not know still settles the row (A5).
        DecisionResult.UNKNOWN -> "Reviewed"
        null -> when (view.status) {
            "withdrawn" -> "Withdrawn"
            "superseded" -> "Replaced by a newer suggestion"
            else -> "Waiting"
        }
    }
    val lines = when (view.kind) {
        ContributionKind.NOTE -> listOfNotNull(view.payload["text"])
        ContributionKind.FLAG -> buildList {
            val reason = view.payload["reason"]
            add(if (reason == null) "Flag" else "Flag: ${REASON_LABELS[reason] ?: reason}")
            view.payload["comment"]?.let(::add)
            view.payload["duplicateOf"]?.let { add("Other meme: $it") }
        }
        ContributionKind.UPLOAD -> listOfNotNull(view.payload["fileName"], uploadSizeText(view.payload["size"]))
    }
    return SuggestionRow(
        id = view.id,
        kindLabel = when (view.kind) {
            ContributionKind.NOTE -> "Note"
            ContributionKind.FLAG -> "Flag"
            ContributionKind.UPLOAD -> "Upload"
        },
        imageId = view.imageId?.takeIf { view.hasPicture && view.kind != ContributionKind.UPLOAD && UUID.matches(it) },
        lines = lines,
        stateLabel = stateLabel,
        reviewerComment = decision?.comment?.takeIf { it.isNotEmpty() },
        acceptedFlagHint = view.kind == ContributionKind.FLAG && decision?.result == DecisionResult.ACCEPTED,
        // An upload cannot be withdrawn (A6 D4); a decided row is settled although its status may say pending.
        canWithdraw = view.status == "pending" && decision == null && view.kind != ContributionKind.UPLOAD,
    )
}
