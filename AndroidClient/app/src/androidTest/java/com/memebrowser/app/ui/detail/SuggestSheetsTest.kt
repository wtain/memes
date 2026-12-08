package com.memebrowser.app.ui.detail

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.assertTextEquals
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithTag
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.test.ext.junit.runners.AndroidJUnit4
import com.memebrowser.app.ui.suggestions.SuggestionTexts
import com.memebrowser.app.ui.theme.MemeBrowserTheme
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

/** The stateless bodies of the two suggestion sheets (A7b Task 4). Needs a device (CI's emulator). */
@RunWith(AndroidJUnit4::class)
class SuggestSheetsTest {

    @get:Rule
    val compose = createComposeRule()

    @Test
    fun noteSheet_showsReplaceHintCounterAndKeptError() {
        compose.setContent {
            MemeBrowserTheme {
                SuggestNoteContent(
                    NoteSheetState("Keep me", SheetHint.REPLACES, error = SuggestionTexts.SEND_FAILED),
                    onTextChange = {}, onSend = {}, onCancel = {},
                )
            }
        }
        compose.onNodeWithText("You already suggested a note. Sending again replaces it.").assertIsDisplayed()
        compose.onNodeWithTag("suggest_note_counter").assertTextEquals("7 / 1000")
        compose.onNodeWithTag("suggest_note_error").assertTextEquals("Couldn't send. Try again.")
        compose.onNodeWithText("Keep me").assertIsDisplayed()
        compose.onNodeWithTag("suggest_note_send").assertIsEnabled()
    }

    @Test
    fun noteSheet_reviewedHint_andTooLongDisablesSend() {
        compose.setContent {
            MemeBrowserTheme {
                SuggestNoteContent(
                    NoteSheetState("x".repeat(1001), SheetHint.REVIEWED),
                    onTextChange = {}, onSend = {}, onCancel = {},
                )
            }
        }
        compose.onNodeWithText("Your last suggestion was reviewed. A new one will be reviewed separately.").assertIsDisplayed()
        compose.onNodeWithText("Too long: at most 1000 characters.").assertIsDisplayed()
        compose.onNodeWithTag("suggest_note_send").assertIsNotEnabled()
    }

    @Test
    fun noteSheet_sendCallsBack() {
        var sent = false
        compose.setContent {
            MemeBrowserTheme {
                SuggestNoteContent(NoteSheetState("Hello", null), onTextChange = {}, onSend = { sent = true }, onCancel = {})
            }
        }
        compose.onNodeWithText("Send suggestion").performClick()
        assertTrue(sent)
    }

    @Test
    fun flagSheet_listsTheFiveReasons_andPicksOne() {
        var picked: String? = null
        compose.setContent {
            MemeBrowserTheme {
                SuggestFlagContent(
                    FlagSheetState(reason = null, comment = "", otherMeme = "", hint = null),
                    onReasonChange = { picked = it }, onCommentChange = {}, onOtherChange = {}, onSend = {}, onCancel = {},
                )
            }
        }
        for ((_, label) in SuggestionTexts.FLAG_REASONS) compose.onNodeWithText(label).assertIsDisplayed()
        compose.onNodeWithTag("suggest_flag_send").assertIsNotEnabled()
        compose.onNodeWithText("Broken image").performClick()
        assertEquals("broken_image", picked)
    }

    @Test
    fun flagSheet_duplicateShowsTheOtherMemeField() {
        compose.setContent {
            MemeBrowserTheme {
                SuggestFlagContent(
                    FlagSheetState(
                        reason = "duplicate", comment = "", otherMeme = "bad", hint = SheetHint.REPLACES,
                        error = SuggestionTexts.BAD_ADDRESS,
                    ),
                    onReasonChange = {}, onCommentChange = {}, onOtherChange = {}, onSend = {}, onCancel = {},
                )
            }
        }
        compose.onNodeWithText("Other meme (page address or id)").assertIsDisplayed()
        compose.onNodeWithText("You already suggested a flag. Sending again replaces it.").assertIsDisplayed()
        compose.onNodeWithTag("suggest_flag_error").assertTextEquals("That meme address is not valid.")
    }
}
