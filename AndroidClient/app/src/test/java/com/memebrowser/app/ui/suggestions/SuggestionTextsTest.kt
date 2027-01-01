package com.memebrowser.app.ui.suggestions

import com.memebrowser.app.data.contributions.ContributionKind
import com.memebrowser.app.data.contributions.ContributionView
import com.memebrowser.app.data.contributions.Decision
import com.memebrowser.app.data.contributions.DecisionResult
import com.memebrowser.app.data.contributions.Outcome
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SuggestionTextsTest {

    private val image = "11111111-2222-3333-4444-555555555555"

    private fun view(
        kind: ContributionKind,
        status: String = "pending",
        payload: Map<String, String> = emptyMap(),
        decision: Decision? = null,
        imageId: String? = image,
        hasPicture: Boolean = imageId != null,
    ) = ContributionView(
        "c-1", kind, imageId, status, "2026-12-01T00:00:00Z", "2026-12-01T00:00:00Z", payload, decision, hasPicture,
    )

    private fun decided(result: DecisionResult, comment: String? = null) = Decision(result, comment, "2026-12-02T00:00:00Z")

    // --- messages (web messages.ts) ---

    @Test
    fun `any 429 reads as the daily limit`() {
        assertEquals("Daily limit reached.", messageFor(Outcome.Refused(Outcome.DAILY_CAP)))
        assertEquals("Daily limit reached.", messageFor(Outcome.Refused(Outcome.RATE_LIMITED, 30)))
    }

    @Test
    fun `known codes have the web texts and anything else is generic`() {
        assertEquals("Nothing changed.", messageFor(Outcome.Refused("no_change")))
        assertEquals("That text is not acceptable.", messageFor(Outcome.Refused("too_long")))
        assertEquals("That text is not acceptable.", messageFor(Outcome.Refused("bad_text")))
        assertEquals("Please add a short comment.", messageFor(Outcome.Refused("comment_required")))
        assertEquals("That meme address is not valid.", messageFor(Outcome.Refused("bad_duplicate")))
        assertEquals("It was already settled.", messageFor(Outcome.Refused("not_pending")))
        assertEquals("An uploaded file cannot be withdrawn.", messageFor(Outcome.Refused("not_withdrawable")))
        assertEquals("Something went wrong.", messageFor(Outcome.Refused(Outcome.GENERIC)))
        assertEquals("Something went wrong.", messageFor(Outcome.Refused(Outcome.NOT_FOUND)))
        assertEquals("Something went wrong.", messageFor(Outcome.Refused("conflict")))
    }

    @Test
    fun `a network error says try again, never not saved`() {
        assertEquals("Couldn't send. Try again.", messageFor(Outcome.NetworkError))
    }

    @Test
    fun `role refusal and sign out have fixed texts`() {
        assertEquals("Suggestions are not available for your account.", messageFor(Outcome.NotAllowed))
        assertEquals("Please sign in again.", messageFor(Outcome.SignedOut))
    }

    // --- upload size (web uploadSizeText) ---

    @Test
    fun `upload size text`() {
        assertEquals("unknown size", uploadSizeText(null))
        assertEquals("unknown size", uploadSizeText(""))
        assertEquals("unknown size", uploadSizeText("12a"))
        assertEquals("unknown size", uploadSizeText("-1"))
        assertEquals("unknown size", uploadSizeText(" 12"))
        assertEquals("unknown size", uploadSizeText("1.5"))
        assertEquals("unknown size", uploadSizeText("1234567890123"))
        assertEquals("less than 0.1 MB", uploadSizeText("0"))
        assertEquals("less than 0.1 MB", uploadSizeText("104857"))
        assertEquals("0.1 MB", uploadSizeText("104858"))
        assertEquals("1.5 MB", uploadSizeText("1572864"))
        assertEquals("20.0 MB", uploadSizeText("20971520"))
        assertEquals("953674.3 MB", uploadSizeText("999999999999"))
    }

    // --- rows of My suggestions ---

    @Test
    fun `kind labels`() {
        assertEquals("Note", suggestionRow(view(ContributionKind.NOTE)).kindLabel)
        assertEquals("Flag", suggestionRow(view(ContributionKind.FLAG)).kindLabel)
        assertEquals("Upload", suggestionRow(view(ContributionKind.UPLOAD, imageId = null)).kindLabel)
    }

    @Test
    fun `state labels, the decision wins over the status`() {
        assertEquals("Waiting", suggestionRow(view(ContributionKind.NOTE)).stateLabel)
        assertEquals("Withdrawn", suggestionRow(view(ContributionKind.NOTE, status = "withdrawn")).stateLabel)
        assertEquals("Replaced by a newer suggestion", suggestionRow(view(ContributionKind.NOTE, status = "superseded")).stateLabel)
        assertEquals("Waiting", suggestionRow(view(ContributionKind.NOTE, status = "something_new")).stateLabel)
        assertEquals("Accepted", suggestionRow(view(ContributionKind.NOTE, decision = decided(DecisionResult.ACCEPTED))).stateLabel)
        assertEquals(
            "Not accepted",
            suggestionRow(view(ContributionKind.NOTE, status = "withdrawn", decision = decided(DecisionResult.REJECTED))).stateLabel,
        )
        assertEquals("Reviewed", suggestionRow(view(ContributionKind.NOTE, decision = decided(DecisionResult.UNKNOWN))).stateLabel)
    }

    @Test
    fun `withdraw only on a waiting note or flag without a decision`() {
        assertTrue(suggestionRow(view(ContributionKind.NOTE)).canWithdraw)
        assertTrue(suggestionRow(view(ContributionKind.FLAG)).canWithdraw)
        assertFalse(suggestionRow(view(ContributionKind.UPLOAD, imageId = null)).canWithdraw)
        assertFalse(suggestionRow(view(ContributionKind.NOTE, status = "withdrawn")).canWithdraw)
        assertFalse(suggestionRow(view(ContributionKind.NOTE, status = "superseded")).canWithdraw)
        assertFalse(suggestionRow(view(ContributionKind.NOTE, decision = decided(DecisionResult.ACCEPTED))).canWithdraw)
        assertFalse(suggestionRow(view(ContributionKind.FLAG, decision = decided(DecisionResult.UNKNOWN))).canWithdraw)
    }

    @Test
    fun `accepted flag hint only for an accepted flag`() {
        assertTrue(suggestionRow(view(ContributionKind.FLAG, decision = decided(DecisionResult.ACCEPTED))).acceptedFlagHint)
        assertFalse(suggestionRow(view(ContributionKind.FLAG, decision = decided(DecisionResult.REJECTED))).acceptedFlagHint)
        assertFalse(suggestionRow(view(ContributionKind.FLAG, decision = decided(DecisionResult.UNKNOWN))).acceptedFlagHint)
        assertFalse(suggestionRow(view(ContributionKind.NOTE, decision = decided(DecisionResult.ACCEPTED))).acceptedFlagHint)
        assertFalse(suggestionRow(view(ContributionKind.FLAG)).acceptedFlagHint)
    }

    @Test
    fun `reviewer comment only when not blank`() {
        assertEquals("Nice", suggestionRow(view(ContributionKind.NOTE, decision = decided(DecisionResult.ACCEPTED, "Nice"))).reviewerComment)
        assertNull(suggestionRow(view(ContributionKind.NOTE, decision = decided(DecisionResult.ACCEPTED, ""))).reviewerComment)
        assertNull(suggestionRow(view(ContributionKind.NOTE)).reviewerComment)
    }

    @Test
    fun `note row shows the text and the meme`() {
        val row = suggestionRow(view(ContributionKind.NOTE, payload = mapOf("text" to "<b>hi</b> https://x.example")))
        assertEquals(listOf("<b>hi</b> https://x.example"), row.lines)
        assertEquals(image, row.imageId)
    }

    @Test
    fun `flag row shows the reason label, comment and other meme`() {
        val other = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
        val row = suggestionRow(
            view(ContributionKind.FLAG, payload = mapOf("reason" to "duplicate", "comment" to "same one", "duplicateOf" to other)),
        )
        assertEquals(listOf("Flag: Duplicate of another meme", "same one", "Other meme: $other"), row.lines)
        assertEquals(listOf("Flag: Not a meme"), suggestionRow(view(ContributionKind.FLAG, payload = mapOf("reason" to "not_a_meme"))).lines)
        assertEquals(listOf("Flag: weird_new"), suggestionRow(view(ContributionKind.FLAG, payload = mapOf("reason" to "weird_new"))).lines)
        assertEquals(listOf("Flag"), suggestionRow(view(ContributionKind.FLAG)).lines)
    }

    @Test
    fun `upload row shows file name and size and no image`() {
        val row = suggestionRow(view(ContributionKind.UPLOAD, payload = mapOf("fileName" to "cat.jpg", "size" to "1572864")))
        assertEquals(listOf("cat.jpg", "1.5 MB"), row.lines)
        assertNull(row.imageId)
        val withImage = suggestionRow(view(ContributionKind.UPLOAD, payload = mapOf("fileName" to "cat.jpg")))
        assertNull(withImage.imageId)
        assertEquals(listOf("cat.jpg", "unknown size"), withImage.lines)
    }

    @Test
    fun `an image id that is not a uuid shows no image`() {
        assertNull(suggestionRow(view(ContributionKind.NOTE, imageId = "../admin?x=1")).imageId)
        assertNull(suggestionRow(view(ContributionKind.NOTE, imageId = null)).imageId)
    }

    @Test
    fun `a meme without a picture link shows no image`() {
        assertNull(suggestionRow(view(ContributionKind.NOTE, hasPicture = false)).imageId)
        assertNull(suggestionRow(view(ContributionKind.FLAG, hasPicture = false)).imageId)
    }

    // --- sheets ---

    @Test
    fun `flag reasons and labels mirror the web`() {
        assertEquals(
            listOf(
                "duplicate" to "Duplicate of another meme",
                "not_a_meme" to "Not a meme",
                "offensive" to "Offensive",
                "broken_image" to "Broken image",
                "other" to "Other",
            ),
            SuggestionTexts.FLAG_REASONS,
        )
    }
}
